"""
LangSmith Evaluator Feedback -> Main DB.

Companion to langsmith_trace_logger.py. That module writes trace Input/Output/
Metadata (and a single user thumbs-up/down `feedback_score`) to ai_langsmith_traces
in the COMMS db. This module handles the automated *evaluator* feedback that
LangSmith attaches to runs asynchronously — e.g.:

    sales_ai_answer_relevance
    sales_ai_hallucination
    sales_ai_intent               (categorical, value like "SMALL_TALK")
    sales_ai_knowledge_retention
    sales_ai_tool_selection
    sales_ai_trajectory_accuracy

Each eval is stored under its own name (the LangSmith feedback `key`) as one row
in ai_langsmith_eval_feedback on the MAIN db.

Why a batch pull (not inline):
  Evaluator feedback lands *after* the run finishes (the evaluator is itself an
  async run). So we pull it on a schedule over a time window and upsert. Upserts
  are idempotent on the LangSmith feedback UUID, so overlapping windows are safe.

Public API:
  ingest_eval_feedback(project, hours_back=..., ...) -> summary dict   # batch/cron
  ingest_eval_feedback_for_runs(run_ids, project=None) -> summary dict # targeted
  save_eval_feedback_to_db(rows) -> int                                # low-level
"""
import logging
import os
from datetime import datetime, timedelta, timezone

from langsmith import Client

logger = logging.getLogger(__name__)

# Feedback keys to skip. "user-feedback" is the thumbs up/down already stored on
# ai_langsmith_traces.feedback_score via langsmith_trace_logger.update_trace_feedback,
# so we don't duplicate it here. Override with EVAL_FEEDBACK_EXCLUDE_KEYS (comma-sep).
_DEFAULT_EXCLUDE = {"user-feedback"}


def _excluded_keys():
    raw = os.getenv("EVAL_FEEDBACK_EXCLUDE_KEYS")
    if raw is None:
        return set(_DEFAULT_EXCLUDE)
    return {k.strip() for k in raw.split(",") if k.strip()}


def _chunked(seq, size):
    for i in range(0, len(seq), size):
        yield seq[i:i + size]


def _feedback_to_row(fb, project=None):
    """Normalise a LangSmith Feedback object into a DB row dict. Tolerant of SDK
    attribute differences (uses getattr with defaults)."""
    src = getattr(fb, "feedback_source", None)
    source_label = None
    if src is not None:
        # feedback_source may carry the evaluator name in metadata.
        meta = getattr(src, "metadata", None) or {}
        source_label = (
            meta.get("__run", {}).get("name")
            if isinstance(meta, dict) and isinstance(meta.get("__run"), dict)
            else None
        ) or getattr(src, "type", None)

    value = getattr(fb, "value", None)
    if value is not None and not isinstance(value, str):
        value = str(value)

    return {
        "feedback_id": str(getattr(fb, "id", None)),
        "run_id": str(getattr(fb, "run_id", None)),
        "trace_id": (str(getattr(fb, "trace_id", None))
                     if getattr(fb, "trace_id", None) else None),
        "eval_name": getattr(fb, "key", None),
        "score": getattr(fb, "score", None),
        "value": value,
        "comment": getattr(fb, "comment", None),
        "project": project,
        "source": source_label,
        "feedback_created_at": getattr(fb, "created_at", None),
    }


