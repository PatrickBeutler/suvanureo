-- =====================================================================
-- Web app: who changed the relevance manually, and their comment.
-- Creates ONE NEW table owned by the web app. The tables triage and
-- summaries (maintained by the colleagues) are NOT changed.
-- Optional: without this table the app still runs, but shows manual
-- changes without the lawyer's name.
-- Run once in Supabase: SQL Editor -> New query -> paste -> Run.
-- =====================================================================

CREATE TABLE IF NOT EXISTS triage_manual (
    decision_id  text PRIMARY KEY REFERENCES decisions (decision_id) ON DELETE CASCADE,
    decided_by   text NOT NULL,         -- user name from the web app
    comment      text,                  -- optional reason entered in "Change relevance"
    changed_at   timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE triage_manual ENABLE ROW LEVEL SECURITY;
