"""Everything that talks to the user's database: connect, introspect, run queries."""
import datetime as dt
import decimal
import ipaddress
import socket
from dataclasses import dataclass, field

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.engine import URL, Engine

from . import config


class ConnectionFailed(Exception):
    """Raised with a message that is safe to show to the end user."""


@dataclass
class ConnInfo:
    host: str
    port: int
    user: str
    password: str
    database: str
    ssl: bool = False


@dataclass
class TableInfo:
    name: str
    columns: list  # [{"name", "type", "pk", "nullable"}]
    foreign_keys: list  # [{"column", "ref_table", "ref_column"}]
    row_estimate: int | None = None
    is_view: bool = False


@dataclass
class SchemaInfo:
    dialect: str
    tables: dict = field(default_factory=dict)  # name -> TableInfo

    def fingerprint_source(self) -> str:
        parts = []
        for name in sorted(self.tables):
            t = self.tables[name]
            cols = ",".join(f"{c['name']}:{c['type']}" for c in t.columns)
            parts.append(f"{name}({cols})")
        return "|".join(parts)


# --------------------------------------------------------------------------- connect
def _check_host(host: str) -> None:
    if not config.BLOCK_PRIVATE_HOSTS:
        return
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        raise ConnectionFailed(f"Could not resolve host '{host}'.")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            raise ConnectionFailed(
                "This deployment only accepts databases reachable over the public internet."
            )


def make_engine(info: ConnInfo) -> Engine:
    _check_host(info.host)
    url = URL.create(
        "mysql+pymysql",
        username=info.user,
        password=info.password,
        host=info.host,
        port=info.port,
        database=info.database,
        query={"charset": "utf8mb4"},
    )
    connect_args = {"connect_timeout": 10, "read_timeout": 60, "write_timeout": 60}
    if info.ssl:
        # Encrypted, certificate not verified: works with managed MySQL services
        # that use their own CA (RDS, Aiven, PlanetScale ...).
        connect_args["ssl"] = {"check_hostname": False}
    engine = create_engine(
        url,
        pool_size=3,
        max_overflow=2,
        pool_recycle=1800,
        pool_pre_ping=True,
        connect_args=connect_args,
    )
    _make_read_only(engine)
    return engine


def make_engine_from_url(url: str) -> Engine:
    """Used for the built-in demo database (SQLite)."""
    engine = create_engine(url, connect_args={"check_same_thread": False})
    _make_read_only(engine)
    return engine


def _make_read_only(engine: Engine) -> None:
    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_conn, _record):  # noqa: ANN001
        cur = dbapi_conn.cursor()
        try:
            if engine.dialect.name == "sqlite":
                cur.execute("PRAGMA query_only = ON")
            else:
                for stmt in (
                    "SET SESSION TRANSACTION READ ONLY",
                    f"SET SESSION max_execution_time = {config.QUERY_TIMEOUT_S * 1000}",
                    f"SET SESSION max_statement_time = {config.QUERY_TIMEOUT_S}",  # MariaDB
                ):
                    try:
                        cur.execute(stmt)
                    except Exception:  # variable not supported on this server flavour
                        pass
        finally:
            cur.close()


def test_connection(engine: Engine) -> None:
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:
        raise ConnectionFailed(friendly_error(exc)) from exc


def friendly_error(exc: Exception) -> str:
    """Short, password-free explanation of a driver error."""
    msg = str(getattr(exc, "orig", exc))
    low = msg.lower()
    if "access denied" in low:
        return "Access denied. Check the username and password."
    if "unknown database" in low:
        return "That database doesn't exist on the server. Check the database name."
    if "can't connect" in low or "timed out" in low or "refused" in low or "name or service" in low:
        return "Couldn't reach the server. Check the host and port, and that the server accepts outside connections."
    if "ssl" in low:
        return "The SSL handshake failed. Try toggling the SSL option."
    return msg[:300]


