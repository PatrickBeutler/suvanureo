"""
Summaries - INTEGRATION POINT for the colleagues' summary function.

The connected function is the form A/B/C writer. Set in .env:

    SUMMARY_ENGINE=bger.summary.form:summarise

Contract of that function:

    function(decision: dict, config: dict, examples: list[dict]) -> dict | None

`decision`: decision_id, docket_number, decision_date, chamber, language, title, regeste,
sachverhalt, erwaegungen, dispositiv, full_text.
`config`: content of config/summary_config.json.
`examples`: locked human summaries ({'de', 'fr', 'docket_number'}) for few-shot style.

Return None if no summary can be produced, otherwise
    {"de": "...", "fr": "...", "author": "<engine / model name>"}

bger/summary/service.py stores it with summary_block = false and never overwrites manual summaries.
"""

from bger.llm import loader

ENV = "SUMMARY_ENGINE"


def connected() -> bool:
    return bool(loader.spec(ENV))


def engine_name() -> str | None:
    return loader.spec(ENV) or None


def summarise(decision: dict, config: dict, examples: list[dict]) -> dict | None:
    fn = loader.load(ENV)
    return fn(decision, config, examples) if fn else None
