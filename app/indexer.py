"""Schema indexing: turn a database into searchable ChromaDB documents.

For every table we store
  * a "table" document : LLM-written description + columns + keys + sample facts
  * a "values" document: distinct values of small text columns (e.g. countries)
so a question like "orders shipped to Germany" can find the right table AND column.
"""
import hashlib
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import chromadb

from . import config, dbconn, llm
from .embeddings import get_embedding_function

_chroma = None
_chroma_lock = threading.Lock()


def get_chroma():
    global _chroma
    with _chroma_lock:
        if _chroma is None:
            _chroma = chromadb.PersistentClient(path=config.CHROMA_DIR)
        return _chroma


def collection_name(host: str, port: int, user: str, database: str) -> str:
    h = hashlib.sha1(f"{host}:{port}:{user}:{database}".encode()).hexdigest()[:20]
    return f"qb_{h}"


def open_collection(name: str, create: bool = False):
    client = get_chroma()
    ef = get_embedding_function()
    if create:
        return client.get_or_create_collection(name, embedding_function=ef)
    return client.get_collection(name, embedding_function=ef)


def fingerprint(schema: dbconn.SchemaInfo) -> str:
    return hashlib.sha1(schema.fingerprint_source().encode()).hexdigest()


# ------------------------------------------------------------------------ job state
class IndexJob:
    """Progress tracker the frontend polls."""

    def __init__(self):
        self.status = "queued"  # queued | running | done | error
        self.phase = "Starting"
        self.tables: dict[str, str] = {}  # name -> pending | working | done | basic
        self.error: str | None = None
        self.reused = False
        self.suggestions: list[str] = []
        self.descriptions: dict[str, str] = {}
        self.started = time.time()
        self.finished: float | None = None

    def snapshot(self) -> dict:
        done = sum(1 for s in self.tables.values() if s in ("done", "basic"))
        return {
            "status": self.status,
            "phase": self.phase,
            "total": len(self.tables),
            "done": done,
            "tables": self.tables,
            "error": self.error,
            "reused": self.reused,
            "suggestions": self.suggestions,
            "seconds": round((self.finished or time.time()) - self.started, 1),
        }


# ------------------------------------------------------------------- descriptions
def _columns_text(t: dbconn.TableInfo) -> str:
    return ", ".join(
        f"{c['name']} ({c['type']}{', PK' if c['pk'] else ''})" for c in t.columns
    )


def _fks_text(t: dbconn.TableInfo) -> str:
    return "; ".join(f"{f['column']} -> {f['ref_table']}.{f['ref_column']}" for f in t.foreign_keys) or "none"


def _basic_description(t: dbconn.TableInfo) -> str:
    kind = "View" if t.is_view else "Table"
    refs = sorted({f["ref_table"] for f in t.foreign_keys})
    extra = f" It references {', '.join(refs)}." if refs else ""
    return f"{kind} '{t.name}' with {len(t.columns)} columns.{extra}"


def _llm_description(t: dbconn.TableInfo, samples: list, share_samples: bool) -> str:
    sample_part = f"\nSample rows: {samples}" if (share_samples and samples) else ""
    prompt = (
        f"Table: {t.name}\nColumns: {_columns_text(t)}\nForeign keys: {_fks_text(t)}"
        f"{sample_part}\n\n"
        "In 2 sentences, describe what one row represents and what the notable columns mean. "
        "Mention if any column is stored once per row of a parent entity (like freight per order)."
    )
    return llm.chat("You document database tables for analysts.", prompt, max_tokens=500)


def build_table_doc(engine, t: dbconn.TableInfo, share_samples: bool, use_llm: bool):
    """Returns (table_document, description, values_document_or_None, used_llm)."""
    samples = dbconn.sample_rows(engine, t) if share_samples else []
    desc, used_llm = None, False
    if use_llm:
        try:
            desc = _llm_description(t, samples, share_samples)
            used_llm = bool(desc)
        except Exception:
            desc = None
    if not desc:
        desc = _basic_description(t)
    rows = f" (~{t.row_estimate:,} rows)" if t.row_estimate else ""
    doc = (
        f"Table: {t.name}{rows}\nDescription: {desc}\n"
        f"Columns: {_columns_text(t)}\nForeign keys: {_fks_text(t)}"
    )
    vals = dbconn.distinct_values(engine, t) if share_samples else {}
    vdoc = None
    if vals:
        lines = "\n".join(f"- {c}: {', '.join(v)}" for c, v in vals.items())
        vdoc = f"Table {t.name}: columns with a small set of known values\n{lines}"
    return doc, desc, vdoc, used_llm