# ------------------------------------------------------------------------ introspect
def introspect(engine: Engine) -> SchemaInfo:
    insp = inspect(engine)
    schema = SchemaInfo(dialect=engine.dialect.name)
    names = [(n, False) for n in insp.get_table_names()]
    try:
        names += [(n, True) for n in insp.get_view_names()]
    except Exception:
        pass
    estimates = _row_estimates(engine)
    for name, is_view in names[: config.MAX_TABLES]:
        try:
            pks = set(insp.get_pk_constraint(name).get("constrained_columns") or [])
            cols = [
                {
                    "name": c["name"],
                    "type": str(c["type"]),
                    "pk": c["name"] in pks,
                    "nullable": bool(c.get("nullable", True)),
                }
                for c in insp.get_columns(name)
            ]
            fks = []
            for fk in insp.get_foreign_keys(name):
                for col, rcol in zip(fk["constrained_columns"], fk["referred_columns"]):
                    fks.append({"column": col, "ref_table": fk["referred_table"], "ref_column": rcol})
        except Exception:
            continue  # skip tables we can't read
        schema.tables[name] = TableInfo(name, cols, fks, estimates.get(name), is_view)
    return schema


def _row_estimates(engine: Engine) -> dict:
    if engine.dialect.name != "mysql":
        return {}
    try:
        with engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT table_name, table_rows FROM information_schema.tables "
                    "WHERE table_schema = DATABASE()"
                )
            ).fetchall()
        return {r[0]: int(r[1]) for r in rows if r[1] is not None}
    except Exception:
        return {}


# --------------------------------------------------------------------------- samples
def _quote(engine: Engine, ident: str) -> str:
    return engine.dialect.identifier_preparer.quote(ident)


def _clip(v):
    if isinstance(v, (bytes, bytearray, memoryview)):
        return "<binary>"
    if isinstance(v, str) and len(v) > 60:
        return v[:57] + "..."
    return jsonable(v)


def sample_rows(engine: Engine, table: TableInfo, n: int = 3) -> list:
    try:
        with engine.connect() as conn:
            res = conn.execute(text(f"SELECT * FROM {_quote(engine, table.name)} LIMIT {n}"))
            keys = list(res.keys())
            return [{k: _clip(v) for k, v in zip(keys, row)} for row in res.fetchall()]
    except Exception:
        return []


def distinct_values(engine: Engine, table: TableInfo, max_cols: int = 8, cap: int = 30) -> dict:
    """Values of low-cardinality text columns, so 'Germany' can be matched to ship_country."""
    out = {}
    text_cols = [
        c["name"]
        for c in table.columns
        if any(k in c["type"].upper() for k in ("CHAR", "ENUM", "TEXT", "STRING", "VARCHAR"))
        and "TEXT" not in c["type"].upper().replace("TINYTEXT", "")  # skip long text
        and not c["pk"]
    ][:max_cols]
    for col in text_cols:
        try:
            with engine.connect() as conn:
                q = f"SELECT DISTINCT {_quote(engine, col)} FROM {_quote(engine, table.name)} LIMIT {cap + 1}"
                vals = [r[0] for r in conn.execute(text(q)).fetchall() if r[0] is not None]
        except Exception:
            continue
        if 0 < len(vals) <= cap and all(len(str(v)) <= 40 for v in vals):
            out[col] = sorted(str(v) for v in vals)
    return out


# ---------------------------------------------------------------------------- execute
def jsonable(v):
    if v is None or isinstance(v, (bool, int, float, str)):
        return v
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, (dt.datetime, dt.date, dt.time)):
        return v.isoformat()
    if isinstance(v, dt.timedelta):
        return str(v)
    if isinstance(v, (bytes, bytearray, memoryview)):
        return f"<binary {len(bytes(v))} bytes>"
    return str(v)


def run_select(engine: Engine, sql: str, max_rows: int) -> tuple[list, list, bool]:
    """Execute read-only SQL. Returns (columns, rows, truncated)."""
    with engine.connect() as conn:
        conn = conn.execution_options(stream_results=True)
        res = conn.execute(text(sql.replace(":", "\\:")))  # no bind-param parsing of ':' in literals
        cols = list(res.keys())
        fetched = res.fetchmany(max_rows + 1)
        res.close()
    truncated = len(fetched) > max_rows
    rows = [[jsonable(v) for v in r] for r in fetched[:max_rows]]
    return cols, rows, truncated
