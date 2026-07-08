-- =============================================================================
-- ai_langsmith_eval_feedback
-- =============================================================================
-- TARGET: MAIN DB  (NOT the comms DB where ai_langsmith_traces lives).
--
-- This is a REFERENCE schema. The tech team owns the actual migration and
-- should translate this into their migration tooling. Column types and
-- conventions follow ai_langsmith_traces so the two tables JOIN cleanly.
--
-- Purpose:
--   Store one row per (run_id, eval_name) evaluator feedback score coming out
--   of LangSmith (e.g. sales_ai_answer_relevance, sales_ai_hallucination,
--   sales_ai_intent, sales_ai_knowledge_retention, sales_ai_tool_selection,
--   sales_ai_trajectory_accuracy). Each eval is stored under its own name in
--   the eval_name column, so adding a new evaluator needs NO schema change.
--
-- Idempotency:
--   feedback_id is the LangSmith feedback UUID and is UNIQUE. Re-running the
--   ingest job never creates duplicates (ON CONFLICT (feedback_id) DO UPDATE).
--
-- Correlate with trace data (which lives in comms DB):
--   ai_langsmith_eval_feedback.run_id  ==  ai_langsmith_traces.run_id
--   These are in different databases, so join in application code, not SQL.
-- =============================================================================

CREATE TABLE IF NOT EXISTS ai_langsmith_eval_feedback (
    id                   BIGSERIAL     PRIMARY KEY,

    -- LangSmith feedback UUID. Idempotency key for upserts.
    feedback_id          UUID          NOT NULL UNIQUE,

    -- Join keys back to ai_langsmith_traces (comms DB).
    run_id               UUID          NOT NULL,
    trace_id             UUID,

    -- The evaluator name / feedback key, e.g. "sales_ai_hallucination".
    -- This is how "each eval is stored under its specific name".
    eval_name            TEXT          NOT NULL,

    -- Numeric score (e.g. 0.00 / 1.00). NULL for categorical-only evals.
    score                DOUBLE PRECISION,

    -- Categorical / string value (e.g. intent = "SMALL_TALK"). NULL if numeric-only.
    value                TEXT,

    -- Evaluator reasoning / comment (the "Reasoning" text in the LangSmith UI).
    comment              TEXT,

    -- LangSmith project the run belongs to (e.g. "sales-ai-staging").
    project              TEXT,

    -- Evaluator source label (e.g. "Sales AI - Trajectory Accuracy").
    source               TEXT,

    -- When LangSmith created the feedback record.
    feedback_created_at  TIMESTAMPTZ,

    -- When we wrote this row locally.
    created_at           TIMESTAMPTZ   NOT NULL DEFAULT now(),
    updated_at           TIMESTAMPTZ   NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_eval_feedback_run_id
    ON ai_langsmith_eval_feedback (run_id);

CREATE INDEX IF NOT EXISTS idx_eval_feedback_eval_name
    ON ai_langsmith_eval_feedback (eval_name);

CREATE INDEX IF NOT EXISTS idx_eval_feedback_created_at
    ON ai_langsmith_eval_feedback (feedback_created_at);

-- Fast lookup / natural upsert target if you ever prefer (run_id, eval_name)
-- semantics over feedback_id. Left as a non-unique index because a single run
-- can receive the same eval more than once over time (re-runs); feedback_id
-- remains the true uniqueness guarantee.
CREATE INDEX IF NOT EXISTS idx_eval_feedback_run_eval
    ON ai_langsmith_eval_feedback (run_id, eval_name);
