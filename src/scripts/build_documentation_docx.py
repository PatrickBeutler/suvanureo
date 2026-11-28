"""Build the six-page English report BGer_Radar_Report.docx."""

from __future__ import annotations

from pathlib import Path

from docx import Document
from PIL import Image
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "BGer_Radar_Report.docx"
SHOTS = Path(__file__).resolve().parent / "shots"

INK = RGBColor(0x1C, 0x1C, 0x1C)
MUTED = RGBColor(0x5E, 0x5A, 0x55)
ORANGE = RGBColor(0xE3, 0x6C, 0x00)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
CODE = RGBColor(0x8A, 0x3E, 0x00)

PAGE_W = 17.4  # A4 with 1.8 cm side margins


def _rfonts(run, name: str) -> None:
    rPr = run._r.get_or_add_rPr()
    rFonts = rPr.find(qn("w:rFonts"))
    if rFonts is None:
        rFonts = OxmlElement("w:rFonts")
        rPr.append(rFonts)
    for attr in ("w:ascii", "w:hAnsi", "w:cs"):
        rFonts.set(qn(attr), name)
    lang = rPr.find(qn("w:lang"))
    if lang is None:
        lang = OxmlElement("w:lang")
        rPr.append(lang)
    lang.set(qn("w:val"), "en-GB")


def shade_cell(cell, fill: str) -> None:
    tcPr = cell._tc.get_or_add_tcPr()
    for old in tcPr.findall(qn("w:shd")):
        tcPr.remove(old)
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    tcPr.append(shd)


def set_cell_margins(cell, dxa: int = 60) -> None:
    tcPr = cell._tc.get_or_add_tcPr()
    tcMar = tcPr.find(qn("w:tcMar"))
    if tcMar is None:
        tcMar = OxmlElement("w:tcMar")
        tcPr.append(tcMar)
    for edge in ("top", "left", "bottom", "right"):
        node = tcMar.find(qn(f"w:{edge}"))
        if node is None:
            node = OxmlElement(f"w:{edge}")
            tcMar.append(node)
        node.set(qn("w:w"), str(dxa))
        node.set(qn("w:type"), "dxa")


def valign(cell, value: str = "center") -> None:
    tcPr = cell._tc.get_or_add_tcPr()
    node = tcPr.find(qn("w:vAlign"))
    if node is None:
        node = OxmlElement("w:vAlign")
        tcPr.append(node)
    node.set(qn("w:val"), value)


def set_table_widths(table, widths: list[float]) -> None:
    table.autofit = False
    table.allow_autofit = False
    tblPr = table._tbl.tblPr
    tblW = tblPr.find(qn("w:tblW"))
    if tblW is None:
        tblW = OxmlElement("w:tblW")
        tblPr.append(tblW)
    tblW.set(qn("w:w"), str(int(sum(widths) * 567)))
    tblW.set(qn("w:type"), "dxa")
    grid = table._tbl.find(qn("w:tblGrid"))
    if grid is not None:
        for child in list(grid):
            grid.remove(child)
    else:
        grid = OxmlElement("w:tblGrid")
        table._tbl.insert(1, grid)
    for width in widths:
        gc = OxmlElement("w:gridCol")
        gc.set(qn("w:w"), str(int(width * 567)))
        grid.append(gc)
    for row in table.rows:
        trPr = row._tr.get_or_add_trPr()
        if trPr.find(qn("w:cantSplit")) is None:
            trPr.append(OxmlElement("w:cantSplit"))
        for idx, cell in enumerate(row.cells):
            cell.width = Cm(widths[idx])
            tcW = cell._tc.get_or_add_tcPr().find(qn("w:tcW"))
            if tcW is None:
                tcW = OxmlElement("w:tcW")
                cell._tc.get_or_add_tcPr().append(tcW)
            tcW.set(qn("w:w"), str(int(widths[idx] * 567)))
            tcW.set(qn("w:type"), "dxa")