def save_eval_feedback_to_db(rows):
    """
    Upsert a list of eval-feedback row dicts into ai_langsmith_eval_feedback
    (main db). Idempotent on feedback_id. Returns number of rows written.
    """
    if not rows:
        return 0

    # Imported lazily so importing this module never hard-fails if the main
    # pool isn't configured yet (mirrors langsmith_trace_logger's lazy import).
    from app.database_main import get_main_postgres_connection, main_postgres_pool

    if main_postgres_pool is None:
        logger.warning("[EVAL_FEEDBACK] Main DB pool not configured; skipping save.")
        return 0

    written = 0
    try:
        with get_main_postgres_connection() as conn:
            with conn.cursor() as cur:
                for r in rows:
                    if not r.get("feedback_id") or not r.get("run_id") or not r.get("eval_name"):
                        continue
                    cur.execute(
                        """
                        INSERT INTO ai_langsmith_eval_feedback (
                            feedback_id, run_id, trace_id,
                            eval_name, score, value, comment,
                            project, source, feedback_created_at
                        ) VALUES (
                            %s::uuid, %s::uuid, %s::uuid,
                            %s, %s, %s, %s,
                            %s, %s, %s
                        )
                        ON CONFLICT (feedback_id) DO UPDATE SET
                            score               = EXCLUDED.score,
                            value               = EXCLUDED.value,
                            comment             = EXCLUDED.comment,
                            project             = EXCLUDED.project,
                            source              = EXCLUDED.source,
                            feedback_created_at = EXCLUDED.feedback_created_at,
                            updated_at          = now()
                        """,
                        (
                            r["feedback_id"],
                            r["run_id"],
                            r["trace_id"],
                            r["eval_name"],
                            r["score"],
                            r["value"],
                            r["comment"],
                            r["project"],
                            r["source"],
                            r["feedback_created_at"],
                        ),
                    )
                    written += 1
                conn.commit()
        logger.info(f"[EVAL_FEEDBACK] Upserted {written} eval-feedback rows.")
    except Exception as e:
        logger.warning(f"[EVAL_FEEDBACK] Failed to save eval feedback: {e}")
    return written


def ingest_eval_feedback_for_runs(run_ids, project=None, client=None):
    """
    Pull evaluator feedback for a specific set of run_ids and upsert it.
    Use this when you already know which runs to backfill (e.g. run_ids read
    from ai_langsmith_traces).
    """
    run_ids = [str(r) for r in run_ids if r]
    if not run_ids:
        return {"runs": 0, "feedback_fetched": 0, "rows_written": 0}

    client = client or Client()
    exclude = _excluded_keys()

    rows = []
    fetched = 0
    # list_feedback accepts a list of run_ids; chunk to keep the query bounded.
    for chunk in _chunked(run_ids, 100):
        for fb in client.list_feedback(run_ids=chunk):
            fetched += 1
            if getattr(fb, "key", None) in exclude:
                continue
            rows.append(_feedback_to_row(fb, project=project))

    written = save_eval_feedback_to_db(rows)
    return {"runs": len(run_ids), "feedback_fetched": fetched, "rows_written": written}


def ingest_eval_feedback(
    project=None,
    hours_back=None,
    since=None,
    until=None,
    is_root=True,
    client=None,
):
    """
    Batch entrypoint (schedule this — e.g. cron / your job runner).

    Pulls runs in [since, until) for `project` from LangSmith, collects their
    run_ids, fetches evaluator feedback for those runs, and upserts each eval
    under its own name into ai_langsmith_eval_feedback (main db).

    Args:
        project:    LangSmith project name. Defaults to LANGSMITH_PROJECT /
                    LANGCHAIN_PROJECT env var.
        hours_back: Convenience window — look back this many hours from now.
                    Ignored if `since` is given.
        since/until: Explicit UTC datetimes. `until` defaults to now.
        is_root:    Only consider root runs (one per conversation turn). The
                    evaluator feedback in the LangSmith UI is attached to these.
    """
    project = project or os.getenv("LANGSMITH_PROJECT") or os.getenv("LANGCHAIN_PROJECT")
    if not project:
        raise ValueError("No project given and LANGSMITH_PROJECT / LANGCHAIN_PROJECT not set.")

    until = until or datetime.now(timezone.utc)
    if since is None:
        hours_back = hours_back if hours_back is not None else int(
            os.getenv("EVAL_FEEDBACK_HOURS_BACK", "24")
        )
        since = until - timedelta(hours=hours_back)

    client = client or Client()

    run_ids = []
    for run in client.list_runs(
        project_name=project,
        start_time=since,
        end_time=until,
        is_root=is_root,
    ):
        rid = getattr(run, "id", None)
        if rid:
            run_ids.append(str(rid))

    logger.info(
        f"[EVAL_FEEDBACK] project={project} window={since.isoformat()}..{until.isoformat()} "
        f"runs={len(run_ids)}"
    )
    summary = ingest_eval_feedback_for_runs(run_ids, project=project, client=client)
    summary["project"] = project
    summary["since"] = since.isoformat()
    summary["until"] = until.isoformat()
    return summary
