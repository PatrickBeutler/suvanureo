from __future__ import annotations

import re
from dataclasses import dataclass
from html.parser import HTMLParser


class _TextExtractor(HTMLParser):
    SKIP = {"script", "style", "noscript"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip = 0
        self.parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag.lower() in self.SKIP:
            self._skip += 1
        if tag.lower() == "br" and self._skip == 0:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag.lower() in self.SKIP and self._skip:
            self._skip -= 1
        if tag.lower() in {"p", "div", "h1", "h2", "h3", "li", "tr"} and self._skip == 0:
            self.parts.append("\n")

    def handle_data(self, data):
        if self._skip == 0 and data:
            self.parts.append(data)


@dataclass
class ParsedInput:
    title: str
    case_id: str
    topic: str
    source_text: str
    kind: str  # export_summary | judgment_html | plain


def _case_id_from_text(text: str) -> str:
    m = re.search(r"\b(\d[A-Z]_\d+/\d{4})\b", text)
    return m.group(1) if m else ""


def _topic_from_title(title: str) -> str:
    # "8C_177/2025 · Unfallähnliche Körperschädigung" or BGer title
    if "·" in title:
        return title.split("·", 1)[1].strip()
    m = re.search(r"vom .+?\s*$", title)
    if m:
        return ""
    return title


def parse_html_input(html: str) -> ParsedInput:
    raw = html or ""
    title_m = re.search(r"<title>(.*?)</title>", raw, re.I | re.S)
    title = re.sub(r"\s+", " ", title_m.group(1)).strip() if title_m else ""

    # Suva export HTML: prefer original-like body; if only summaries, use DE+FR as weak source
    if re.search(r"<h2>\s*Text DE\s*</h2>", raw, re.I):
        de = _section_paras(raw, "Text DE")
        fr = _section_paras(raw, "Text FR")
        h1 = re.search(r"<h1>(.*?)</h1>", raw, re.I | re.S)
        if h1:
            title = re.sub(r"<[^>]+>", "", h1.group(1)).strip() or title
        # If user pasted export without original, still allow analyze on DE text
        # but mark kind so UI can warn.
        source = "\n\n".join(de) if de else _strip_all(raw)
        # Prefer pairing with ORIGINAL if filename patterns not available here;
        # frontend may also send original_text separately.
        case_id = _case_id_from_text(title) or _case_id_from_text(source)
        return ParsedInput(
            title=title or case_id or "Urteil",
            case_id=case_id,
            topic=_topic_from_title(title) or (de[0][:80] if de else ""),
            source_text=source.strip(),
            kind="export_summary",
        )

    text = _strip_all(raw).strip()
    case_id = _case_id_from_text(title) or _case_id_from_text(text)
    return ParsedInput(
        title=title or case_id or "Urteil",
        case_id=case_id,
        topic=_topic_from_title(title),
        source_text=text,
        kind="judgment_html" if "<" in raw else "plain",
    )


def _section_paras(html: str, section: str) -> list[str]:
    m = re.search(rf"<h2>\s*{re.escape(section)}\s*</h2>(.*?)(?:<h2>|</body>)", html, re.I | re.S)
    if not m:
        return []
    return [
        re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", p)).strip()
        for p in re.findall(r"<p>(.*?)</p>", m.group(1), re.I | re.S)
        if re.sub(r"<[^>]+>", "", p).strip()
    ]


def _strip_all(html: str) -> str:
    parser = _TextExtractor()
    try:
        parser.feed(html)
    except Exception:
        return re.sub(r"<[^>]+>", " ", html)
    text = "".join(parser.parts)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


# Dense legal / Suva-praxis markers — used to keep the holdings, not only Sachverhalt.
_LEGAL_SCORE = re.compile(
    r"(?i)\b("
    r"schadenminderung|berufswechsel|übergangsfrist|"
    r"zumutbar(?:keit)?|invalidit[aä]t|kausal(?:zusammenhang)?|"
    r"taggeld|rente|rückweis(?:ung|en)|integrit[aä]t|"
    r"arbeit(?:sun)?fähigkeit|erwerbs(un)?fähigkeit|"
    r"art\.\s*\d+|erw\.\s*\d+|consid\.|aart\.|"
    r"bundesgericht|vorinstanz|beschwerde\b"
    r")\b"
)


def _best_middle_window(region: str, size: int) -> str:
    """Pick the contiguous window with the densest legal markers."""
    if len(region) <= size:
        return region
    step = max(250, size // 12)
    best_i, best_score = 0, -1
    for i in range(0, len(region) - size + 1, step):
        chunk = region[i : i + size]
        score = len(_LEGAL_SCORE.findall(chunk))
        # Slight preference for later Erwägungen (holdings often near the end)
        score += i / max(len(region), 1)
        if score > best_score:
            best_score, best_i = score, i
    return region[best_i : best_i + size]


def truncate_source(text: str, max_chars: int = 16000) -> tuple[str, bool]:
    """Keep Sachverhalt + densest Erwägungen + Dispositiv (not only head+tail).

    Naive head/tail truncation drops the middle holdings (e.g. Berufswechsel /
    Übergangsfrist in 4A_106/2025) and the model then invents a fact chronicle.
    """
    if len(text) <= max_chars:
        return text, False

    head_n = int(max_chars * 0.28)
    tail_n = int(max_chars * 0.18)
    mid_n = max_chars - head_n - tail_n

    head = text[:head_n].rstrip()
    tail = text[-tail_n:].lstrip()
    middle_region = text[head_n : len(text) - tail_n]
    middle = _best_middle_window(middle_region, mid_n).strip()

    clipped = f"{head}\n\n[…]\n\n{middle}\n\n[…]\n\n{tail}"
    # Guard against rare overshoot from separators
    if len(clipped) > max_chars + 40:
        clipped = clipped[: max_chars]
    return clipped, True
