"""End-to-end test on the built-in demo DB with a fake LLM (no network needed)."""
import time

import pytest
from fastapi.testclient import TestClient

from app import llm
from app.main import app
from app.sql_guard import UnsafeSQL, validate

client = TestClient(app)
CALLS = {"sql": []}


def fake_chat(system, user, max_tokens=1500):
    if "document database tables" in system:
        return "One row per record. Notable columns are keys and amounts."
    if "suggest questions" in system:
        return '["How many orders are there?", "Top customers by orders"]'
    if "answer a business question" in system:
        return "There are 10 orders."
    CALLS["sql"].append(system)
    if "previous SQL failed" in user:
        return "-- Assumption: counted all orders\nSELECT COUNT(*) AS n FROM orders"
    if "boom" in user:
        return "SELECT * FROM missing_table"
    if "drop" in user:
        return "SELECT 1; DROP TABLE orders"
    return "```sql\n-- Assumption: country means customers.country\nSELECT country, COUNT(*) AS customers FROM customers GROUP BY country\n```"


@pytest.fixture(autouse=True)
def _patch(monkeypatch):
    monkeypatch.setattr(llm, "chat", fake_chat)
    CALLS["sql"].clear()


def connect_demo():
    r = client.post("/api/connect/demo")
    assert r.status_code == 200, r.text
    sid = r.json()["session_id"]
    for _ in range(100):
        st = client.get("/api/status", headers={"x-session-id": sid}).json()
        if st["status"] in ("done", "error"):
            return sid, st
        time.sleep(0.1)
    raise AssertionError("indexing never finished")


def test_index_and_schema():
    sid, st = connect_demo()
    assert st["status"] == "done", st
    names = {t["name"] for t in st["schema"]}
    assert names == {"customers", "suppliers", "products", "orders", "order_details"}
    assert st["suggestions"][0] == "How many orders are there?"
    assert all(v == "done" for v in st["tables"].values())


def test_query_success_and_assumption():
    sid, _ = connect_demo()
    r = client.post("/api/query", json={"question": "customers per country"}, headers={"x-session-id": sid})
    d = r.json()
    assert d["error"] is None, d
    assert d["columns"] == ["country", "customers"]
    assert d["assumption"].startswith("country means")
    assert "customers" in d["tables"]
    assert d["tables_used"] == ["customers"]  # only tables the SQL really touches
    assert d["summary"]


def test_retry_after_sql_error():
    sid, _ = connect_demo()
    r = client.post("/api/query", json={"question": "boom please"}, headers={"x-session-id": sid})
    d = r.json()
    assert d["error"] is None and d["attempts"] == 2 and d["rows"] == [[10]]


def test_destructive_sql_is_blocked():
    sid, _ = connect_demo()
    r = client.post("/api/query", json={"question": "drop it"}, headers={"x-session-id": sid})
    d = r.json()
    assert d["error"] and "single statement" in d["error"]
    assert d["rows"] == []
    # table still there
    r = client.post("/api/query", json={"question": "customers per country"}, headers={"x-session-id": sid})
    assert r.json()["error"] is None


def test_requires_session():
    assert client.post("/api/query", json={"question": "hello"}).status_code == 401


def test_bad_mysql_credentials_give_friendly_error():
    r = client.post("/api/connect", json={"host": "127.0.0.1", "port": 1, "user": "x", "password": "secret", "database": "d"})
    assert r.status_code == 400
    assert "secret" not in r.text


def test_reuse_index_second_connect():
    connect_demo()
    sid, st = connect_demo()
    assert st["reused"] is True


@pytest.mark.parametrize("bad", ["DROP TABLE x", "SELECT 1; SELECT 2", "SELECT SLEEP(5)"])
def test_guard(bad):
    with pytest.raises(UnsafeSQL):
        validate(bad)
