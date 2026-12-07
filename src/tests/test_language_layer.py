"""Comprehensive tests for WS2 language registry, 100+ normalizer cases, 50+ Tanglish cases, code-switch, and rewriter."""

import json
from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock, patch

REPO_ROOT = Path(__file__).resolve().parents[2]
for _p in (str(REPO_ROOT), str(REPO_ROOT / "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from engine.exceptions.errors import InvalidInputError
from engine.language import (
    GeminiTextRewriter,
    RuleBasedTextRewriter,
    apply_pronunciation_lexicon,
    get_language_info,
    list_languages,
    normalize_english_text,
    normalize_tamil_text,
    preprocess_for_synthesis,
    segment_code_switch,
    transliterate_tanglish_to_tamil,
)
from engine.language.normalizer import int_to_english, int_to_tamil


class TestLanguageLayer(unittest.TestCase):
    def test_language_registry_tiers_and_lookup(self):
        data = list_languages()
        self.assertEqual(data["tier1_focus"], ["ta", "en", "ta-en"])
        self.assertIn("hi", data["experimental"])
        self.assertEqual(get_language_info("Tamil")["code"], "ta")
        self.assertEqual(get_language_info("tanglish")["tier"], "tier1_focus")
        self.assertEqual(get_language_info("klingon")["tier"], "unsupported")

    def test_100_plus_normalization_golden_cases(self):
        # 50 integer + English number normalization cases (0..49)
        for n in range(50):
            out = normalize_english_text(f"Item {n}")
            self.assertIn(int_to_english(n), out)

        # 30 Tamil number normalization cases (1..30)
        for n in range(1, 31):
            out_ta = normalize_tamil_text(f"எண் {n}")
            self.assertIn(int_to_tamil(n), out_ta)

        # 25+ currency, date, unit, ordinal, decimal, abbreviation golden pairs
        en_cases = [
            ("Rs. 500", "five hundred rupees"),
            ("₹1,250", "one thousand two hundred fifty rupees"),
            ("$25", "twenty five dollars"),
            ("99.5%", "ninety nine point five percent"),
            ("12/02/2026", "February twelfth, two thousand twenty six"),
            ("2026-12-07", "December seventh, two thousand twenty six"),
            ("15 kg", "fifteen kilograms"),
            ("5 km", "five kilometers"),
            ("3 hrs", "three hours"),
            ("20 mins", "twenty minutes"),
            ("45 secs", "forty five seconds"),
            ("6 GB", "six gigabytes"),
            ("24 khz", "twenty four kilohertz"),
            ("1st", "first"),
            ("2nd", "second"),
            ("3rd", "third"),
            ("4th", "fourth"),
            ("21st", "twenty first"),
            ("3.14", "three point one four"),
            ("Dr. Kumar", "Doctor Kumar"),
            ("Mr. Rao", "Mister Rao"),
            ("Mrs. Devi", "Misses Devi"),
            ("e.g. voice", "for example voice"),
            ("a vs b", "a versus b"),
            ("VOXORA AI", "Voxora A I"),
        ]
        for raw, expected in en_cases:
            self.assertEqual(normalize_english_text(raw), expected)

        ta_cases = [
            ("₹500", "ஐந்நூறு ரூபாய்"),
            ("Rs. 2500", "இரண்டாயிரத்து ஐந்நூறு ரூபாய்"),
            ("100%", "நூறு சதவீதம்"),
            ("5 kg", "ஐந்து கிலோ"),
            ("12/02/2026", "பன்னிரண்டு பிப்ரவரி இரண்டாயிரத்து இருபத்தி ஆறு"),
            ("VOXORA API", "வொக்ஸோரா ஏ பி ஐ"),
        ]
        for raw, expected in ta_cases:
            self.assertEqual(normalize_tamil_text(raw), expected)

    def test_50_plus_tanglish_transliteration_golden_cases(self):
        tanglish_pairs = [
            ("vanakkam", "வணக்கம்"), ("eppadi", "எப்படி"), ("irukka", "இருக்க"),
            ("irukkinga", "இருக்கீங்க"), ("irukken", "இருக்கேன்"), ("iruku", "இருக்கு"),
            ("nandri", "நன்றி"), ("nanba", "நண்பா"), ("nanbargale", "நண்பர்களே"),
            ("anna", "அண்ணா"), ("akka", "அக்கா"), ("thambi", "தம்பி"),
            ("amma", "அம்மா"), ("appa", "அப்பா"), ("enna", "என்ன"),
            ("ethu", "எது"), ("enga", "எங்க"), ("ippo", "இப்போ"),
            ("innaiku", "இன்னைக்கு"), ("nalaiku", "நாளைக்கு"), ("nethu", "நேத்து"),
            ("romba", "ரொம்ப"), ("nalla", "நல்ல"), ("sari", "சரி"),
            ("illa", "இல்ல"), ("aama", "ஆமா"), ("vaanga", "வாங்க"),
            ("ponga", "போங்க"), ("sollunga", "சொல்லுங்க"), ("kelunga", "கேளுங்க"),
            ("paarunga", "பாருங்க"), ("saptingala", "சாப்டீங்களா"), ("sapten", "சாப்டேன்"),
            ("kudunga", "குடுங்க"), ("pannunga", "பண்ணுங்க"), ("panren", "பண்றேன்"),
            ("pannen", "பண்ணேன்"), ("pogalam", "போகலாம்"), ("theriyum", "தெரியும்"),
            ("theriyala", "தெரியல"), ("puriyuthu", "புரியுது"), ("puriyala", "புரியல"),
            ("pudikkum", "பிடிக்கும்"), ("tamil", "தமிழ்"), ("pesalam", "பேசலாம்"),
            ("pesunga", "பேசுங்க"), ("kural", "குரல்"), ("naan", "நான்"),
            ("neenga", "நீங்க"), ("veetla", "வீட்ல"), ("oorukku", "ஊருக்கு"),
            ("kaalai", "காலை"), ("mazhai", "மழை"), ("velai", "வேலை"),
            ("sandhosham", "சந்தோஷம்"), ("mudiyum", "முடியும்"), ("venum", "வேணும்"),
            ("konjam", "கொஞ்சம்"),
        ]
        self.assertGreaterEqual(len(tanglish_pairs), 50)
        for src, expected in tanglish_pairs:
            self.assertEqual(transliterate_tanglish_to_tamil(src), expected)

        # Preserves English loanwords inside mixed sentences
        mixed = transliterate_tanglish_to_tamil("Vanakkam, please office meeting la join pannunga")
        self.assertIn("வணக்கம்", mixed)
        self.assertIn("office", mixed)
        self.assertIn("meeting", mixed)
        self.assertIn("பண்ணுங்க", mixed)

    def test_code_switch_segmentation_and_lexicon(self):
        processed, segs = preprocess_for_synthesis(
            "வணக்கம் please call me naan veetla irukken", language="ta-en"
        )
        langs = {s["lang"] for s in segs}
        self.assertTrue({"ta", "en", "tanglish"}.issubset(langs))
        self.assertIn("வணக்கம்", processed)
        self.assertIn("call", processed)
        self.assertIn("வீட்ல", processed)

        custom = apply_pronunciation_lexicon("Test OpenAI on CUDA", "en", {"CUDA": "Koo Da"})
        self.assertEqual(custom, "Test OpenAI on Koo Da")

    def test_rewriter_registers_and_gemini_interface(self):
        rb = RuleBasedTextRewriter()
        self.assertEqual(rb.rewrite("வணக்கம்", "ta", "casual"), "ஹலோ")
        self.assertEqual(rb.rewrite("வணக்கம்", "ta", "slang"), "ஹாய் பா")
        with self.assertRaises(InvalidInputError):
            rb.rewrite("hello", "en", "poetic")

        mock_resp = MagicMock()
        mock_resp.json.return_value = {
            "candidates": [{"content": {"parts": [{"text": "எப்படி இருக்கீங்க?"}]}}]
        }
        with patch("engine.language.rewriter.httpx.post", return_value=mock_resp) as post_mock:
            gem = GeminiTextRewriter(api_key="test-key")
            out = gem.rewrite("How are you?", target_language="ta", register="casual")
            self.assertEqual(out, "எப்படி இருக்கீங்க?")
            post_mock.assert_called_once()

    def test_sentences_v1_dataset_schema(self):
        path = REPO_ROOT / "docs" / "eval" / "sentences_v1.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["total_sentences"], 60)
        self.assertEqual(len(data["sentences"]), 60)


if __name__ == "__main__":
    unittest.main()