def borders(table, color: str = "E6E0D8", sz: str = "4") -> None:
    tblPr = table._tbl.tblPr
    existing = tblPr.find(qn("w:tblBorders"))
    if existing is not None:
        tblPr.remove(existing)
    tblBorders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        el = OxmlElement(f"w:{edge}")
        el.set(qn("w:val"), "single")
        el.set(qn("w:sz"), sz)
        el.set(qn("w:space"), "0")
        el.set(qn("w:color"), color)
        tblBorders.append(el)
    tblPr.append(tblBorders)


def paragraph_border(paragraph, color: str = "FF8200", sz: str = "12") -> None:
    pPr = paragraph._p.get_or_add_pPr()
    pBdr = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), sz)
    bottom.set(qn("w:space"), "1")
    bottom.set(qn("w:color"), color)
    pBdr.append(bottom)
    pPr.append(pBdr)


def keep_next(paragraph) -> None:
    pPr = paragraph._p.get_or_add_pPr()
    if pPr.find(qn("w:keepNext")) is None:
        pPr.append(OxmlElement("w:keepNext"))


def add_runs(paragraph, text: str, size=Pt(10.5), color: RGBColor | None = None, bold: bool = False, italic: bool = False) -> None:
    # `code` and **bold** only. No nested mix required in this report.
    parts = text.split("`")
    for i, part in enumerate(parts):
        if not part:
            continue
        if i % 2 == 1:
            run = paragraph.add_run(part)
            run.bold = bold
            run.italic = italic
            run.font.size = Pt(9)
            run.font.color.rgb = CODE
            _rfonts(run, "Consolas")
            continue
        chunks = part.split("**")
        for j, chunk in enumerate(chunks):
            if not chunk:
                continue
            run = paragraph.add_run(chunk)
            run.bold = bold or (j % 2 == 1)
            run.italic = italic
            run.font.size = size
            run.font.color.rgb = color or INK
            _rfonts(run, "Calibri")


def add_page_field(paragraph) -> None:
    r1 = paragraph.add_run()
    b = OxmlElement("w:fldChar")
    b.set(qn("w:fldCharType"), "begin")
    r1._r.append(b)
    r2 = paragraph.add_run()
    it = OxmlElement("w:instrText")
    it.set(qn("xml:space"), "preserve")
    it.text = " PAGE "
    r2._r.append(it)
    r2.font.size = Pt(8)
    r2.font.color.rgb = MUTED
    _rfonts(r2, "Calibri")
    r3 = paragraph.add_run()
    e = OxmlElement("w:fldChar")
    e.set(qn("w:fldCharType"), "end")
    r3._r.append(e)


