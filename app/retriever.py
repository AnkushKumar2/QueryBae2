"""Question -> the handful of tables the model actually needs to see (the "R" in RAG)."""
from . import config, dbconn
from .indexer import open_collection


def retrieve(coll_name: str, schema: dbconn.SchemaInfo, question: str, k: int | None = None):
    """Return (context_text, ordered_table_names)."""
    k = k or config.TOP_K_TABLES
    coll = open_collection(coll_name)
    total = coll.count()
    if total == 0:
        return "", []
    res = coll.query(query_texts=[question], n_results=min(total, k * 2))

    # Several documents can point to the same table: keep best rank per table.
    ranked: list[str] = []
    for meta in res["metadatas"][0]:
        t = meta["table"]
        if t in schema.tables and t not in ranked:
            ranked.append(t)
    ranked = ranked[:k]

    # Join expansion: a question about orders also needs the tables orders points to.
    for t in list(ranked):
        for fk in schema.tables[t].foreign_keys:
            parent = fk["ref_table"]
            if parent in schema.tables and parent not in ranked and len(ranked) < k + 3:
                ranked.append(parent)

    ids = [f"table::{t}" for t in ranked] + [f"values::{t}" for t in ranked]
    got = coll.get(ids=ids)
    by_id = dict(zip(got["ids"], got["documents"]))
    tables_text = "\n\n".join(by_id[f"table::{t}"] for t in ranked if f"table::{t}" in by_id)
    values_text = "\n\n".join(by_id[f"values::{t}"] for t in ranked if f"values::{t}" in by_id)
    context = tables_text + (f"\n\nKnown values:\n{values_text}" if values_text else "")
    return context, ranked