# -------------------------------------------------------------------- suggestions
def make_suggestions(schema: dbconn.SchemaInfo, descriptions: dict, use_llm: bool) -> list[str]:
    if use_llm:
        try:
            summary = "\n".join(
                f"- {n}: {descriptions.get(n, '')} Columns: " + ", ".join(c["name"] for c in t.columns)
                for n, t in list(schema.tables.items())[:25]
            )
            out = llm.chat(
                "You suggest questions a business user could ask of a database.",
                f"Database tables:\n{summary}\n\nWrite 5 varied, specific questions a business user "
                "might ask that can be answered with one SQL query. Return a JSON array of strings only.",
                max_tokens=600,
            )
            out = out[out.find("[") : out.rfind("]") + 1]
            items = [q.strip() for q in json.loads(out) if isinstance(q, str) and q.strip()]
            if items:
                return items[:5]
        except Exception:
            pass
    names = list(schema.tables)[:3]
    return [f"How many rows are in {n}?" for n in names] + (
        [f"Show me 10 example rows from {names[0]}"] if names else []
    )


# ------------------------------------------------------------------------- the job
def run_index(
    job: IndexJob,
    engine,
    schema: dbconn.SchemaInfo,
    coll_name: str,
    share_samples: bool,
    force: bool,
) -> None:
    try:
        job.status = "running"
        job.tables = {n: "pending" for n in schema.tables}
        if not schema.tables:
            raise RuntimeError("No tables were found in this database.")
        fp = fingerprint(schema)

        # Reuse an existing index when the schema has not changed since last time.
        if not force:
            try:
                coll = open_collection(coll_name)
                meta = coll.metadata or {}
                if meta.get("fingerprint") == fp and meta.get("complete"):
                    job.phase = "Found an up-to-date index"
                    job.suggestions = json.loads(meta.get("suggestions", "[]"))
                    docs = coll.get(where={"kind": "table"}, include=["documents", "metadatas"])
                    for d, m in zip(docs["documents"], docs["metadatas"]):
                        job.descriptions[m["table"]] = _desc_from_doc(d)
                    job.tables = {n: "done" for n in schema.tables}
                    job.reused = True
                    job.status, job.finished = "done", time.time()
                    return
            except Exception:
                pass  # no collection yet

        use_llm = llm.available()
        client = get_chroma()
        try:
            client.delete_collection(coll_name)
        except Exception:
            pass
        coll = client.create_collection(
            coll_name, embedding_function=get_embedding_function(), metadata={"fingerprint": fp, "complete": False}
        )

        job.phase = "Reading tables and writing descriptions" if use_llm else "Reading tables"

        def work(name: str):
            job.tables[name] = "working"
            doc, desc, vdoc, used_llm = build_table_doc(engine, schema.tables[name], share_samples, use_llm)
            job.tables[name] = "done" if used_llm else "basic"
            return name, doc, desc, vdoc

        with ThreadPoolExecutor(max_workers=config.INDEX_WORKERS) as pool:
            results = list(pool.map(work, list(schema.tables)))

        job.phase = "Saving to the search index"
        ids, docs, metas = [], [], []
        for name, doc, desc, vdoc in results:
            job.descriptions[name] = desc
            ids.append(f"table::{name}")
            docs.append(doc)
            metas.append({"table": name, "kind": "table"})
            if vdoc:
                ids.append(f"values::{name}")
                docs.append(vdoc)
                metas.append({"table": name, "kind": "values"})
        for i in range(0, len(ids), 100):
            coll.add(ids=ids[i : i + 100], documents=docs[i : i + 100], metadatas=metas[i : i + 100])

        job.phase = "Preparing example questions"
        job.suggestions = make_suggestions(schema, job.descriptions, use_llm)
        coll.modify(metadata={"fingerprint": fp, "complete": True, "suggestions": json.dumps(job.suggestions)})

        job.phase = "Ready"
        job.status, job.finished = "done", time.time()
    except Exception as exc:  # surface to the UI instead of dying silently
        job.status, job.finished = "error", time.time()
        job.error = dbconn.friendly_error(exc) if not isinstance(exc, RuntimeError) else str(exc)


def _desc_from_doc(doc: str) -> str:
    for line in doc.splitlines():
        if line.startswith("Description:"):
            return line[len("Description:") :].strip()
    return ""
