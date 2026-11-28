-- =====================================================================
-- Delete decisions decided outside 2025-08-01 .. 2026-06-30.
-- Run in Supabase SQL Editor in TWO steps.
-- Deleting is permanent (Supabase Free has no backups); the data can be
-- re-imported from OpenCaseLaw at any time if the range changes again.
-- =====================================================================


-- STEP 1 - preview: run this first and check the numbers.
SELECT
    count(*) FILTER (WHERE decision_date <  DATE '2025-08-01') AS before_range,
    count(*) FILTER (WHERE decision_date >  DATE '2026-06-30') AS after_range,
    count(*) FILTER (WHERE decision_date BETWEEN DATE '2025-08-01' AND DATE '2026-06-30') AS kept,
    count(*) FILTER (WHERE decision_date IS NULL)              AS no_date_kept
FROM decisions;


-- STEP 2 - delete: select ONLY the lines below (from BEGIN to COMMIT) and click Run.
-- Also deletes the decisions' considerations, citations, triage and summaries
-- (ON DELETE CASCADE), and clears links in citations that pointed to them.
BEGIN;

UPDATE citations SET cited_decision_id = NULL
WHERE cited_decision_id IN (
    SELECT decision_id FROM decisions
    WHERE decision_date < DATE '2025-08-01' OR decision_date > DATE '2026-06-30'
);

DELETE FROM decisions
WHERE decision_date < DATE '2025-08-01' OR decision_date > DATE '2026-06-30';

COMMIT;
