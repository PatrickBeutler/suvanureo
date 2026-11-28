import unittest

from bger.summary.form.classify import classify_text
from bger.summary.form.writer import _cap_form_a


class ClassifyTests(unittest.TestCase):
    def test_suva_party_is_case_note(self):
        text = "A.________ gegen die Schweizerische Unfallversicherungsanstalt (Suva). Die Suva lehnte die Leistung ab."
        result = classify_text(text)
        self.assertEqual(result["form"], "C")
        self.assertEqual(result["confidence"], "hoch")

    def test_definition_without_case_density_is_rule(self):
        text = "Eine unfallähnliche Körperschädigung gilt als Unfall, wenn sie die gesetzlichen Voraussetzungen erfüllt."
        result = classify_text(text)
        self.assertEqual(result["form"], "A")

    def test_form_a_cap_keeps_article_reference(self):
        text = "Art. 6 Abs. 1 UVG setzt eine natürliche Kausalität voraus. Der Versicherte muss die Voraussetzungen beweisen. Ein weiterer Satz macht den Text zu lang und muss entfallen, weil die Kernaussage hart begrenzt ist und keine Fallgeschichte tragen darf."
        short = _cap_form_a(text, 120)
        self.assertLessEqual(len(short), 120)
        self.assertIn("Art. 6 Abs. 1", short)


if __name__ == "__main__":
    unittest.main()
