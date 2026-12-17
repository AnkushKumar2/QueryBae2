"""Validate model-written SQL before it ever reaches the user's database.

The database connection is also read-only and has a timeout, so this is defence in
depth: we reject anything that is not exactly one SELECT / WITH statement.
"""
import re

_FORBIDDEN = re.compile(
    r"\b(insert|update|delete|drop|alter|create|truncate|grant|revoke|rename|merge|"
    r"execute|exec|handler|lock|unlock|sleep|benchmark|get_lock|release_lock|"
    r"load_file|outfile|dumpfile|pg_sleep|pragma|attach|vacuum)\b"
    r"|\breplace\s+into\b|\bcall\s+\w|\bload\s+data\b|\bfor\s+update\b|\bset\s+\w+\s*=",
    re.IGNORECASE,
)
_LIMIT_TAIL = re.compile(r"\blimit\s+\d+(\s*,\s*\d+|\s+offset\s+\d+)?\s*$", re.IGNORECASE)


class UnsafeSQL(ValueError):
    pass


def _mask(sql: str) -> tuple[str, str]:
    """Return (sql_without_comments, same_text_with_string/identifier contents blanked).

    The masked copy lets us scan for keywords without false hits inside literals.
    """
    out, masked = [], []
    i, n = 0, len(sql)
    while i < n:
        c = sql[i]
        nxt = sql[i + 1] if i + 1 < n else ""
        if c == "-" and nxt == "-" or c == "#":
            while i < n and sql[i] != "\n":
                i += 1
            continue
        if c == "/" and nxt == "*":
            end = sql.find("*/", i + 2)
            i = n if end == -1 else end + 2
            out.append(" ")
            masked.append(" ")
            continue
        if c in ("'", '"', "`"):
            quote, j = c, i + 1
            while j < n:
                if sql[j] == "\\" and quote != "`":
                    j += 2
                    continue
                if sql[j] == quote:
                    if j + 1 < n and sql[j + 1] == quote:  # doubled quote escape
                        j += 2
                        continue
                    break
                j += 1
            out.append(sql[i : j + 1])
            masked.append(quote + "x" * max(0, j - i - 1) + quote)
            i = j + 1
            continue
        out.append(c)
        masked.append(c)
        i += 1
    return "".join(out), "".join(masked)


def validate(sql: str) -> str:
    """Return the cleaned single statement, or raise UnsafeSQL."""
    cleaned, masked = _mask(sql or "")
    cleaned, masked = cleaned.strip(), masked.strip()
    while masked.endswith(";"):
        cleaned, masked = cleaned[:-1].rstrip(), masked[:-1].rstrip()
    if not masked:
        raise UnsafeSQL("The model returned an empty query.")
    if ";" in masked:
        raise UnsafeSQL("Only a single statement is allowed.")
    if not re.match(r"^\(*\s*(select|with)\b", masked, re.IGNORECASE):
        raise UnsafeSQL("Only SELECT queries are allowed.")
    if re.search(r"\binto\s+(outfile|dumpfile|@)", masked, re.IGNORECASE):
        raise UnsafeSQL("SELECT ... INTO is not allowed.")
    hit = _FORBIDDEN.search(masked)
    if hit:
        raise UnsafeSQL(f"Blocked keyword in query: {hit.group(0).strip().upper()}")
    return cleaned


def with_row_cap(sql: str, max_rows: int) -> str:
    """Append LIMIT max_rows+1 when the query has no trailing LIMIT (the +1 detects truncation)."""
    _, masked = _mask(sql)
    if _LIMIT_TAIL.search(masked.strip()):
        return sql
    return f"{sql}\nLIMIT {max_rows + 1}"
