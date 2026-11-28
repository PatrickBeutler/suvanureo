"""
Relevance analysis - INTEGRATION POINT for the colleagues' triage function.

The web app contains no relevance logic of its own. Connect the function later by setting
in .env:

    TRIAGE_ENGINE=package.module:function

Contract of that function:

    function(decision: dict, config: dict) -> dict | None

`decision`: decision_id, docket_number, decision_date, court, chamber, language, title,
legal_area, regeste, sachverhalt, erwaegungen, dispositiv, full_text, outcome.
`config`: content of config/triage_config.json.

Return None if the decision cannot be analysed (it stays "not analysed"), otherwise a dict with
    relevance_decision  'relevant' | 'not_relevant' | 'review'      (required)
and optionally any of the existing triage columns:
    relevance_score (0..100), rules_version, rule_score, selected, band, reason, hits,
    explanation, explanation_prompt, char_count, judge_count, subject

triage_service.py stores the result with decision_block = false and never overwrites
manual or reference decisions (decision_block = true).
"""

from bger.llm import loader

ENV = "TRIAGE_ENGINE"


def connected() -> bool:
    return bool(loader.spec(ENV))


def engine_name() -> str | None:
    return loader.spec(ENV) or None


def analyse(decision: dict, config: dict) -> dict | None:
    fn = loader.load(ENV)
    return fn(decision, config) if fn else None
