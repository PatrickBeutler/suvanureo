-- =====================================================================
-- Triage and summaries for decisions.
-- Run once in Supabase: SQL Editor -> New query -> paste -> Run.
-- Safe to run twice (IF NOT EXISTS). Changes no existing table.
-- =====================================================================

-- The app reads and writes the existing table triage.
-- triage_testing below is an earlier copy and is not used by the app.
CREATE TABLE IF NOT EXISTS triage_testing (
    id                     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    decision_id            text NOT NULL UNIQUE
                           REFERENCES decisions (decision_id) ON DELETE CASCADE,
    updated_at             timestamptz NOT NULL DEFAULT now(),
    classify_label         text,
    classify_source        text,
    ranking_score          integer,
    classify_issue         text,
    classify_reason        text,
    classify_evidence      jsonb,
    classify_rules         jsonb,
    classify_model         text,
    classify_prompt        text,
    classify_error         text,
    classify_rules_version text,
    ground_truth           text
);


-- 2) Summaries: several per decision possible (different authors or versions)
CREATE TABLE IF NOT EXISTS summaries (
    id                    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    decision_id           text NOT NULL
                          REFERENCES decisions (decision_id) ON DELETE CASCADE,
    short_description_fr  text,
    short_description_de  text,
    author                text,        -- person, or model name e.g. 'Apertus-v1.5-70B'
    summary_block         boolean NOT NULL DEFAULT false,  -- true = locked (ground truth), never overwritten automatically
    created_at            timestamptz NOT NULL DEFAULT now(),
    updated_at            timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS summaries_decision_idx ON summaries (decision_id);


-- Same protection as the other tables
ALTER TABLE triage_testing ENABLE ROW LEVEL SECURITY;
ALTER TABLE summaries ENABLE ROW LEVEL SECURITY;