def configure(doc: Document) -> None:
    section = doc.sections[0]
    section.page_width = Cm(21.0)
    section.page_height = Cm(29.7)
    section.left_margin = Cm(1.8)
    section.right_margin = Cm(1.8)
    section.top_margin = Cm(1.7)
    section.bottom_margin = Cm(1.55)
    section.header_distance = Cm(0.55)
    section.footer_distance = Cm(0.4)

    normal = doc.styles["Normal"]
    normal.font.name = "Calibri"
    normal.font.size = Pt(10.5)
    normal.font.color.rgb = INK
    normal.paragraph_format.space_after = Pt(4)
    normal.paragraph_format.space_before = Pt(0)
    normal.paragraph_format.line_spacing = 1.05

    for level, size, before, after in ((1, 14, 9, 3), (2, 12, 8, 2), (3, 11, 6, 1)):
        style = doc.styles[f"Heading {level}"]
        style.font.name = "Calibri"
        style.font.size = Pt(size)
        style.font.bold = True
        style.font.italic = False
        style.font.color.rgb = INK
        style.paragraph_format.space_before = Pt(before)
        style.paragraph_format.space_after = Pt(after)
        style.paragraph_format.line_spacing = 1.0
        style.paragraph_format.page_break_before = False
        pf = style.element.get_or_add_pPr()
        if pf.find(qn("w:keepNext")) is None:
            pf.append(OxmlElement("w:keepNext"))

    header = section.header.paragraphs[0]
    header.paragraph_format.space_after = Pt(1)
    left = header.add_run("BGer Radar")
    left.bold = True
    left.font.size = Pt(8)
    left.font.color.rgb = ORANGE
    _rfonts(left, "Calibri")
    right = header.add_run("      Technical report  ·  Suva  ·  Hack Apertus Zurich")
    right.font.size = Pt(8)
    right.font.color.rgb = MUTED
    _rfonts(right, "Calibri")
    paragraph_border(header, "FF8200", "8")

    footer = section.footer.paragraphs[0]
    footer.paragraph_format.space_before = Pt(1)
    pPr = footer._p.get_or_add_pPr()
    pBdr = OxmlElement("w:pBdr")
    top = OxmlElement("w:top")
    top.set(qn("w:val"), "single")
    top.set(qn("w:sz"), "6")
    top.set(qn("w:space"), "1")
    top.set(qn("w:color"), "E6E0D8")
    pBdr.append(top)
    pPr.append(pBdr)
    tabs = OxmlElement("w:tabs")
    tab = OxmlElement("w:tab")
    tab.set(qn("w:val"), "right")
    tab.set(qn("w:pos"), str(int(PAGE_W * 567)))
    tabs.append(tab)
    pPr.append(tabs)
    lab = footer.add_run("November 2026")
    lab.font.size = Pt(8)
    lab.font.color.rgb = MUTED
    _rfonts(lab, "Calibri")
    footer.add_run("\t")
    add_page_field(footer)

    props = doc.core_properties
    props.title = "BGer Radar — Technical report"
    props.subject = "Suva · Hack Apertus Zurich"
    props.category = "Technical report"
    props.language = "en-GB"


def h(doc: Document, text: str, level: int) -> None:
    p = doc.add_heading(text, level=level)
    for run in p.runs:
        run.font.color.rgb = INK
        run.italic = False
        _rfonts(run, "Calibri")
    if level == 1:
        paragraph_border(p, "FF8200", "10")
    keep_next(p)


def p(doc: Document, text: str, size=Pt(10.5), after=4, before=0, color=None, italic=False) -> None:
    para = doc.add_paragraph()
    para.paragraph_format.space_after = Pt(after)
    para.paragraph_format.space_before = Pt(before)
    para.paragraph_format.line_spacing = 1.05
    add_runs(para, text, size=size, color=color, italic=italic)


def bullet(doc: Document, text: str, level: int = 0) -> None:
    para = doc.add_paragraph()
    para.paragraph_format.left_indent = Cm(0.55 + level * 0.4)
    para.paragraph_format.first_line_indent = Cm(-0.28)
    para.paragraph_format.space_after = Pt(1)
    para.paragraph_format.space_before = Pt(0)
    para.paragraph_format.line_spacing = 1.02
    mark = para.add_run("•  " if level == 0 else "–  ")
    mark.bold = True
    mark.font.size = Pt(10.5)
    mark.font.color.rgb = ORANGE
    _rfonts(mark, "Calibri")
    add_runs(para, text, size=Pt(10.5))


def table(doc: Document, rows: list[list[str]], widths: list[float]) -> None:
    tbl = doc.add_table(rows=len(rows), cols=len(widths))
    set_table_widths(tbl, widths)
    borders(tbl)
    trPr = tbl.rows[0]._tr.get_or_add_trPr()
    trPr.append(OxmlElement("w:tblHeader"))
    for r, row in enumerate(rows):
        for c, text in enumerate(row):
            cell = tbl.rows[r].cells[c]
            set_cell_margins(cell, 50)
            shade_cell(cell, "2A2622" if r == 0 else ("FBF7F3" if r % 2 == 0 else "FFFFFF"))
            para = cell.paragraphs[0]
            para.paragraph_format.space_after = Pt(0)
            para.paragraph_format.space_before = Pt(0)
            para.paragraph_format.line_spacing = 1.0
            add_runs(para, text, size=Pt(8.5), color=WHITE if r == 0 else INK, bold=(r == 0))
    spacer = doc.add_paragraph()
    spacer.paragraph_format.space_before = Pt(1)
    spacer.paragraph_format.space_after = Pt(2)


