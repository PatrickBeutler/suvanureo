"""
Chat assistant on Apertus with tool calling.

The model can read the database (overview, search, decision details, single considerations)
and start the backlog functions (sync, triage, summaries) - the same actions as the buttons.
Manual relevance changes and summary edits stay with the lawyer in the UI.
"""

import json
import logging
from datetime import date

from bger import jobs
from bger.llm import apertus
from bger.web import queries, workflows

log = logging.getLogger("chat")
MAX_ROUNDS = 6
MAX_TOOL_CHARS = 9000

TOOLS = [
    {"type": "function", "function": {
        "name": "get_overview",
        "description": "Counts of decisions by relevance status (relevant, not_relevant, review, pending = not analysed) "
                       "for a decision-date range, plus relevant decisions per chamber.",
        "parameters": {"type": "object", "properties": {
            "date_from": {"type": "string", "description": "YYYY-MM-DD"},
            "date_to": {"type": "string", "description": "YYYY-MM-DD"}}}}},
    {"type": "function", "function": {
        "name": "search_decisions",
        "description": "Search decisions by keyword (docket, title, summaries; optionally full text), status and date range.",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string"},
            "status": {"type": "string", "enum": ["relevant", "not_relevant", "review", "pending", "open"]},
            "date_from": {"type": "string"}, "date_to": {"type": "string"},
            "fulltext": {"type": "boolean", "description": "also search the full text (slower)"},
            "limit": {"type": "integer", "description": "max 20"}}}}},
    {"type": "function", "function": {
        "name": "get_decision",
        "description": "Details of one decision: metadata, relevance assessment, summaries, facts and the list of considerations.",
        "parameters": {"type": "object", "properties": {
            "ref": {"type": "string", "description": "docket number like 5A_759/2026 or decision_id"}},
            "required": ["ref"]}}},
    {"type": "function", "function": {
        "name": "get_consideration",
        "description": "Full text of one consideration (Erwägung) of a decision, e.g. e_number '3.2'.",
        "parameters": {"type": "object", "properties": {
            "ref": {"type": "string"}, "e_number": {"type": "string"}}, "required": ["ref", "e_number"]}}},
    {"type": "function", "function": {
        "name": "start_sync",
        "description": "Import the next N new decisions from OpenCaseLaw (default 5), then run the relevance analysis "
                       "for all decisions not analysed yet and the summaries for relevant ones.",
        "parameters": {"type": "object", "properties": {"count": {"type": "integer"}}}}},
    {"type": "function", "function": {
        "name": "start_triage_backlog",
        "description": "Run the relevance analysis for all decisions that have not been analysed yet (then summaries).",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "start_summary_backlog",
        "description": "Create summaries for all relevant decisions that have none yet.",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "get_job_status",
        "description": "Status of the running or last background job and the size of the backlogs.",
        "parameters": {"type": "object", "properties": {}}}},
]
WRITE_TOOLS = {"start_sync", "start_triage_backlog", "start_summary_backlog"}


def _cut(text, n):
    return text if not text or len(text) <= n else text[:n] + " […]"


def run_tool(name: str, args: dict) -> dict:
    if name == "get_overview":
        s = queries.stats({"from": args.get("date_from"), "to": args.get("date_to")})
        return {k: s[k] for k in ("total", "relevant", "not_relevant", "review", "pending", "manual")} | {
            "relevant_by_chamber": s["by_chamber"]}
    if name == "search_decisions":
        res = queries.list_decisions({
            "q": args.get("query"), "status": args.get("status"), "from": args.get("date_from"),
            "to": args.get("date_to"), "fulltext": args.get("fulltext"),
            "limit": min(int(args.get("limit") or 10), 20), "sort": "date"})
        return {"total": res["total"], "decisions": [
            {"docket": r["docket_number"], "date": r["decision_date"], "chamber": r["chamber"],
             "title": r["title"], "status": r["status"], "score": r["relevance_score"]} for r in res["rows"]]}
    if name in ("get_decision", "get_consideration"):
        decision_id = queries.resolve(args.get("ref", ""))
        if not decision_id:
            return {"error": f"Decision {args.get('ref')} not found in the database."}
        d = queries.decision_detail(decision_id)
        if name == "get_consideration":
            c = next((c for c in d["considerations"] if c["e_number"] == str(args.get("e_number"))), None)
            return {"docket": d["docket_number"], "e_number": args.get("e_number"),
                    "text": c["text"] if c else None, "found": bool(c)}
        t, s = d["triage"] or {}, (d["summaries"] or [{}])[0]
        return {
            "docket": d["docket_number"], "decision_date": d["decision_date"], "chamber": d["chamber"],
            "language": d["language"], "title": d["title"], "outcome": d["outcome"],
            "lower_court": d["appealed_court_raw"], "regeste": _cut(d["regeste"], 1500),
            "relevance": {"decision": t.get("relevance_decision"), "score": t.get("relevance_score"),
                          "decided_by": t.get("decided_by"), "locked": t.get("decision_block"),
                          "explanation": _cut(t.get("explanation") or t.get("reason"), 800),
                          "manual_comment": t.get("manual_comment")},
            "summary_de": s.get("short_description_de"), "summary_fr": s.get("short_description_fr"),
            "summary_author": s.get("author"),
            "facts": _cut(d["sachverhalt"], 2500),
            "considerations": [{"e": c["e_number"], "start": _cut(c["text"], 220)} for c in d["considerations"]],
            "dispositiv": _cut(d["dispositiv"], 1200), "link": d["canonical_url"],
        }
    if name == "start_sync":
        return {"started": workflows.start_sync(int(args.get("count") or 5))}
    if name == "start_triage_backlog":
        return {"started": workflows.start_triage()}
    if name == "start_summary_backlog":
        return {"started": workflows.start_summaries()}
    if name == "get_job_status":
        return {"job": jobs.current(), **workflows.backlog()}
    return {"error": f"Unknown tool {name}"}


