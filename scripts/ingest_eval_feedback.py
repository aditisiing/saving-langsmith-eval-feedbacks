#!/usr/bin/env python3
"""
Batch runner for LangSmith evaluator-feedback ingestion.

Run on a schedule (cron / your job runner). Overlapping windows are safe because
upserts are idempotent on the LangSmith feedback UUID.

Examples:
    # Last 24h (default) for the project in LANGSMITH_PROJECT / LANGCHAIN_PROJECT
    python -m scripts.ingest_eval_feedback

    # Explicit project + wider look-back
    python -m scripts.ingest_eval_feedback --project sales-ai-staging --hours-back 72

Suggested cron (every 15 min, 6h look-back to catch late evaluator feedback):
    */15 * * * *  cd /path/to/app && python -m scripts.ingest_eval_feedback --hours-back 6 >> /var/log/eval_feedback.log 2>&1
"""
import argparse
import logging
import sys

from app.agent_fleet.utils.langsmith_eval_feedback import ingest_eval_feedback


def main():
    parser = argparse.ArgumentParser(description="Ingest LangSmith evaluator feedback into the main DB.")
    parser.add_argument("--project", default=None, help="LangSmith project name (defaults to env).")
    parser.add_argument("--hours-back", type=int, default=None, help="Look-back window in hours (default 24 / EVAL_FEEDBACK_HOURS_BACK).")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    try:
        summary = ingest_eval_feedback(project=args.project, hours_back=args.hours_back)
    except Exception as e:
        logging.error(f"Eval feedback ingest failed: {e}")
        return 1

    logging.info(
        "Done: project=%s runs=%s feedback_fetched=%s rows_written=%s window=%s..%s",
        summary.get("project"), summary.get("runs"), summary.get("feedback_fetched"),
        summary.get("rows_written"), summary.get("since"), summary.get("until"),
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
