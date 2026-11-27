"""
Split the full text of a Swiss Federal Supreme Court decision into its parts:

    rubrum       head: court, docket, date, panel, parties, subject, lower court
    sachverhalt  facts            (de "Sachverhalt:", fr "Faits :", it "Fatti:")
    erwaegungen  reasoning        (de "Erwägungen:", fr "Considérant en droit :", it "Diritto:")
    dispositiv   operative part   (de "Demnach erkennt ...:", fr "Par ces motifs ...", it "Per questi motivi ...")
                 incl. closing (place, date, signatures)

plus the single numbered considerations (1, 1.1, 2.3.1 ...) and dispositiv orders.

Plain rules, no AI. The original full_text is always stored unchanged, so a parsing
mistake never loses data and parsing can simply be re-run later with better rules.

Section texts are lightly cleaned: OpenCaseLaw's full text contains line breaks
inside sentences where the original had links to statutes ("nach\nArt. 308 ZGB\n.").
Paragraphs (blank lines) are kept; single line breaks inside a paragraph are joined.
"""

import re

MAX_HEADER_LEN = 80  # section headers are short lines

SACHVERHALT_RE = re.compile(r"^(Sachverhalt|Tatbestand|Faits|Fatti|Fatto)\s*:?\s*$", re.I)
ERWAEGUNGEN_RE = re.compile(
    r"^("
    r"Erwägungen?|Aus den Erwägungen|(?:.*\s)?in Erwägung(?:,\s*dass)?"   # de ("zieht in Erwägung:")
    r"|Considérant en droit|Considérants?|Extrait des considérants"       # fr
    r"|Diritto|Considerando(?: in diritto)?|Considerandi|Dai considerandi"  # it
    r")\s*[:,]?\s*$",
    re.I,
)
DISPOSITIV_RE = re.compile(
    r"^(Demnach\b.*\b(erkennt|verfügt|beschliesst|wird erkannt)\b.*"
    r"|Par ces motifs\b.*"
    r"|Per questi motivi\b.*"
    # short orders without "Demnach", e.g. "verfügt die Präsidentin:", "la Présidente ordonne :"
    r"|(?:.*\s)?(erkennt|verfügt|beschliesst|prononce|ordonne|décide|pronuncia|decreta|ordina)\b[^.]*:)\s*$",
    re.I,
)
CLOSING_RE = re.compile(r"^(Lausanne|Luzern|Lucerne|Losanna|Lucerna)\b")

NUM_LINE_RE = re.compile(r"^(\d{1,2}(?:\.\d{1,2}){0,5})\.?$")             # "3.1." alone on a line
NUM_INLINE_RE = re.compile(r"^(\d{1,2}(?:\.\d{1,2}){0,5})\.\s+(\S.*)$")   # "3.1. Text ..."


def clean(text: str) -> str:
    """Join line breaks inside paragraphs and tidy the spacing they leave behind."""
    paragraphs = []
    for p in re.split(r"\n\s*\n", text.strip()):
        p = re.sub(r"(['’])[ \t]*\n\s*", r"\1", p)  # "l'\nart. 238" -> "l'art. 238"
        p = re.sub(r"\s*\n\s*", " ", p)
        p = re.sub(r"\(\s+", "(", p)
        p = re.sub(r"\s+([.,;)\]])", r"\1", p)
        p = re.sub(r"[ \t]{2,}", " ", p).strip()
        if p:
            paragraphs.append(p)
    return "\n\n".join(paragraphs)


def _find(lines, regex, start=0, last=False):
    hits = [
        i for i in range(start, len(lines))
        if len(lines[i].strip()) <= MAX_HEADER_LEN and regex.match(lines[i].strip())
    ]
    if not hits:
        return None
    return hits[-1] if last else hits[0]


