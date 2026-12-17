"""Real MySQL/MariaDB integration test. Skipped unless QB_TEST_MYSQL=host:port:user:password:db."""
import os
import time

import pytest
from fastapi.testclient import TestClient

from app import dbconn, llm, retriever
from app.main import app
from app.sessions import store

spec = os.getenv("QB_TEST_MYSQL")
pytestmark = pytest.mark.skipif(not spec, reason="set QB_TEST_MYSQL=host:port:user:password:db")
client = TestClient(app)


def fake_chat(system, user, max_tokens=1500):
    if "document database tables" in system:
        return "A row describes one record."
    if "suggest questions" in system:
        return '["How many orders per city?"]'
    if "answer a business question" in system:
        return "Done."
    return "SELECT c.country, COUNT(*) AS orders FROM orders o JOIN customers c ON c.customer_id = o.customer_id GROUP BY c.country"


@pytest.fixture
def sid(monkeypatch):
    monkeypatch.setattr(llm, "chat", fake_chat)
    host, port, user, pw, db = spec.split(":")
    r = client.post("/api/connect", json=dict(host=host, port=int(port), user=user, password=pw, database=db))
    assert r.status_code == 200, r.text
    sid = r.json()["session_id"]
    for _ in range(100):
        st = client.get("/api/status", headers={"x-session-id": sid}).json()
        if st["status"] != "running" and st["status"] != "queued":
            break
        time.sleep(0.2)
    assert st["status"] == "done", st
    return sid


def test_mysql_index_and_query(sid):
    st = client.get("/api/status", headers={"x-session-id": sid}).json()
    by = {t["name"]: t for t in st["schema"]}
    assert set(by) == {"customers", "suppliers", "products", "orders", "order_details"}
    assert by["orders"]["foreign_keys"][0]["ref_table"] == "customers"
    assert any(c["pk"] for c in by["orders"]["columns"])
    d = client.post("/api/query", json={"question": "orders by country"}, headers={"x-session-id": sid}).json()
    assert d["error"] is None, d
    assert d["columns"] == ["country", "orders"]
    assert sum(r[1] for r in d["rows"]) == 10


def test_retrieval_and_fk_expansion(sid):
    s = store.get(sid)
    ctx, tables = retriever.retrieve(s.collection, s.schema, "order freight", k=1)
    assert tables, "nothing retrieved"
    # k=1 asks for one table, but every foreign-key parent of what was found must be added too
    for t in tables[:1]:
        for fk in s.schema.tables[t].foreign_keys:
            assert fk["ref_table"] in tables
    assert len(tables) > 1
    assert "Known values" in retriever.retrieve(s.collection, s.schema, "customers by country", k=5)[0]


def test_database_itself_is_read_only(sid):
    s = store.get(sid)
    with pytest.raises(Exception) as e:
        dbconn.run_select(s.engine, "INSERT INTO customers (customer_id) VALUES ('ZZZZZ')", 10)
    assert "read" in str(e.value).lower()
    cols, rows, _ = dbconn.run_select(s.engine, "SELECT COUNT(*) FROM customers", 10)
    assert rows == [[10]]