def shot(doc: Document, figure: str, caption: str, height_cm: float, image: Path) -> None:
    cap = doc.add_paragraph()
    cap.paragraph_format.space_before = Pt(3)
    cap.paragraph_format.space_after = Pt(1)
    keep_next(cap)
    add_runs(cap, figure, size=Pt(9), bold=True)
    add_runs(cap, "  " + caption, size=Pt(9), color=MUTED, italic=True)

    tbl = doc.add_table(rows=1, cols=1)
    set_table_widths(tbl, [PAGE_W])
    borders(tbl, "C8C2BA", "8")
    cell = tbl.cell(0, 0)
    shade_cell(cell, "FFFFFF")
    set_cell_margins(cell, 40)
    valign(cell, "center")
    trPr = tbl.rows[0]._tr.get_or_add_trPr()
    trHeight = OxmlElement("w:trHeight")
    trHeight.set(qn("w:val"), str(int(height_cm * 567)))
    trHeight.set(qn("w:hRule"), "exact")
    trPr.append(trHeight)
    para = cell.paragraphs[0]
    para.alignment = WD_ALIGN_PARAGRAPH.CENTER
    para.paragraph_format.space_before = Pt(0)
    para.paragraph_format.space_after = Pt(0)
    im = Image.open(image)
    max_w = PAGE_W - 0.3
    max_h = height_cm - 0.25
    width = max_w
    height = width * im.height / im.width
    if height > max_h:
        height = max_h
        width = height * im.width / im.height
    para.add_run().add_picture(str(image), width=Cm(width), height=Cm(height))