def _system_prompt(lang: str, user: str, decision_id: str | None) -> str:
    language = "Deutsch" if lang == "de" else "français"
    ctx = ""
    if decision_id:
        d = queries.decision_detail(decision_id)
        if d:
            ctx = (f"\nDer Benutzer hat gerade das Urteil {d['docket_number']} vom {d['decision_date']} "
                   f"({d['chamber']}) geöffnet: «{d['title']}». Beziehe Fragen ohne andere Angabe darauf "
                   f"und lade Details mit get_decision / get_consideration.")
    return (
        "Du bist der juristische Recherche-Assistent der Rechtsabteilung der Suva (Schweizerische "
        "Unfallversicherungsanstalt). Du hilfst Anwältinnen und Anwälten, relevante Urteile des "
        "Schweizerischen Bundesgerichts zu finden, zu verstehen und zu bearbeiten.\n"
        f"Heute ist {date.today().isoformat()}. Benutzer: {user}. Antworte auf {language}, knapp und präzise.\n"
        "Nutze die Tools, um Daten aus der Datenbank zu lesen oder Hintergrundfunktionen zu starten. "
        "Erfinde keine Urteile, Daten oder Zitate; nenne Aktenzeichen und Erwägungen (E.) als Quelle. "
        "Relevanz manuell ändern und Zusammenfassungen bearbeiten macht der Benutzer selbst über die "
        "Buttons; weise bei Bedarf darauf hin. Meldet ein Tool 'not_connected', ist die entsprechende "
        "Funktion (Relevanzanalyse oder Zusammenfassung) noch nicht angebunden – sage das klar." + ctx
    )


def reply(messages: list[dict], lang: str = "de", user: str = "User", decision_id: str | None = None) -> dict:
    """messages: [{'role': 'user'|'assistant', 'content': str}, ...]; returns {'reply', 'actions'}."""
    if not apertus.configured():
        return {"reply": None, "error": "not_configured", "actions": []}
    convo = [{"role": "system", "content": _system_prompt(lang, user, decision_id)}]
    convo += [{"role": m["role"], "content": str(m.get("content") or "")}
              for m in messages[-20:] if m.get("role") in ("user", "assistant")]
    used, tools = [], TOOLS
    for _ in range(MAX_ROUNDS):
        try:
            msg = apertus.chat(convo, tools=tools)
        except apertus.ApertusError as e:
            if tools and ("tool" in str(e).lower() or " 400" in str(e)):
                log.warning("Tool calling rejected, retrying without tools: %s", e)
                tools = None
                continue
            return {"reply": None, "error": str(e), "actions": used}
        calls = msg.get("tool_calls") or []
        if not calls:
            return {"reply": (msg.get("content") or "").strip(), "actions": used}
        convo.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls})
        for call in calls:
            fn = call.get("function", {})
            name = fn.get("name", "")
            try:
                args = json.loads(fn.get("arguments") or "{}")
                result = run_tool(name, args)
            except jobs.JobBusy as e:
                result = {"error": str(e)}
            except Exception as e:
                log.exception("Tool %s failed", name)
                result = {"error": f"{type(e).__name__}: {e}"}
            used.append({"tool": name, "write": name in WRITE_TOOLS, "ok": "error" not in result})
            convo.append({"role": "tool", "tool_call_id": call.get("id", name), "name": name,
                          "content": _cut(json.dumps(result, ensure_ascii=False, default=str), MAX_TOOL_CHARS)})
    return {"reply": "…", "error": "too_many_steps", "actions": used}
