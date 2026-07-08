# LangSmith evaluator feedback → Main DB

Saves LangSmith automated-evaluator scores (sales_ai_answer_relevance,
sales_ai_hallucination, sales_ai_intent, sales_ai_knowledge_retention,
sales_ai_tool_selection, sales_ai_trajectory_accuracy, …) into the **main db**.
Each eval is stored under its own name (the `eval_name` column).

## Files

- `sql/ai_langsmith_eval_feedback.sql` — reference table DDL. **Tech team turns this into the migration** (targets the MAIN db, not comms).
- `app/database_main.py` — separate connection pool for the main db (`get_main_postgres_connection`, `main_postgres_pool`).
- `app/agent_fleet/utils/langsmith_eval_feedback.py` — pulls evaluator feedback from LangSmith and upserts each eval into the table.
- `scripts/ingest_eval_feedback.py` — batch/cron entrypoint.
- `.env.example` — required creds.

## How it works

Evaluator feedback lands in LangSmith **after** the run finishes (each evaluator
is itself an async run), so it's pulled on a schedule rather than inline. The
runner pulls root runs for the project over a time window, fetches their
feedback, and upserts. Upserts are idempotent on the LangSmith feedback UUID, so
overlapping windows are safe.

```
cron ─▶ scripts/ingest_eval_feedback.py
          └▶ ingest_eval_feedback(project, hours_back)
               ├▶ Client.list_runs(project, window)      → run_ids
               ├▶ Client.list_feedback(run_ids)          → eval scores
               └▶ save_eval_feedback_to_db()             → main db upsert
```

Join back to trace data (comms db) in application code on `run_id`:
`ai_langsmith_eval_feedback.run_id == ai_langsmith_traces.run_id`.

## Run

```bash
python -m scripts.ingest_eval_feedback --project sales-ai-staging --hours-back 6
```

Suggested cron (every 15 min, 6h look-back to catch late evaluator feedback):

```
*/15 * * * *  cd /path/to/app && python -m scripts.ingest_eval_feedback --hours-back 6
```

## Notes for integration

- `user-feedback` is skipped by default (already on `ai_langsmith_traces.feedback_score`). Set `EVAL_FEEDBACK_EXCLUDE_KEYS=` (empty) to store everything.
- `database_main.py` is standalone. If the repo already has a main-db pool, delete this file and re-export that pool as `get_main_postgres_connection` / `main_postgres_pool`.