def build() -> None:
    doc = Document()
    configure(doc)

    band = doc.add_table(rows=1, cols=1)
    set_table_widths(band, [PAGE_W])
    borders(band, "FF8200", "0")
    cell = band.cell(0, 0)
    shade_cell(cell, "FF8200")
    set_cell_margins(cell, 70)
    bp = cell.paragraphs[0]
    bp.paragraph_format.space_after = Pt(0)
    a = bp.add_run("SUVA")
    a.bold = True
    a.font.size = Pt(9)
    a.font.color.rgb = WHITE
    _rfonts(a, "Calibri")
    b = bp.add_run("      Hack Apertus  ·  Zurich  ·  November 2026")
    b.font.size = Pt(9)
    b.font.color.rgb = WHITE
    _rfonts(b, "Calibri")

    title = doc.add_paragraph()
    title.paragraph_format.space_before = Pt(6)
    title.paragraph_format.space_after = Pt(0)
    title.paragraph_format.line_spacing = 1.0
    tr = title.add_run("BGer Radar")
    tr.bold = True
    tr.font.size = Pt(22)
    tr.font.color.rgb = INK
    _rfonts(tr, "Calibri")

    sub = doc.add_paragraph()
    sub.paragraph_format.space_before = Pt(0)
    sub.paragraph_format.space_after = Pt(4)
    paragraph_border(sub, "FF8200", "12")
    add_runs(
        sub,
        "Finding relevant Federal Supreme Court judgements and preparing a Suva legal note.",
        size=Pt(11),
        color=MUTED,
        italic=True,
    )

    h(doc, "1. Management summary", 1)
    p(
        doc,
        "Suva lawyers spend a large share of their time searching new Federal Supreme Court judgements, reading them, and reducing each one to a one-page note. BGer Radar takes the recurring part of that work. The specialist keeps the legal judgement: relevance and the released text stay with the person, and the model cannot overwrite either.",
    )
    p(doc, "Four stations, in order:", after=2)
    bullet(doc, "**Collect.** New decisions arrive daily from OpenCaseLaw into Postgres.")
    bullet(doc, "**Triage.** Fixed rules mark the clear Suva cases as relevant. Apertus may only say review or not relevant.")
    bullet(doc, "**Summarise.** Relevant decisions become a German note and a French note, in one of three Suva forms.")
    bullet(doc, "**Work.** The original judgement sits beside the proposal. The lawyer corrects both and locks the result.")
    p(
        doc,
        "The product is a workplace, built around the morning of a legal specialist: open reviews first, the original judgement kept readable, and every proposal shown with the question, the reason, and up to two verbatim quotations.",
        before=3,
    )

    h(doc, "What makes the model defensive", 2)
    table(
        doc,
        [
            ["Principle", "What it means for Suva"],
            ["A missed relevant judgement costs more than an extra review.", "Missing text, an invalid answer, or an uncertain case stays on review. It is never dropped."],
            ["Only rules set relevant.", "Apertus cannot assign that label. Suva as a party, or accident or military insurance in the subject, is enough for the rule."],
            ["The specialist has the last word.", "A manual relevance decision and an edited summary are locked. The next run leaves them in place."],
            ["The assistant researches. It does not decide.", "Chat can read the database and start the same jobs as the buttons. Changing relevance and releasing text happens only in the case file."],
            ["The judgement is data.", "Instructions inside the text are ignored. Quotations, article numbers, amounts, and dates are not invented. German and French are written apart, with the Suva glossary."],
        ],
        [6.6, 10.8],
    )
    p(
        doc,
        "The same process runs on-premise, in a Swiss cloud, or air-gapped with a local model and a local database. At runtime it needs Postgres and an OpenAI-compatible Apertus endpoint. OpenCaseLaw is contacted only during import.",
    )

    h(doc, "2. Technical report", 1)
    h(doc, "2.1 Data collection and database", 2)
    p(
        doc,
        "Import is deterministic. No model is involved. The client calls the OpenCaseLaw API (CC0, at most four requests per second, with retries) and stores each decision in its own transaction, so an interrupted run continues on the next start. `parse.py` splits the full text into rubrum, facts, considerations, and the operative part, and cuts each consideration (E. 2.3 and so on) into its own row. The complete API payload is kept in `decisions.raw`.",
    )
    table(
        doc,
        [
            ["Mode", "What is fetched"],
            ["Initial import", "Every decision dated between MIN_DECISION_DATE and MAX_DECISION_DATE."],
            ["Daily job and Sync", "Recent publications, or the next decisions not yet stored. Sync takes five, then runs triage and summaries. The worker runs at 08:00 Europe/Zurich."],
        ],
        [3.6, 13.8],
    )
    p(
        doc,
        "Postgres is reached through `DATABASE_URL` (Supabase session pooler, or any Postgres). Row Level Security closes the public REST API. The app connects as the database owner. Collection writes the corpus, triage writes the classification, the summary service writes the notes. The UI only reads.",
    )
    table(
        doc,
        [
            ["Table", "One row is"],
            ["decisions", "One judgement: identity, dates, chamber, four text blocks, full text, links, raw JSON."],
            ["considerations", "One consideration. The assistant loads a single E. instead of the whole judgement."],
            ["citations", "One cited reference. Clickable in the case file when the cited decision is stored."],
            ["sync_runs", "One import run: window, counts, error."],
            ["triage", "The classification: relevant, not relevant, or review, plus question, reason, evidence, and rule hits."],
            ["triage_manual", "Who changed relevance by hand, and the comment. While this row exists, analysis does not overwrite it."],
            ["summaries", "A German and a French note. summary_block locks a human edit or a reference example."],
        ],
        [3.4, 14.0],
    )
    p(
        doc,
        "On a database that already has `decisions` and `triage`, do not run `schema_sketch.sql`. Apply `migrations/002_triage_summaries.sql` and `migrations/004_triage_manual.sql` once if those tables are missing. A new import is stored as review until analysis runs.",
        size=Pt(10),
    )

    h(doc, "2.2 Triage", 2)
    p(
        doc,
        "Relevance lives in `src/bger/triage/`. The expensive mistake is a missed relevant judgement, so the classifier fails open.",
    )
    p(doc, "**Stage 1 — rules.** An active rule in group R sets relevant and the model is not called. Group K is a hint only and never sets a label. Rules are bound to a section (parties, subject, considerations, disposition, or full text), folded, and matched as words. A missing section is unknown, not a hit.", after=2)
    bullet(doc, "**R.** Suva, CNA, or INSAI is a party, in German, French, or Italian. Or the subject is accident or military insurance (UVG, MVG, LAA, LAM, and the written names).")
    bullet(doc, "**K.** Suva anywhere in the text, another insurer in the rubrum, or an accident-insurance topic in the considerations. These hits are handed to the model as a pre-check.")
    p(
        doc,
        "**Stage 2 — Apertus, and only there.** If no R rule matches, Apertus receives the pre-check and the text at temperature 0. The prompt forbids the label relevant. Allowed answers are `review` (a concrete question can affect Suva’s work, or the text is too thin to reject) and `irrelevant` (the question actually decided has no concrete link; an accident in the history, a Suva report, or a passing UVG citation is not enough). The answer is JSON: question and reason in German, at most two verbatim quotations in the original language. An invalid answer is retried once. Missing text or a still-invalid answer is stored as review, with an error, so the decision stays on the lawyer’s list.",
        before=2,
    )
    p(
        doc,
        "**The person before the model.** A manual change writes the name and the comment to `triage_manual`. Later runs skip that row. Setting not relevant deletes the notes for that decision. Setting relevant asks for a summary when the summary engine is connected. `ground_truth` is the human reference for evaluation and is not the status on the dashboard. Rules and the prompt are versioned in `src/config/triage_config.json` and edited in Settings; saving creates a new version and activates it. The backlog runs when `TRIAGE_ENGINE=bger.triage.classify:classify_decision`.",
    )

    h(doc, "2.3 Summary", 2)
    p(
        doc,
        "Notes are written by `SUMMARY_ENGINE=bger.summary.form:summarise`. A note is created for a relevant decision that has none, and on demand for the decision that is open. A locked note (`summary_block`) is never overwritten.",
    )
    p(
        doc,
        "Before any model call, a deterministic classifier picks form A, B, or C from the judgement text. Suva as a party yields C. A definition or a scope rule without case density yields A. Mitigation of loss without a Suva link yields B. Otherwise weighted signals decide (daily allowance, integrity award, causality, amounts, dates, remand). The proposal is shown in a dialog. The lawyer chooses the form.",
    )
    table(
        doc,
        [
            ["Form", "Suva pattern", "Length"],
            ["A  Core holding", "One transferable rule", "One paragraph, 280 characters"],
            ["B  Rule with a case", "The rule and its conditions, then a short illustration", "Two paragraphs"],
            ["C  Case note", "Method, figures, authority, outcome", "Three to five paragraphs"],
        ],
        [4.0, 8.2, 5.2],
    )
    p(
        doc,
        "German and French are written in parallel, each with its own prompt. The French text is its own editorial note. Both prompts receive the same slices of the judgement, the glossary (`UVG`/`LAA`, `UVV`/`OLAA`, and the rest), and up to three locked human notes of the same form. Cases listed in `validation_cases.json` are kept out of those examples. The prompt forbids invented norms, amounts, dates, and BGE/ATF citations. Form A is cut to 280 characters on a sentence boundary. An empty note is not stored. The author is the model name. When a lawyer saves both languages, the same row is locked under their name.",
    )

    h(doc, "2.4 Use of Apertus", 2)
    table(
        doc,
        [
            ["Use", "Setting", "Bound"],
            ["Triage, stage 2", "8B or 70B, temperature 0", "JSON: review or irrelevant, question, reason, evidence"],
            ["Summary", "Active model, temperature 0.2", "Two independent calls, one per language"],
            ["Assistant in the case file", "Active model, at most six rounds", "Reads the database and starts jobs. Cannot set relevance or edit a note."],
        ],
        [4.4, 5.4, 7.6],
    )
    p(
        doc,
        "`src/bger/llm/apertus.py` calls `/chat/completions`. A self-hosted vLLM with the same API replaces the gateway without a code change. If the gateway rejects tool calling, the assistant answers once without tools. It does not invent judgements. Docket numbers and consideration numbers come from the database.",
    )

    h(doc, "3. User experience", 1)
    p(
        doc,
        "The UI is one page, in German and French, ordered for a working day: what is open, then the list, then the file. The original judgement is marked read-only. Work happens on the right. The user name is an attribution label sent as `X-User`, stored with every manual change. It is not a login.",
    )
    bullet(doc, "**Dashboard.** Greeting, relevant decisions in the selected period, and how many are still to review. Four counts filter the list. Weekly volume, last 24 hours, manual decisions, both backlogs, and chambers sit beside them.")
    bullet(doc, "**Browser.** Search, status, language, chamber, optional full text, sorted by date. A row opens the file as a tab.")
    bullet(doc, "**Case file.** Left: rubrum, headnote, facts, numbered considerations, operative part, citations, links to OpenCaseLaw and bger.ch. Right: relevance (reason, evidence, rule hits, re-run, manual change), the note (DE/FR, form A/B/C, edit, lock), and the assistant for this decision.")
    bullet(doc, "**Settings,** from the name in the bar. Triage versions, 8B or 70B, the prompt, and R and K rules. Whether the summary engine is connected. The display name. The Apertus model used for chat and summaries. Address and key stay in `.env`.")

    doc.add_page_break()
    shot(doc, "Figure 1.", "Dashboard — open reviews, counts, and volume.", 11.2, SHOTS / "dashboard.png")
    shot(doc, "Figure 2.", "Case file — judgement, relevance, bilingual note, assistant.", 11.2, SHOTS / "case.png")
    doc.add_page_break()
    shot(doc, "Figure 3.", "Settings — triage rules, model, and the lawyer’s name.", 18.0, SHOTS / "settings.png")
    doc.add_page_break()

    h(doc, "4. Installation", 1)
    p(
        doc,
        "Python 3.10 or newer, Postgres, and an OpenAI-compatible Apertus v1.5 endpoint. From the repository root: create a virtual environment, install `src/requirements.txt`, and place a `.env` next to it. Do not commit secrets.",
    )
    table(
        doc,
        [
            ["Variable", "Role"],
            ["DATABASE_URL", "Postgres connection. On Supabase, the session pooler on port 5432."],
            ["MIN_DECISION_DATE, MAX_DECISION_DATE", "Window of the initial import. An empty end date means no end."],
            ["APERTUS_BASE_URL, APERTUS_API_KEY, APERTUS_MODEL", "Gateway and model. These are the challenge variables LLM_BASE_URL, LLM_API_KEY, and LLM_NAME."],
            ["TRIAGE_ENGINE", "bger.triage.classify:classify_decision — enables the dashboard backlog."],
            ["SUMMARY_ENGINE", "bger.summary.form:summarise — the form A/B/C writer."],
        ],
        [6.4, 11.0],
    )
    p(doc, "Start, from the repository root. The UI is at http://127.0.0.1:8000. `GET /api/health` returns ok.", after=2)
    bullet(doc, "`py src\\server.py`")
    bullet(doc, "Initial import, from `src`: `py -m bger.datacollection.sync --limit 5 --dry-run`, then `--initial`.")
    bullet(doc, "Daily import beside the app: `py -m bger.datacollection.worker`. Sync in the UI fetches the next five decisions and continues with triage and notes.")
    p(
        doc,
        "A run is complete when the dashboard shows a last import, Settings shows Apertus connected and an active triage version, a manual relevance change keeps the lawyer’s name, and a saved note stays locked on the next generation.",
        before=2,
    )

    h(doc, "5. Limits", 1)
    bullet(doc, "A relevant judgement that matches no R rule reaches the lawyer only if the model sends it to review. The model cannot promote it.")
    bullet(doc, "Long judgements are clipped in the prompt. The prompt says so.")
    bullet(doc, "Italian judgements are read in the original. The notes are German and French, as the task requires.")
    bullet(doc, "Note quality depends on Apertus and on the locked human examples. An empty reference set still picks a form, with fewer style anchors.")

    doc.save(OUT)
    print(OUT)


if __name__ == "__main__":
    build()
