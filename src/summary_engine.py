"""
Summaries - INTEGRATION POINT for the colleagues' summary function.

The web app contains no summary logic of its own. The connected function is
summary_v9.summarise (V9 pipeline in translate/). Set in .env:

    SUMMARY_ENGINE=summary_v9:summarise

Contract of that function:

    function(decision: dict, config: dict, examples: list[dict]) -> dict | None

`decision`: decision_id, docket_number, decision_date, chamber, language, title, regeste,
sachverhalt, erwaegungen, dispositiv, full_text.
`config`: content of config/summary_config.json.
`examples`: locked human summaries ({'de', 'fr', 'docket_number'}) for few-shot style.

Return None if no summary can be produced, otherwise
    {"de": "...", "fr": "...", "author": "<engine / model name>"}

summary_service.py stores it with summary_block = false and never overwrites manual summaries.
"""

import plugins

ENV = "SUMMARY_ENGINE"


def connected() -> bool:
    return bool(plugins.spec(ENV))


def engine_name() -> str | None:
    return plugins.spec(ENV) or None


def summarise(decision: dict, config: dict, examples: list[dict]) -> dict | None:
    fn = plugins.load(ENV)
    return fn(decision, config, examples) if fn else None
