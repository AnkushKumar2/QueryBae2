# QueryBae

Connect a MySQL database, and ask it questions in plain English. QueryBae indexes your schema, writes the SQL, runs it read-only, and shows the answer, the rows, a chart, and the query itself.

## How it works

```
Connect ─▶ Index (once) ─▶ Ask
              │               │
   describe each table        question ─▶ ChromaDB finds the relevant tables
   with an LLM, store in      ─▶ prompt = question + schema + known values + your notes
   ChromaDB                   ─▶ LLM writes SQL ─▶ safety check ─▶ run (read-only)
                              ─▶ retry with the error if it fails ─▶ rows + short answer
```

**Indexing** (`app/indexer.py`). When you connect, QueryBae reads every table's columns, keys and foreign keys, takes a few sample rows, and asks the LLM for a two-sentence description of each table. Each description becomes a document in ChromaDB. A second document per table lists the values of small text columns (for example every country), so "orders from Germany" can be matched to the right column and spelling. The index is reused next time you connect to the same database, and rebuilt when the schema changes.

**Retrieval** (`app/retriever.py`). The question is embedded and the closest tables are fetched. Tables that those tables point to through foreign keys are added, so the model can join them. Only these tables go into the prompt, so a database with hundreds of tables still fits.

**Generation and safety** (`app/pipeline.py`, `app/sql_guard.py`). The model writes SQL and states any assumption it made. The SQL must be exactly one `SELECT`/`WITH` statement or it is refused. It then runs on a connection that is read-only at the database level, with a timeout and a row cap. If MySQL returns an error, the error goes back to the model for up to two more tries.

## Run it locally

```bash
python -m venv venv && source venv/bin/activate      # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                  # then set LLM_API_KEY
uvicorn app.main:app --reload
```

Open http://localhost:8000. Enter your MySQL details, or click **Try the sample shop database** to see it work without a database.

To load the bundled sample data into your own MySQL: `DB_USER=root DB_PASSWORD=... DB_NAME=querybae python import_data.py` (create the database first).

## Deploy

### Docker

```bash
docker compose up --build        # http://localhost:8000
```

The image downloads the embedding model at build time and keeps the ChromaDB index in a volume at `/data`.

### Render, Railway, Fly.io

Any host that runs a Dockerfile works. `render.yaml` is included for Render.

- Set `LLM_API_KEY`.
- Attach a persistent disk at `/data` so the index survives restarts (without one the app still works; it re-indexes on the next connect).
- Give it at least 1 GB RAM.
- **For a public site set `BLOCK_PRIVATE_HOSTS=true`**, so visitors can't make your server connect to its own network.
- The user's database must be reachable from the internet, or from your host's network. A database on someone's laptop is not.

## Configuration

See `.env.example`. The important ones: `LLM_API_KEY`, `LLM_BASE_URL` and `LLM_MODEL` (any OpenAI-compatible API), `CHROMA_DIR`, `MAX_ROWS`, `QUERY_TIMEOUT_S`, `BLOCK_PRIVATE_HOSTS`.

## Security and privacy

- Connections are opened read-only (`SET SESSION TRANSACTION READ ONLY`) with a server-side timeout. You should still connect with a MySQL user that only has `SELECT`.
- Model-written SQL is checked before it runs: one statement, `SELECT`/`WITH` only, no `INTO OUTFILE`, `SLEEP`, locking reads and similar.
- Passwords live in server memory for the session and are dropped after `SESSION_TTL_MIN` idle minutes. They are never written to disk or logged.
- Table names, column names, your questions, and (unless switched off at connect time) sample rows and common column values are sent to the LLM provider. Don't point this at data you can't share with that provider.
- All text from the server is rendered with `textContent`, and CSV exports neutralise spreadsheet formulas.

## Limits worth knowing

- Sessions are in memory, so run **one** server process. To scale out you would move sessions to Redis.
- The answer sentence is written by the LLM from the first 15 rows. The table and SQL are the source of truth.
- Very large databases: indexing makes one LLM call per table (up to `MAX_TABLES`, default 300). If the LLM is rate-limited, tables fall back to a plain description built from their columns, and the progress screen marks them "names only".

## Tests

```bash
pip install -r requirements-dev.txt
pytest                                                   # uses the built-in SQLite sample and a fake LLM
QB_TEST_MYSQL=host:3306:user:password:db pytest          # also runs the real-MySQL tests
```

## Project layout

```
app/
  main.py        FastAPI routes
  dbconn.py      connect, introspect, run read-only queries
  indexer.py     builds the ChromaDB index (background job + progress)
  retriever.py   question -> relevant tables
  pipeline.py    question -> SQL -> rows -> answer, with retries
  sql_guard.py   SQL validation
  sessions.py    in-memory sessions and rate limits
  llm.py, embeddings.py, config.py, demo.py
static/          the frontend (plain HTML, CSS, JS; fonts and Chart.js are bundled)
knowledge/       optional per-database business rules: <database_name>.md
Database/        sample CSVs
tests/
```

## License

MIT
