"""Natural-language question -> SQL -> rows -> short answer."""
import os
import re
import time

from . import config, dbconn, llm, retriever, sql_guard

RULES = """- Write {dialect} syntax.
- Use only tables and columns that appear in the schema below.
- Only write a single SELECT query (CTEs allowed). Never modify data.
- Use table aliases and qualify column names when joining.
- Match text values using the exact spellings listed under "Known values" when available.
- If a term could match several columns, choose the most likely one and state it as the
  first line of your output in the form: -- Assumption: <what you chose and why>"""

DIALECT_NAMES = {"mysql": "MySQL", "sqlite": "SQLite"}


def business_rules(session) -> str:
    parts = []
    if session.notes:
        parts.append(session.notes.strip())
    path = os.path.join(config.KNOWLEDGE_DIR, f"{session.database}.md")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            parts.append(f.read().strip())
    return "\n".join(parts) or "(none)"


def clean_sql(text: str) -> str:
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL)
    return "\n".join(l for l in text.strip().splitlines() if not l.strip().startswith("```")).strip()


def split_assumption(sql: str):
    assumption, rest = None, []
    for line in sql.splitlines():
        if line.strip().lower().startswith("-- assumption:"):
            assumption = line.split(":", 1)[1].strip()
        else:
            rest.append(line)
    return assumption, "\n".join(rest).strip()


def question_to_sql(session, question: str, feedback: str = ""):
    context, tables = retriever.retrieve(session.collection, session.schema, question)
    dialect = DIALECT_NAMES.get(session.schema.dialect, session.schema.dialect)
    system = (
        "You convert natural language business questions into SQL queries.\n\n"
        f"Rules:\n{RULES.format(dialect=dialect)}\n\n"
        f"Rules specific to this database:\n{business_rules(session)}\n\n"
        f"Relevant schema:\n{context}\n\n"
        "Return only the SQL (plus the assumption comment). No other explanation."
    )
    history = ""
    if session.history:
        recent = session.history[-2:]
        history = "Earlier in this conversation:\n" + "\n".join(
            f"Q: {h['question']}\nSQL: {h['sql']}" for h in recent
        ) + "\n\nNew question (it may refer to the earlier ones):\n"
    user = history + question + (f"\n\n{feedback}" if feedback else "")
    return clean_sql(llm.chat(system, user, max_tokens=1500)), tables


def summarize(question: str, columns: list, rows: list, truncated: bool) -> str | None:
    if not rows:
        return None
    try:
        preview = [dict(zip(columns, r)) for r in rows[:15]]
        return llm.chat(
            "You answer a business question using SQL results. Reply in 1-2 plain sentences "
            "with the key numbers. Do not mention SQL. Do not invent data beyond the rows shown.",
            f"Question: {question}\nRows ({len(rows)} total{', truncated' if truncated else ''}; "
            f"first {len(preview)} shown): {preview}",
            max_tokens=250,
        ) or None
    except Exception:
        return None


def answer(session, question: str) -> dict:
    t0 = time.time()
    result = {
        "question": question,
        "sql": "",
        "assumption": None,
        "columns": [],
        "rows": [],
        "truncated": False,
        "summary": None,
        "error": None,
        "tables": [],
        "tables_used": [],
        "attempts": 0,
    }
    if not llm.available():
        result["error"] = "No language model is configured on the server (set LLM_API_KEY)."
        return result

    feedback = ""
    for attempt in range(1, 4):
        result["attempts"] = attempt
        try:
            raw, tables = question_to_sql(session, question, feedback)
        except Exception as exc:
            result["error"] = f"The language model request failed: {str(exc)[:200]}"
            break
        result["tables"] = tables
        assumption, body = split_assumption(raw)
        result["assumption"] = assumption or result["assumption"]
        result["sql"] = body
        try:
            safe = sql_guard.validate(body)
        except sql_guard.UnsafeSQL as exc:
            result["error"] = str(exc)
            break  # never retry around the safety check
        try:
            cols, rows, truncated = dbconn.run_select(
                session.engine, sql_guard.with_row_cap(safe, config.MAX_ROWS), config.MAX_ROWS
            )
        except Exception as exc:
            msg = dbconn.friendly_error(exc)
            feedback = f"Your previous SQL failed:\n{body}\nError: {msg}\nFix it."
            result["error"] = "Could not produce a working query. Last error: " + msg
            continue
        result.update(columns=cols, rows=rows, truncated=truncated, error=None)
        result["tables_used"] = [
            t for t in session.schema.tables if re.search(rf"(?<![\w]){re.escape(t)}(?![\w])", safe, re.IGNORECASE)
        ]
        result["summary"] = summarize(question, cols, rows, truncated)
        break

    result["ms"] = int((time.time() - t0) * 1000)
    if not result["error"]:
        session.history.append({"question": question, "sql": result["sql"]})
        del session.history[:-6]
    return result
