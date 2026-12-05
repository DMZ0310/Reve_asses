# Asset Desk

A small hardware-asset management app: browse and edit ~300 messy device records, and review **AI-proposed data-quality fixes that a person approves or rejects**. Nothing changes without an explicit approval.

| Service | Tech | URL |
|---|---|---|
| `backend` | Python 3.12, FastAPI, SQLite | http://localhost:8000 (docs at `/docs`) |
| `frontend` | **Streamlit** (see [Frontend choice](#frontend-choice-and-deviation-from-the-brief)) | http://localhost:8501 |

## Run it

```bash
docker compose up --build        # from a clean clone; no API key needed
```

Open http://localhost:8501. The CSV is imported automatically on first start (300 devices) and stored in a Docker volume, so edits survive restarts. `docker compose down -v` resets to the original data.

The AI assistant runs in **mock mode by default** (deterministic, offline, no key). To use a real model, copy `.env.example` to `.env`:

```bash
AI_MODE=remote
LLM_API_KEY=...                                    # never commit .env (it is git-ignored)
LLM_API_URL=https://api.openai.com/v1/chat/completions   # any OpenAI-compatible endpoint
LLM_MODEL=gpt-4o-mini
```

If `AI_MODE=remote` but no key is set, the backend logs a warning and falls back to mock mode; the UI always shows which provider is active.

**Without Docker:**

```bash
cd backend  && pip install -r requirements-dev.txt && DATABASE_PATH=./assetdesk.db uvicorn app.main:app --port 8000
cd frontend && pip install -r requirements-dev.txt && API_URL=http://localhost:8000 streamlit run app.py
```

**Tests** (128 total, none need network or a key):

```bash
cd backend  && pytest -q     # 114 tests
cd frontend && pytest -q     #  14 tests
```

## What the AI assistant covers

Detection is **deterministic code** (`backend/app/quality.py`); the AI proposes what to do about each finding. Counts below are for the supplied CSV (`GET /quality/report`).

| Issue | Found in data | AI may propose a value? | What happens |
|---|---|---|---|
| Missing serial number | 12 | **No** | Explains the problem; a person types the real serial from the device label |
| Duplicate serial number (case/space-insensitive, across all records) | 16 records (8 serials) | **No** | Lists the other records sharing it; a person decides which is wrong |
| Duplicate asset tag | 0 (detector tested on synthetic data) | **No** | Same as above; a person assigns a new unique tag |
| Warranty end before purchase date | 9 | **No** | Explains the gap; either date could be wrong, so a person checks the invoice |
| Country spelling (`DE`, `U.K.`, `Espana`, …) | 36 | Yes, allow-list only | e.g. `DE → Germany`; unknown values (e.g. "Atlantis") get **no** suggestion |
| Status variants (`IN USE`, `instock`, `Under repair`, …) | 30 | Yes, allow-list only | `Assigned`/`Spare` are mapped but flagged **medium** confidence |
| Manufacturer spelling (`hp`, `Dell Inc.`, `Hewlett-Packard`) | 18 | Yes, allow-list only | |
| Non-ISO dates (`22/07/2026`) | 15 | Yes, pure re-format only | Day-first assumed (the file contains `22/07`, `24/11`…); if day and month are both ≤ 12 the confidence is capped at **medium** |
| Missing / negative cost | 3 | **No** | A price cannot be inferred |

### Safety design (why it won't invent values)

1. **Policy lives in code, not the prompt.** For the "No" rows above, any value the model returns is *discarded* and the item becomes `needs_review` with a visible note.
2. **Strict structured output.** The model must return `{suggested_value, reason, confidence}`; unknown keys, wrong types, bad enums, or missing fields are rejected (Pydantic, `extra="forbid"`). Fenced JSON is tolerated, prose is not.
3. **Semantic checks.** Country/status/manufacturer must be in the canonical list; a date suggestion must contain the same digits as the original (it may re-format but never change a date); a suggestion equal to the current value is rejected.
4. **Failures degrade safely.** Timeouts, HTTP errors, and malformed output become a `needs_review` item (with the reason) instead of aborting the scan. Timeouts/5xx/429 are retried (`LLM_MAX_RETRIES`); 4xx is not. Failed items are retried on the next scan.
5. **Prompt-injection hygiene.** Record contents are sent as JSON data and the system prompt says to treat them as untrusted; anything the model returns still goes through checks 1-3.
6. **Cost control.** Value-mapping issues are asked once per *distinct value* (36 country variants → a handful of calls), not once per row.

### Human approval and preserving originals

- `POST /quality/scan` only writes rows to a `suggestions` table. **Device records are never touched** (asserted in tests by snapshotting all devices before/after).
- A device changes only on `POST /suggestions/{id}/approve`. Approval re-validates the value with the *same rules as a manual edit*, applies it in one transaction, and writes `device_history` (old value, new value, source, suggestion id).
- `POST /suggestions/{id}/reject` leaves the record untouched; rejected suggestions are not re-proposed on rescan.
- If the record changed after the suggestion was made, approval is refused (`409`) and the suggestion is marked `superseded`.
- Items the AI could not fill (`needs_review`) can only be resolved if a human **types the value** (`{"value": "..."}`), which is validated and uniqueness-checked; there is no way to "approve" an empty suggestion.
- The raw imported values are stored as-is. Normalised values (`country_norm`, `status_norm`, …) are separate, read-only helper columns used for filtering and the dashboard, so `DE` and `Germany` filter and count together while the record still shows what was imported until you approve a fix.

## Architecture

```
Streamlit UI ──HTTP──▶ FastAPI ──▶ SQLite (devices, suggestions, device_history)
                          │
                          └─▶ AI provider: MockProvider | RemoteProvider (OpenAI-compatible, httpx)
```

```
backend/app/
  normalization.py   canonical vocabularies, alias tables, date parsing
  quality.py         deterministic detectors + per-issue-type AI policy
  ai/providers.py    mock + remote providers (timeouts, retries, key from env)
  ai/validation.py   schema + semantic validation of model output
  suggestions.py     scan → suggest → approve / reject workflow
  devices.py         queries, field validation, audited updates (shared by manual edits and approvals)
  main.py, routes_quality.py, schemas.py, db.py, importer.py, config.py
```

### API

| Method | Path | Notes |
|---|---|---|
| GET | `/devices` | `q`, `country`, `status`, `device_type`, `manufacturer`, `sort`, `order`, `page`, `page_size` (≤200) |
| GET / PATCH | `/devices/{id}` | PATCH is partial; `422` field errors, `409` duplicate tag/serial, `404` |
| GET | `/devices/{id}/history`, `/devices/filters`, `/meta`, `/summary`, `/health` | Summary counts by status / country / type |
| GET | `/quality/report` | Live issue counts, no AI, nothing stored |
| POST | `/quality/scan` | Optional `{"issue_types": [...]}`; idempotent |
| GET | `/suggestions` | `status` (`open`,`pending`,`needs_review`,`approved`,`rejected`,`superseded`,`all`), `issue_type`, paging |
| POST | `/suggestions/{id}/approve` · `/reject` | Approve accepts optional `{"value", "note"}` |

## Key decisions and trade-offs

- **SQLite, plain `sqlite3`.** 300 rows and one writer; zero setup and the volume is a single file. No ORM, so SQL is explicit and easy to review. Trade-off: no migrations tool and no concurrent-writer scaling; Postgres + Alembic is the obvious next step.
- **`asset_tag` / `serial_number` are not UNIQUE in the schema.** The data contains duplicates and the app has to store and flag them. Instead, *new* duplicates are blocked at edit time (`409`), while unrelated edits to an already-duplicated record still work.
- **Import is lossless, normalisation is opt-in.** Cleaning on import would be faster but would silently destroy the evidence the reviewer needs.
- **Deterministic detection, AI for resolution.** Models are unreliable at *finding* duplicates across 300 rows and unnecessary for it; they add value in explanations and ambiguous mappings. This also keeps the mock and remote modes behaviourally comparable.
- **Day-first date assumption.** Justified by unambiguous rows in the file (`22/07/2026`), but ambiguous ones are capped at medium confidence and say so.
- **`Assigned` → `In Use` and `Spare` → `In Stock`** are judgment calls, so they are medium confidence and the reason says why.
- **Synchronous scan.** One request runs detection and all model calls (4 threads). Fine at this size (mock: well under a second); a real deployment would run it as a background job with progress.
- **No authentication.** Out of scope for the exercise; "who approved" is therefore not recorded. Would be the first production addition.

## Frontend choice and deviation from the brief

The brief suggests a Node.js front end. **This project uses Streamlit instead**, as a separate Python service that talks to the FastAPI backend only over HTTP (the backend is fully usable without it via `/docs`). Reasons: it was a requirement of this submission to use Streamlit, and it lets the review queue, table, forms, and dashboard be built with very little code. Trade-offs: less control over layout and styling than a React app, a full-script-rerun model (state lives in `st.session_state`), and no client-side routing. The UI still covers the brief: searchable/filterable/sortable paginated table, edit form with field-level API errors, dashboard (metrics + charts), and loading, empty, and error states (the API being down shows an error message, not a stack trace; this is tested).

## Testing

128 automated tests. Backend (114): normalisation, every detector, device API (search, filters, sort, pagination, validation, conflicts, 404/422), AI output validation, remote-provider failure modes (timeout, 5xx retry, 4xx no-retry, key never in errors, malformed output), and the whole approval workflow (scan never mutates; approve applies + audits; reject leaves record; double decisions; stale suggestions; human-supplied values; rescan idempotency; a lying/garbage model is neutralised). Frontend (14): API client error handling and Streamlit `AppTest` runs against a fake API (approve/reject call the right endpoints, no approve path for empty suggestions, API-down states). I also broke the safety rules on purpose (disabled the "never invent a value" policy and the stale check) to confirm the tests fail when they should.

CI (`.github/workflows/ci.yml`, the one stretch item): ruff + pytest for both services, and a `docker compose build`.

## What I'd do with more time

- Background scan job with progress; per-suggestion audit of *who* approved (needs auth).
- Bulk approve for high-confidence mappings (still one explicit action, with a preview).
- Fuzzy duplicate detection (same model + near-identical serial, transposed characters).
- Postgres + migrations; pagination cursors; rate limiting on scan.
- Real-model evaluation set (precision of suggestions vs. a hand-labelled sample) before trusting remote mode.
- Browser-level (Playwright) tests of the Streamlit UI.

## Time taken

_To fill in before submitting: ____ hours (breakdown by section of the brief)._

## Where AI tools were used

_Edit to match your actual use before submitting._ This project was built with **Claude (Anthropic) as an AI coding assistant**, which generated the first versions of the backend, the Streamlit UI, the tests, the Dockerfiles, and this README from the brief. Design decisions above (deterministic detection, policy-in-code for what the model may never fill, preserve-until-approved) were reviewed and are mine to explain. The runtime AI feature uses the mock provider by default and any OpenAI-compatible endpoint when configured.

## Notes on the data

The supplied file is `devices_setA.csv`; it is committed unchanged as `backend/data/devices.csv` (the name the brief uses). Only the supplied data is used.
