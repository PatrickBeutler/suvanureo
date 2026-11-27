-- =====================================================================
-- Swiss Federal Supreme Court decisions (BGer + BGE) from OpenCaseLaw
-- Full schema for a NEW / self-hosted database (docker compose --profile local-db).
-- Do NOT run this on the existing Supabase project: there the tables already exist
-- and triage / summaries are maintained by the colleagues.
-- =====================================================================

-- 1) One row per decision: raw data + searchable fields + structure
CREATE TABLE IF NOT EXISTS decisions (
    id                     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,

    -- Identification
    decision_id            text NOT NULL UNIQUE,   -- OpenCaseLaw ID, e.g. bger_5A_759_2026
    docket_number          text NOT NULL,          -- 5A_759/2026  or  140 III 86 (BGE)
    docket_number_2        text,                   -- BGE: underlying BGer docket (5A_420/2013)
    court                  text NOT NULL,          -- bger | bge
    court_name             text,
    canton                 text,
    cli_ch                 text,                   -- cli:ch:bger:5A_759/2026

    -- Dates and language
    decision_date          date,
    publication_date       date,
    date_is_estimated      boolean,
    language               text,                   -- de | fr | it

    -- Court and procedure
    chamber                text,                   -- II. zivilrechtliche Abteilung
    branch                 text,                   -- zivil | straf | oeffentlich ...
    legal_area             text,
    proceeding_type        text,
    procedural_code        text,
    decision_type          text,
    outcome                text,                   -- dismissed | approved | ...
    title                  text,                   -- Gegenstand

    -- Lower court (Vorinstanz)
    appealed_court_raw     text,
    appealed_date          date,
    appealed_docket        text,

    -- Leading cases
    marked_for_publication boolean,
    is_leading_case        boolean,
    regeste                text,
    abstract_de            text,
    abstract_fr            text,
    abstract_it            text,

    -- Structure of the decision (parsed from full_text)
    rubrum                 text,                   -- head: panel, parties, subject, lower court
    sachverhalt            text,                   -- facts
    erwaegungen            text,                   -- reasoning (all, as one text)
    dispositiv             text,                   -- operative part incl. closing
    dispositiv_orders      text[],                 -- single numbered orders

    -- Full text, citations, links
    full_text              text,
    citation_string_de     text,                   -- BGer 5A_759/2026 vom 17. November 2026
    citation_string_fr     text,
    citation_string_it     text,
    canonical_url          text,
    source_url             text,
    pdf_url                text,

    -- Raw data and change tracking
    raw                    jsonb NOT NULL,         -- complete API response, nothing is lost
    content_hash           text,                   -- changes when OpenCaseLaw corrects a text
    scraped_at             timestamptz,            -- when OpenCaseLaw scraped it
    creation_date          timestamptz NOT NULL DEFAULT now(),  -- first imported by us
    updated_at             timestamptz NOT NULL DEFAULT now()   -- last updated by us
);

CREATE INDEX IF NOT EXISTS decisions_docket_idx      ON decisions (docket_number);
CREATE INDEX IF NOT EXISTS decisions_date_idx        ON decisions (decision_date);
CREATE INDEX IF NOT EXISTS decisions_published_idx   ON decisions (publication_date);
CREATE INDEX IF NOT EXISTS decisions_court_idx       ON decisions (court);


-- 2) One row per consideration (Erwaegung), e.g. "2.3" - ideal unit for RAG
CREATE TABLE IF NOT EXISTS considerations (
    id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    decision_id      text NOT NULL REFERENCES decisions (decision_id) ON DELETE CASCADE,
    position         integer NOT NULL,   -- order within the decision (1, 2, 3 ...)
    e_number         text NOT NULL,      -- "1", "2.3", "4.1.2"
    parent_e_number  text,               -- "2" for "2.3"
    depth            smallint,           -- 1 for "2", 2 for "2.3"
    text             text NOT NULL,
    UNIQUE (decision_id, position)
);

CREATE INDEX IF NOT EXISTS considerations_decision_idx ON considerations (decision_id);


-- 3) Citations between decisions (citation graph)
CREATE TABLE IF NOT EXISTS citations (
    id                 bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    decision_id        text NOT NULL REFERENCES decisions (decision_id) ON DELETE CASCADE,
    cited_ref          text NOT NULL,    -- "BGE 142 III 364" or "5A_420/2013"
    cited_decision_id  text,             -- filled if the cited decision is in our table
    UNIQUE (decision_id, cited_ref)
);

CREATE INDEX IF NOT EXISTS citations_cited_idx ON citations (cited_ref);


-- 4) Log of the daily sync runs
CREATE TABLE IF NOT EXISTS sync_runs (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    started_at   timestamptz NOT NULL DEFAULT now(),
    finished_at  timestamptz,
    since        date,
    found        integer,
    imported     integer,
    updated      integer,
    skipped      integer,
    failed       integer,
    error        text
);


-- Lock all tables against Supabase's public REST API (the Python app connects
-- directly as the database owner and is not affected).
ALTER TABLE decisions      ENABLE ROW LEVEL SECURITY;
ALTER TABLE considerations ENABLE ROW LEVEL SECURITY;
ALTER TABLE citations      ENABLE ROW LEVEL SECURITY;
ALTER TABLE sync_runs      ENABLE ROW LEVEL SECURITY;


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


-- Columns of the triage engine (colleagues), as in the Supabase project
ALTER TABLE triage ADD COLUMN IF NOT EXISTS decision_date       date;
ALTER TABLE triage ADD COLUMN IF NOT EXISTS rules_version       text;
ALTER TABLE triage ADD COLUMN IF NOT EXISTS rule_score          numeric;
ALTER TABLE triage ADD COLUMN IF NOT EXISTS selected            boolean;
ALTER TABLE triage ADD COLUMN IF NOT EXISTS band                text;
ALTER TABLE triage ADD COLUMN IF NOT EXISTS reason              text;
ALTER TABLE triage ADD COLUMN IF NOT EXISTS hits                jsonb;
ALTER TABLE triage ADD COLUMN IF NOT EXISTS explanation         text;
ALTER TABLE triage ADD COLUMN IF NOT EXISTS explanation_prompt  text;
ALTER TABLE triage ADD COLUMN IF NOT EXISTS char_count          integer;
ALTER TABLE triage ADD COLUMN IF NOT EXISTS judge_count         integer;
ALTER TABLE triage ADD COLUMN IF NOT EXISTS subject             text;
ALTER TABLE triage ADD COLUMN IF NOT EXISTS court               text;

CREATE TABLE IF NOT EXISTS rulesets (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name        text NOT NULL,
    version     text NOT NULL,
    body        jsonb NOT NULL,
    active      boolean NOT NULL DEFAULT false,
    created_at  timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE rulesets ENABLE ROW LEVEL SECURITY;

-- Web app: who changed the relevance manually (same as migrations/004_triage_manual.sql)
CREATE TABLE IF NOT EXISTS triage_manual (
    decision_id  text PRIMARY KEY REFERENCES decisions (decision_id) ON DELETE CASCADE,
    decided_by   text NOT NULL,
    comment      text,
    changed_at   timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE triage_manual ENABLE ROW LEVEL SECURITY;