def _is_next(prev: tuple | None, cand: tuple, lenient: bool) -> bool:
    """Is `cand` a plausible next consideration number after `prev`?

    Strict (normal BGer judgments): start at 1; then a first child (2 -> 2.1) or the next
    number on the same or a higher level (2.1 -> 2.2, 2.1 -> 3). This rejects numbered
    lists quoted inside the reasoning (e.g. a party's requests "1. ... 2. ...").
    Lenient (BGE excerpts print only some considerations): any start, gaps allowed.
    """
    if prev is None:
        return lenient or cand == (1,)
    if len(cand) == len(prev) + 1 and cand[:-1] == prev:  # first child: 2 -> 2.1
        return lenient or cand[-1] == 1
    for level in range(len(prev), 0, -1):
        prefix, number = prev[: level - 1], prev[level - 1]
        if len(cand) == level and cand[:-1] == prefix:
            return cand[-1] > number if lenient else cand[-1] == number + 1
    return False


def split_considerations(lines: list[str], lenient: bool = False) -> list[dict]:
    items, current, prev = [], None, None
    for line in lines:
        s = line.strip()
        m = NUM_LINE_RE.match(s) or NUM_INLINE_RE.match(s)
        if m:
            cand = tuple(int(x) for x in m.group(1).split("."))
            if _is_next(prev, cand, lenient):
                current = {"num": cand, "lines": [m.group(2)] if m.lastindex == 2 else []}
                items.append(current)
                prev = cand
                continue
        if current is not None:
            current["lines"].append(line)
    return [
        {
            "position": pos,
            "e_number": ".".join(map(str, it["num"])),
            "parent_e_number": ".".join(map(str, it["num"][:-1])) or None,
            "depth": len(it["num"]),
            "text": clean("\n".join(it["lines"])),
        }
        for pos, it in enumerate(items, 1)
    ]


def split_orders(lines: list[str]) -> list[str]:
    """Numbered orders of the dispositiv (1., 2., 3. ...) up to the closing line."""
    orders, current, expected = [], None, 1
    for line in lines:
        s = line.strip()
        if CLOSING_RE.match(s):
            break
        m = NUM_LINE_RE.match(s) or NUM_INLINE_RE.match(s)
        if m and m.group(1) == str(expected):
            current = [m.group(2)] if m.lastindex == 2 else []
            orders.append(current)
            expected += 1
            continue
        if current is not None:
            current.append(line)
    return [clean("\n".join(o)) for o in orders]


def parse_decision(full_text: str, lenient: bool = False) -> dict:
    """Return rubrum, sachverhalt, erwaegungen, dispositiv, dispositiv_orders, considerations.
    Parts that are not found are None (or empty lists)."""
    result = {
        "rubrum": None, "sachverhalt": None, "erwaegungen": None, "dispositiv": None,
        "dispositiv_orders": [], "considerations": [],
    }
    if not full_text:
        return result
    lines = full_text.replace("\r\n", "\n").split("\n")

    i_sv = _find(lines, SACHVERHALT_RE)
    i_erw = _find(lines, ERWAEGUNGEN_RE, start=(i_sv + 1) if i_sv is not None else 0)
    i_disp = _find(lines, DISPOSITIV_RE, start=(i_erw + 1) if i_erw is not None else 0, last=True)

    starts = [i for i in (i_sv, i_erw, i_disp) if i is not None]
    end_rubrum = starts[0] if starts else len(lines)
    result["rubrum"] = clean("\n".join(lines[:end_rubrum])) or None

    def section(start, *later):
        if start is None:
            return None
        stops = [x for x in later if x is not None]
        return lines[start + 1 : stops[0] if stops else len(lines)]

    sv = section(i_sv, i_erw, i_disp)
    erw = section(i_erw, i_disp)
    disp = section(i_disp)

    if sv is not None:
        result["sachverhalt"] = clean("\n".join(sv)) or None
    if erw is not None:
        result["erwaegungen"] = clean("\n".join(erw)) or None
        result["considerations"] = split_considerations(erw, lenient=lenient)
    if disp is not None:
        result["dispositiv"] = clean("\n".join(disp)) or None
        result["dispositiv_orders"] = split_orders(disp)
    return result
