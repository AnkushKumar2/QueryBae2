# QueryBae

**Ask your MySQL database questions in plain English.**

QueryBae connects to a MySQL database, learns what every table contains, and turns natural-language questions into SQL. It runs the query on a read-only connection and shows a short answer, the rows, an automatic chart, and the exact SQL that produced them.

Instead of sending the whole schema to the model on every question, QueryBae indexes it once into a ChromaDB vector store and retrieves only the tables that matter for each question (retrieval-augmented generation). That keeps prompts small, so it works on databases with hundreds of tables.

## Features

- **Connect and ask.** Enter your MySQL details in the browser. QueryBae indexes the database in the background and shows progress table by table.
- **Retrieval-augmented SQL generation.** Table descriptions are stored in ChromaDB, and only the relevant tables, plus the tables they join to, go into the prompt.
- **Value-aware.** It remembers the values of small text columns (for example country names), so "orders from Germany" matches the right column and spelling.
- **Answers, not just SQL.** Each question returns a one- or two-sentence answer, a rows table, an automatic chart, the SQL with a copy button, and a CSV download.
- **Self-correcting.** If the database rejects a query, the error goes back to the model for up to two more tries.
- **Follow-up questions.** The last two questions are kept as context, so "now only for Germany" works.
- **Your own business rules.** Add plain-English notes, or a `knowledge/<database>.md` file, to define things like "revenue".
- **Read-only and safe.** Model-written SQL is validated before it runs, and the connection itself is read-only with a timeout and row cap.
- **Reuses the index.** Reconnecting to an unchanged database skips indexing. A schema change triggers a fresh index.
- **Built-in sample database.** Try it without a MySQL server.

## How it works

```
Connect ──▶ Index (once) ──▶ Ask
              │                │
   read tables, keys,          question ──▶ ChromaDB finds the relevant tables
   foreign keys, samples       ──▶ add join tables via foreign keys
   LLM describes each table    ──▶ prompt = question + schema + known values + your notes
   store in ChromaDB           ──▶ LLM writes SQL ──▶ safety check ──▶ run read-only
                               ──▶ on error, retry with the message ──▶ rows + short answer
```

1. **Connect.** The browser sends your credentials to the API. QueryBae opens a read-only connection, tests it, reads the schema (tables, columns, primary keys, foreign keys, row estimates), and starts an indexing job in the background.
2. **Index** (`app/indexer.py`). For each table, QueryBae takes a few sample rows and asks the LLM for a two-sentence description. The description, columns and keys are stored as one ChromaDB document. A second document lists the known values of small text columns. A fingerprint of the schema lets QueryBae reuse the index next time.
3. **Retrieve** (`app/retriever.py`). The question is embedded and compared with the stored documents. The closest tables are selected, and tables they point to through foreign keys are added so the model can join them.
4. **Generate** (`app/pipeline.py`). The prompt contains the rules, your business notes, the retrieved schema, known values and recent conversation. The model returns SQL and states any assumption it made.
5. **Validate and run** (`app/sql_guard.py`, `app/dbconn.py`). The SQL must be a single `SELECT` or `WITH` statement. It then runs read-only with a timeout and a row cap. A database error triggers a retry.
6. **Answer.** The model summarises the first rows in plain language. The browser shows the answer, rows, chart and SQL.

## Tech stack

| Layer | Technology | Why |
|---|---|---|
| Language | Python 3 | The standard language for AI and data work, with libraries for everything below. |
| API | FastAPI, Uvicorn | Small and fast, validates requests with Pydantic, and generates API docs automatically. |
| Database access | SQLAlchemy, PyMySQL | SQLAlchemy reads any schema through one interface, manages connections, and lets us set every session read-only. PyMySQL is pure Python, so it installs without system libraries. |
| Vector store | ChromaDB | Runs inside the app with no separate server, stores the index on disk, and includes an embedding function. |
| Embeddings | all-MiniLM-L6-v2 (via ChromaDB, ONNX Runtime) | Small, runs on CPU, and costs nothing per call. Good enough to match questions to table descriptions. |
| LLM | Groq, through the OpenAI-compatible `openai` SDK | Fast responses and a free tier. Because the API is OpenAI-compatible, you can switch provider or model with three settings. |
| Configuration | python-dotenv | Keeps keys and limits in a `.env` file instead of in code. |
| Frontend | HTML, CSS and JavaScript, no framework | No build step, one place to serve from, and little to maintain. Fonts and Chart.js are bundled, so it needs no CDN. |
| Charts | Chart.js | Draws bar and line charts from the result rows. |
| Sample data | SQLite | The built-in sample database needs no server. |

## Run it locally

```bash
python -m venv venv && source venv/bin/activate      # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                  # then set LLM_API_KEY
uvicorn app.main:app --reload
```

Open http://localhost:8000. Enter your MySQL details, or click **Try the sample shop database** to see it work without a database. The first indexing run downloads the small embedding model once.

To load the bundled sample data into your own MySQL, create an empty database and run `DB_USER=root DB_PASSWORD=... DB_NAME=querybae python import_data.py`.



## Configuration

See `.env.example`. The important settings are `LLM_API_KEY`, `LLM_BASE_URL` and `LLM_MODEL` (any OpenAI-compatible API), `CHROMA_DIR`, `MAX_ROWS`, `QUERY_TIMEOUT_S` and `BLOCK_PRIVATE_HOSTS`.

## Security and privacy

- Connections are opened read-only (`SET SESSION TRANSACTION READ ONLY`) with a server-side timeout. You should still connect with a MySQL user that only has `SELECT`.
- Model-written SQL is checked before it runs: one statement, `SELECT` or `WITH` only, and no `INTO OUTFILE`, `SLEEP`, locking reads and similar.
- Passwords live in server memory for the session and are dropped after `SESSION_TTL_MIN` idle minutes. They are never written to disk or logged.
- Table names, column names, your questions, and (unless switched off at connect time) sample rows and common column values are sent to the LLM provider. Don't point this at data you can't share with that provider.
- All text from the server is rendered with `textContent`, and CSV exports neutralise spreadsheet formulas.

## Limits worth knowing

- Sessions are held in memory, so run a single server process.
- The answer sentence is written by the LLM from the first 15 rows. The table and SQL are the source of truth.
- Indexing makes one LLM call per table (up to `MAX_TABLES`, default 300). If the LLM is rate-limited, tables fall back to a plain description built from their columns, and the progress screen marks them "names only".

## Project layout

```
app/
  main.py        FastAPI routes
  dbconn.py      connect, introspect, run read-only queries
  indexer.py     builds the ChromaDB index (background job and progress)
  retriever.py   question -> relevant tables
  pipeline.py    question -> SQL -> rows -> answer, with retries
  sql_guard.py   SQL validation
  sessions.py    in-memory sessions and rate limits
  llm.py, embeddings.py, config.py, demo.py
static/          the frontend (plain HTML, CSS, JS; fonts and Chart.js are bundled)
knowledge/       optional per-database business rules: <database_name>.md
Database/        sample CSVs
```

## License

MIT