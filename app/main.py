"""FastAPI app: JSON API under /api plus the static frontend."""
import os
import threading

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import config, dbconn, demo, indexer, llm, pipeline
from .sessions import connect_limiter, query_limiter, store

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC = os.path.join(ROOT, "static")

app = FastAPI(title="QueryBae", docs_url="/api/docs", redoc_url=None)


class ConnectRequest(BaseModel):
    host: str = Field(min_length=1, max_length=255)
    port: int = Field(default=3306, ge=1, le=65535)
    user: str = Field(min_length=1, max_length=128)
    password: str = Field(default="", max_length=256)
    database: str = Field(min_length=1, max_length=128)
    ssl: bool = False
    notes: str = Field(default="", max_length=4000)
    share_samples: bool = True


class QueryRequest(BaseModel):
    question: str = Field(min_length=2, max_length=1000)


def _ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    return fwd.split(",")[0].strip() if fwd else (request.client.host if request.client else "?")


def _session(sid: str | None):
    s = store.get(sid)
    if not s:
        raise HTTPException(401, "Your session expired. Connect to your database again.")
    return s


def _start(engine, session_kwargs: dict, share_samples: bool, force: bool = False):
    schema = dbconn.introspect(engine)
    job = indexer.IndexJob()
    session = store.create(engine=engine, schema=schema, job=job, **session_kwargs)
    threading.Thread(
        target=indexer.run_index,
        args=(job, engine, schema, session.collection, share_samples, force),
        daemon=True,
    ).start()
    return session


def _connect_payload(session) -> dict:
    return {
        "session_id": session.id,
        "database": session.database,
        "host": session.host,
        "dialect": session.schema.dialect,
        "table_count": len(session.schema.tables),
        "demo": session.demo,
    }


# ---------------------------------------------------------------------------- routes
@app.get("/api/health")
def health():
    return {"ok": True, "llm_configured": llm.available(), "demo_available": config.ENABLE_DEMO}


@app.post("/api/connect")
def connect(req: ConnectRequest, request: Request):
    if not connect_limiter.allow(_ip(request)):
        raise HTTPException(429, "Too many connection attempts. Wait a minute and try again.")
    info = dbconn.ConnInfo(req.host.strip(), req.port, req.user, req.password, req.database.strip(), req.ssl)
    try:
        engine = dbconn.make_engine(info)
        dbconn.test_connection(engine)
    except dbconn.ConnectionFailed as exc:
        raise HTTPException(400, str(exc))
    session = _start(
        engine,
        dict(
            database=info.database,
            host=info.host,
            collection=indexer.collection_name(info.host, info.port, info.user, info.database),
            notes=req.notes,
        ),
        req.share_samples,
    )
    return _connect_payload(session)


@app.post("/api/connect/demo")
def connect_demo(request: Request):
    if not config.ENABLE_DEMO:
        raise HTTPException(404, "The sample database is turned off on this server.")
    if not connect_limiter.allow(_ip(request)):
        raise HTTPException(429, "Too many connection attempts. Wait a minute and try again.")
    engine = dbconn.make_engine_from_url(demo.demo_url())
    session = _start(
        engine,
        dict(database="sample_shop", host="built-in", collection="qb_sample_shop", demo=True),
        share_samples=True,
    )
    return _connect_payload(session)


@app.get("/api/status")
def status(x_session_id: str | None = Header(default=None)):
    s = _session(x_session_id)
    snap = s.job.snapshot()
    snap["database"] = s.database
    if s.job.status == "done":
        snap["schema"] = [
            {
                "name": t.name,
                "rows": t.row_estimate,
                "view": t.is_view,
                "description": s.job.descriptions.get(t.name, ""),
                "columns": t.columns,
                "foreign_keys": t.foreign_keys,
            }
            for t in s.schema.tables.values()
        ]
    return snap


@app.post("/api/query")
def query(req: QueryRequest, x_session_id: str | None = Header(default=None)):
    s = _session(x_session_id)
    if s.job.status != "done":
        raise HTTPException(409, "Still indexing your database. Try again in a moment.")
    if not query_limiter.allow(s.id):
        raise HTTPException(429, "You're asking too fast. Wait a few seconds.")
    return pipeline.answer(s, req.question.strip())


@app.post("/api/reindex")
def reindex(x_session_id: str | None = Header(default=None)):
    s = _session(x_session_id)
    if s.job.status == "running":
        raise HTTPException(409, "Indexing is already running.")
    s.schema = dbconn.introspect(s.engine)
    s.job = indexer.IndexJob()
    threading.Thread(
        target=indexer.run_index,
        args=(s.job, s.engine, s.schema, s.collection, True, True),
        daemon=True,
    ).start()
    return {"ok": True}


@app.delete("/api/session")
def disconnect(x_session_id: str | None = Header(default=None)):
    if x_session_id:
        store.delete(x_session_id)
    return {"ok": True}


@app.exception_handler(Exception)
def unhandled(_request: Request, exc: Exception):
    return JSONResponse({"detail": f"Unexpected error: {dbconn.friendly_error(exc)}"}, status_code=500)


app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
def index():
    return FileResponse(os.path.join(STATIC, "index.html"))
