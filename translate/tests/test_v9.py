"""Technical tests for V9. No live model calls."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.config_loader import judgements_dir  # noqa: E402
from src.extractor import (  # noqa: E402
    extract_case,
    segment_judgment,
    source_hash,
    verify_unit_quotes,
)
from src.manifest import apply_manual, build_manifest  # noqa: E402
from src.reference_index import ensure_split_files, validation_ids  # noqa: E402
from src.retriever import retrieve  # noqa: E402
from src.schemas import RetrievalHit, SelectionManifest, Unit  # noqa: E402
from src.verifier import deterministic_findings  # noqa: E402
from src.writer_de import build_messages as de_messages  # noqa: E402
from src.writer_de import write_de  # noqa: E402
from src.writer_fr import build_messages as fr_messages  # noqa: E402
from src.writer_fr import write_fr  # noqa: E402
from src.pipeline_v9 import regenerate_language, update_manifest_selection  # noqa: E402


def _read(name: str) -> str:
    return (judgements_dir() / name).read_text(encoding="utf-8")


class SegmentationTests(unittest.TestCase):
    def test_lossless_german_and_french(self) -> None:
        for name in ("Export_4A_106_2025_ORIGINAL.txt", "Export_8C_613_2025_ORIGINAL.txt"):
            text = _read(name)
            segments = segment_judgment(text)
            self.assertEqual("".join(s.text for s in segments), text)
            self.assertEqual(segments[0].start, 0)
            self.assertEqual(segments[-1].end, len(text))
            extracted = extract_case(text)
            self.assertEqual(extracted["quote_errors"], [])
            self.assertGreater(extracted["source_chars"], 1000)

    def test_consideration_numbers_with_and_without_trailing_dot(self) -> None:
        text = (
            "Erwägungen:\n\n"
            "1. Die Regel gilt.\n\n"
            "1.1 Die Ausnahme gilt nur bei Fristablauf.\n\n"
            "2.1. Die Vorinstanz hat dies offengelassen.\n"
        )
        segments = segment_judgment(text)
        numbers = [s.number for s in segments if s.kind == "considerations" and s.number]
        self.assertEqual(numbers, ["1", "1.1", "2.1"])
        self.assertEqual("".join(s.text for s in segments), text)

    def test_unrecognized_text_is_kept(self) -> None:
        text = "Freier Text ohne Rubriken.\n\nWeiterer Absatz."
        segments = segment_judgment(text)
        self.assertEqual("".join(s.text for s in segments), text)
        self.assertTrue(any(s.kind == "unclassified" for s in segments))


class RetrieverIsolationTests(unittest.TestCase):
    def setUp(self) -> None:
        ensure_split_files()
        self.holdout = next(iter(validation_ids()))
        self.records = [
            {
                "export_id": "Export_4A_106_2025",
                "case_id": "4A_106/2025",
                "docket": "4A_106/2025",
                "source_sha256": "aaa",
                "split": "train",
                "legal_provisions": ["Art. 6"],
                "legal_questions": ["Schadenminderung Berufswechsel"],
                "editorial_profile": "Schadenminderung Berufswechsel Übergangsfrist",
                "reference_de": "Berufswechsel",
                "reference_fr": "reconversion",
                "selected_units": [],
                "omitted_topics": [],
            },
            {
                "export_id": self.holdout,
                "case_id": "hold",
                "docket": "8C_1/2020",
                "source_sha256": "bbb",
                "split": "validation",
                "legal_provisions": ["Art. 6"],
                "legal_questions": ["Schadenminderung Berufswechsel"],
                "editorial_profile": "Schadenminderung Berufswechsel",
                "reference_de": "holdout",
                "reference_fr": "holdout",
                "selected_units": [],
                "omitted_topics": [],
            },
        ]

    def test_excludes_self_and_validation(self) -> None:
        hits = retrieve(
            original_text="Schadenminderung Berufswechsel Übergangsfrist Art. 6",
            export_id="Export_4A_106_2025",
            source_sha256="aaa",
            docket="4A_106/2025",
            k=5,
            records=self.records,
        )
        ids = {h.export_id for h in hits}
        self.assertNotIn("Export_4A_106_2025", ids)
        self.assertNotIn(self.holdout, ids)

    def test_returned_cases_are_distinct(self) -> None:
        text = _read("Export_4A_106_2025_ORIGINAL.txt")
        hits = retrieve(
            original_text=text,
            export_id="Export_4A_106_2025",
            source_sha256=source_hash(text),
            docket="4A_106/2025",
        )
        ids = [h.export_id for h in hits]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertNotIn("Export_4A_106_2025", set(ids))
        self.assertTrue(set(ids).isdisjoint(validation_ids()))


class LanguageIndependenceTests(unittest.TestCase):
    def test_writers_do_not_see_the_other_draft(self) -> None:
        manifest = SelectionManifest(source_hash="x", source_language="de")
        marker = "NUR_DEUTSCH_MARKER_ZX91"
        fr_marker = "SEULEMENT_FR_MARQUEUR_QY82"
        hit = RetrievalHit(
            case_id="other",
            export_id="Export_8C_129_2025",
            score=0.2,
            reference_de="Beispiel DE " + marker,
            reference_fr="Exemple FR " + fr_marker,
        )
        de = json.dumps(
            de_messages(
                original_text="Original",
                manifest=manifest,
                hits=[hit],
                glossary_block="UVV → OLAA",
                rules=["Regel"],
                repair_findings=[{"error_code": "MISSING_UNIT", "detail": marker}],
                own_draft=marker,
            ),
            ensure_ascii=False,
        )
        fr = json.dumps(
            fr_messages(
                original_text="Original",
                manifest=manifest,
                hits=[hit],
                glossary_block="OLAA ← UVV",
                rules=["Règle"],
                repair_findings=[{"error_code": "MISSING_UNIT", "detail": fr_marker}],
                own_draft=fr_marker,
            ),
            ensure_ascii=False,
        )
        self.assertNotIn(fr_marker, de)
        self.assertNotIn("reference_fr", de)
        self.assertNotIn(marker, fr)
        self.assertNotIn("reference_de", fr)

    def test_prompts_do_not_force_paragraph_count(self) -> None:
        for name in ("writer_de.txt", "writer_fr.txt"):
            text = (ROOT / "prompts" / name).read_text(encoding="utf-8").lower()
            self.assertNotIn("absatzzahl", text)
            self.assertNotIn("nombre de paragraphes imposé", text)
            self.assertNotIn("beitragsform", text)


class VerifierAndManifestTests(unittest.TestCase):
    def test_ungrounded_number_and_empty(self) -> None:
        text = _read("Export_4A_106_2025_ORIGINAL.txt")
        extracted = extract_case(text)
        units = [Unit(**u) for u in extracted["units"][:2]]
        manifest = build_manifest(
            source_hash=extracted["source_hash"],
            source_language="de",
            units=units,
            selection={"selected": [{"unit_id": units[0].unit_id, "required": True, "reason": "test"}]},
            hits=[],
        )
        empty = deterministic_findings(original=text, manifest=manifest, text="", language="de")
        self.assertTrue(any(f.error_code == "EMPTY_OUTPUT" for f in empty))
        bad = deterministic_findings(
            original=text,
            manifest=manifest,
            text=(
                "Die Vorinstanz wies die Klage ab. Die Zahlung beträgt CHF 99999999 "
                "und soll angeblich der Schadenminderung entsprechen. Weitere Sätze "
                "füllen den Beitrag auf die Mindestlänge für die Prüfung."
            ),
            language="de",
        )
        self.assertTrue(any(f.error_code == "UNGROUNDED_NUMBER" for f in bad))

    def test_french_prose_is_rejected_as_german(self) -> None:
        manifest = SelectionManifest(source_language="fr")
        french = (
            "Le Tribunal fédéral confirme la condamnation et rejette le recours. "
            "Il retient que les faits sont établis et que l'intérêt public l'emporte sur l'intérêt privé."
        )
        german = (
            "Das Bundesgericht weist die Beschwerde ab. Die Vorinstanz hat den Sachverhalt "
            "verbindlich festgestellt, und das Bundesgericht prüft ihn nur auf Willkür."
        )
        wrong = deterministic_findings(original="x", manifest=manifest, text=french, language="de")
        self.assertTrue(any(f.error_code == "WRONG_LANGUAGE" and f.severity == "major" for f in wrong))
        ok = deterministic_findings(original="x", manifest=manifest, text=german, language="de")
        self.assertFalse(any(f.error_code == "WRONG_LANGUAGE" for f in ok))
        french_ok = deterministic_findings(original="x", manifest=manifest, text=french, language="fr")
        self.assertFalse(any(f.error_code == "WRONG_LANGUAGE" for f in french_ok))

    def test_missing_qualifier_and_wrong_role(self) -> None:
        from src.schemas import SelectedUnit, SourceRef

        manifest = SelectionManifest(
            source_hash="x",
            selected_units=[
                SelectedUnit(
                    unit_id="U001",
                    speaker="party",
                    court_treatment="left_open",
                    qualifier_refs=["nur wenn die Übergangsfrist eingehalten wurde"],
                    source_refs=[
                        SourceRef(
                            segment_id="E1",
                            quote="Die Beschwerde ist unbegründet",
                            start=0,
                            end=10,
                        )
                    ],
                )
            ],
        )
        findings = deterministic_findings(
            original="Die Beschwerde ist unbegründet.",
            manifest=manifest,
            text=(
                "Das Bundesgericht stellt fest, dass die Beschwerde unbegründet ist. "
                "Weitere Ausführungen zur Übergangslösung und zur Schadenminderung folgen im Text. "
                "Die Ausnahmefrage wird als entschieden dargestellt."
            ),
            language="de",
        )
        codes = {f.error_code for f in findings}
        self.assertIn("MISSING_QUALIFIER", codes)
        self.assertIn("ROLE_MISMATCH", codes)
        self.assertIn("OPEN_QUESTION_AS_DECIDED", codes)

    def test_manual_manifest_edit_and_independent_regen(self) -> None:
        text = _read("Export_8C_613_2025_ORIGINAL.txt")[:4000]
        extracted = extract_case(text if len(text) > 500 else _read("Export_8C_613_2025_ORIGINAL.txt"))
        # use full text so segmentation stays valid
        text = _read("Export_8C_613_2025_ORIGINAL.txt")
        extracted = extract_case(text)
        units = [Unit(**u) for u in extracted["units"]]
        manifest = build_manifest(
            source_hash=source_hash(text),
            source_language="fr",
            units=units,
            selection={"selected": [{"unit_id": units[0].unit_id, "required": True, "reason": "a"}]},
            hits=[],
        )
        updated = update_manifest_selection(
            manifest.model_dump(),
            [u.model_dump() for u in units],
            include=[units[1].unit_id],
            exclude=[units[0].unit_id],
        )
        ids = [u["unit_id"] for u in updated["selected_units"]]
        self.assertIn(units[1].unit_id, ids)
        self.assertNotIn(units[0].unit_id, ids)

        def chat(messages, **kwargs):
            blob = json.dumps(messages, ensure_ascii=False)
            self.assertNotIn("DE_DRAFT_SHOULD_NOT_LEAK", blob)
            return json.dumps(
                {
                    "text": (
                        "La notice française autonome reprend les conditions de la "
                        "diminution du dommage et la période de transition utile pour "
                        "la pratique de l'assurance. Elle reste fondée sur l'arrêt."
                    ),
                    "coverage": [],
                }
            )

        out = regenerate_language(
            original_text=text,
            manifest=updated,
            language="fr",
            hits=[],
            chat=chat,
        )
        self.assertIn("française", out["text"])
        self.assertGreaterEqual(out["llm_calls"], 1)

    def test_invalid_writer_json(self) -> None:
        manifest = SelectionManifest()
        draft = write_de(
            original_text="Original",
            manifest=manifest,
            hits=[],
            glossary_block="",
            rules=[],
            chat=lambda *a, **k: "kein json",
        )
        self.assertTrue(draft["invalid_json"])
        self.assertEqual(draft["text"], "kein json")

    def test_french_provision_matches_german_original(self) -> None:
        from src.extractor import provision_key
        from src.schemas import SelectedUnit

        self.assertEqual(provision_key("Art. 61 Abs. 1"), provision_key("art. 61 al. 1"))
        manifest = SelectionManifest(
            source_hash="x",
            source_language="de",
            selected_units=[
                SelectedUnit(
                    unit_id="U001",
                    kind="legal_rule",
                    source_refs=[],
                    required=True,
                )
            ],
        )
        findings = deterministic_findings(
            original="Nach aArt. 61 Abs. 1 Satz 1 VVG und Art. 38a Abs. 1 VVG gilt die Frist.",
            manifest=manifest,
            text=(
                "Selon l'art. 61 al. 1 VVG et l'art. 38a al. 1 VVG, le délai de transition "
                "doit être raisonnable pour la personne assurée dans la pratique suisse."
            ),
            language="fr",
            coverage=[{"unit_id": "U001"}],
        )
        self.assertFalse(any(f.error_code == "UNGROUNDED_PROVISION" for f in findings))

    def test_notice_placeholder_is_rejected(self) -> None:
        from src.draft_parse import parse_writer_draft

        draft = parse_writer_draft('{"text": "notice", "coverage": []}')
        self.assertTrue(draft["empty"])
        fr = write_fr(
            original_text="Arrêt",
            manifest=SelectionManifest(source_language="de"),
            hits=[],
            glossary_block="",
            rules=[],
            chat=lambda *a, **k: '{"text": "notice", "coverage": []}',
        )
        self.assertTrue(fr["empty"])

    def test_quotes_must_exist(self) -> None:
        from src.schemas import SourceRef

        unit = Unit(
            unit_id="U001",
            kind="fact",
            source_refs=[SourceRef(segment_id="S_A", quote="nicht im text", start=0, end=5)],
            text="x",
        )
        self.assertEqual(verify_unit_quotes("abcdef", [unit]), ["U001"])


class ConfigTests(unittest.TestCase):
    def test_glossary_uvv_and_no_v8_targets_in_v9(self) -> None:
        glossary = json.loads((ROOT / "config" / "glossary.json").read_text(encoding="utf-8"))
        pairs = {(e["de"], e["fr"]) for e in glossary["eintraege"]}
        self.assertIn(("UVV", "OLAA"), pairs)
        cfg = json.loads((ROOT / "config" / "suva_v9.json").read_text(encoding="utf-8"))
        self.assertEqual(cfg["schema_version"], 9)
        blob = json.dumps(cfg)
        self.assertNotIn("ziel_absatzzahl", blob)
        self.assertNotIn("train45_forms", blob)
        self.assertNotIn("beitragsform_auswahl", blob)


if __name__ == "__main__":
    unittest.main()
