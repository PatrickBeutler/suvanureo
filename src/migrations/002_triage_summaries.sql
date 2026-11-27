-- =====================================================================
-- Triage and summaries for decisions.
-- Run once in Supabase: SQL Editor -> New query -> paste -> Run.
-- Safe to run twice (IF NOT EXISTS). Changes no existing table.
-- =====================================================================

-- 1) Triage: one assessment per decision (re-running triage overwrites it)
CREATE TABLE IF NOT EXISTS triage (
    id                  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    decision_id         text NOT NULL UNIQUE
                        REFERENCES decisions (decision_id) ON DELETE CASCADE,
    relevance_score     numeric(5,2) CHECK (relevance_score BETWEEN 0 AND 100),  -- 0 = irrelevant, 100 = highly relevant
    relevance_decision  text,         -- e.g. 'relevant' / 'not_relevant' / 'review'
    decision_block      boolean NOT NULL DEFAULT false,  -- true = locked (ground truth), never overwritten automatically
    created_at          timestamptz NOT NULL DEFAULT now(),
    updated_at          timestamptz NOT NULL DEFAULT now()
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
ALTER TABLE triage    ENABLE ROW LEVEL SECURITY;
ALTER TABLE summaries ENABLE ROW LEVEL SECURITY;
