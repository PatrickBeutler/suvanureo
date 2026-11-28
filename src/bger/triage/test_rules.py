import unittest

from bger.triage.classify import evaluate_rules
from bger.triage.rules import fold, word_hit


class FoldTests(unittest.TestCase):
    def test_folds_accents_and_case(self):
        self.assertEqual(fold("Militärversicherung"), "militarversicherung")
        self.assertEqual(fold("Caisse nationale"), "caisse nationale")

    def test_whole_word_only(self):
        folded = fold("Die Suva lehnte ab. Eine Suvasache liegt nicht vor.")
        self.assertIsNotNone(word_hit(folded, fold("suva")))
        self.assertIsNone(word_hit(fold("Die Suvasache"), fold("suva")))

    def test_phrase_with_apostrophe(self):
        text = fold("la Caisse nationale suisse d'assurance en cas d'accidents")
        self.assertIsNotNone(word_hit(text, fold("caisse nationale suisse d'assurance en cas d'accidents")))


class RuleTests(unittest.TestCase):
    def test_r_rule_matches_party_name(self):
        rules = [{
            "group": "R", "active": True, "title": "Suva ist Partei", "reason": "Suva ist Partei.",
            "scope": "parties", "terms": ["suva"],
        }]
        checked = evaluate_rules({"rubrum": "A.________ gegen die Schweizerische Unfallversicherungsanstalt (Suva)."}, rules)
        self.assertEqual(checked[0]["id"], "R1")
        self.assertEqual(checked[0]["status"], "matched")
        self.assertIn("Suva", checked[0]["excerpt"])

    def test_missing_section_is_unknown_and_disabled_is_not_matched(self):
        rules = [
            {"group": "R", "active": True, "title": "Gegenstand", "reason": "", "scope": "subject", "terms": ["uvg"]},
            {"group": "K", "active": False, "title": "Aus", "reason": "", "scope": "full_text", "terms": ["suva"]},
        ]
        checked = evaluate_rules({"title": None, "full_text": "Suva"}, rules)
        self.assertEqual([row["status"] for row in checked], ["unknown", "not_matched"])
        self.assertEqual([row["id"] for row in checked], ["R1", "K1"])


if __name__ == "__main__":
    unittest.main()
