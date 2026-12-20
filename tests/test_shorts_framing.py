import json
import re
import unittest
from unittest.mock import patch

import config
from agents import scriptwriter


def _sample_script_json(s1="Oracle beat expectations and shares jumped 2%.", s2="Revenue rose 38% to $22.1B.", s3="Management guided lower cash burn in the second half."):
    return json.dumps({
        "title": "Oracle Q2 FY2027 #Shorts",
        "description": "Oracle Q2 earnings recap.",
        "tags": ["ORCL"],
        "sections": [
            {"id": 1, "section_type": "hook", "title": "hook_internal", "narration": s1, "bullet_points": [], "caption_text": "", "duration_seconds": 24},
            {"id": 2, "section_type": "content", "title": "content_internal", "narration": s2, "bullet_points": [], "caption_text": "", "duration_seconds": 45},
            {"id": 3, "section_type": "cta", "title": "cta_internal", "narration": s3, "bullet_points": [], "caption_text": "", "duration_seconds": 26},
        ],
    })


def _sample_research(ticker="ORCL", company_name="Oracle Corporation", quarter="Q2", fy="FY2027"):
    return {
        "ticker": ticker,
        "company_name": company_name,
        "quarter": quarter,
        "fy": fy,
        "topic": f"{ticker} {quarter} {fy}".strip(),
        "video_title": f"{company_name} {quarter} {fy} Earnings",
        "hook_question": "Can cloud demand outrun cash burn?",
        "key_points": ["Revenue beat expectations."],
        "scorecard": {},
    }


class ShortsFramingTests(unittest.TestCase):
    def test_company_suffix_stripping(self):
        cases = (
            ("Oracle Corporation", "ORCL", "Oracle"),
            ("Broadcom Inc.", "AVGO", "Broadcom"),
            ("Synopsys, Inc.", "SNPS", "Synopsys"),
            ("Coherent Corp.", "COHR", "Coherent"),
            ("", "NVDA", "NVDA"),
            ("   ", "MSFT", "MSFT"),
        )
        for company_name, ticker, expected in cases:
            with self.subTest(company_name=company_name, ticker=ticker):
                self.assertEqual(
                    scriptwriter._short_company_name({"company_name": company_name, "ticker": ticker}),
                    expected,
                )

    def test_rotation_covers_variants_and_is_deterministic(self):
        sample = _sample_research()
        first = scriptwriter._select_shorts_frame(sample)
        second = scriptwriter._select_shorts_frame(sample)
        self.assertEqual(first, second)

        seen_intros = set()
        seen_outros = set()
        for idx in range(60):
            research = _sample_research(ticker=f"T{idx}", company_name="Acme Corp.")
            intro, outro = scriptwriter._select_shorts_frame(research)
            seen_intros.add(intro)
            seen_outros.add(outro)

        self.assertEqual(len(seen_intros), len(config.SHORTS_INTRO_TEMPLATES))
        self.assertEqual(len(seen_outros), len(config.SHORTS_OUTRO_TEMPLATES))

    @patch("agents.scriptwriter.generate")
    def test_shorts_prepends_intro_and_appends_outro(self, generate_mock):
        generate_mock.return_value = _sample_script_json()
        research = _sample_research()
        expected_intro, expected_outro = scriptwriter._select_shorts_frame(research)

        script = scriptwriter.write_script(research, video_type="shorts")

        self.assertEqual(len(script["sections"]), 3)
        self.assertTrue(script["sections"][0]["narration"].startswith(expected_intro))
        self.assertEqual(script["sections"][1]["narration"], "Revenue rose 38% to $22.1B.")
        self.assertTrue(script["sections"][2]["narration"].endswith(expected_outro))
        self.assertEqual(script["video_type"], "shorts")

    @patch("agents.scriptwriter.generate")
    def test_duplicate_greeting_and_cta_stripped(self, generate_mock):
        generate_mock.return_value = _sample_script_json(
            s1="Welcome back to the channel! Oracle beat expectations and jumped 2%.",
            s3="Oracle sees lower cash burn ahead. Subscribe to Beat or Miss!",
        )
        research = _sample_research()
        expected_intro, expected_outro = scriptwriter._select_shorts_frame(research)

        script = scriptwriter.write_script(research, video_type="shorts")
        s1 = script["sections"][0]["narration"]
        s3 = script["sections"][2]["narration"]

        self.assertEqual(s1, f"{expected_intro} Oracle beat expectations and jumped 2%.")
        self.assertEqual(s3, f"Oracle sees lower cash burn ahead. {expected_outro}")

    @patch("agents.scriptwriter.generate")
    def test_non_earnings_uses_fallback_intro(self, generate_mock):
        generate_mock.return_value = _sample_script_json(
            s1="Markets rallied after the decision.",
            s3="Watch bond yields next week.",
        )
        research = {
            "topic": "Macro weekly recap",
            "video_title": "Macro Weekly Recap",
            "key_points": ["Yields moved lower."],
        }
        expected_intro, expected_outro = scriptwriter._select_shorts_frame(research)

        self.assertEqual(expected_intro, config.SHORTS_INTRO_FALLBACK)
        script = scriptwriter.write_script(research, video_type="shorts")
        self.assertTrue(script["sections"][0]["narration"].startswith(config.SHORTS_INTRO_FALLBACK))
        self.assertTrue(script["sections"][2]["narration"].endswith(expected_outro))

    def test_framing_is_idempotent(self):
        research = _sample_research()
        script = json.loads(_sample_script_json())
        once = scriptwriter._apply_shorts_framing(json.loads(json.dumps(script)), research)
        twice = scriptwriter._apply_shorts_framing(json.loads(json.dumps(once)), research)
        self.assertEqual(once, twice)

    @patch("agents.scriptwriter.generate")
    def test_prompt_uses_configured_duration_and_body_budget(self, generate_mock):
        generate_mock.return_value = _sample_script_json()
        research = _sample_research()

        scriptwriter.write_script(
            research,
            video_type="shorts",
            duration_feedback="Previous narration lasted 128.4 seconds.",
        )

        prompt = generate_mock.call_args.args[0]
        self.assertNotIn("no slow intros", prompt.lower())
        self.assertIn(f"{config.SHORTS_MIN_SECONDS}-{config.SHORTS_MAX_SECONDS}", prompt)
        self.assertIn("122-155 words", prompt)
        self.assertIn("Previous narration lasted 128.4 seconds.", prompt)

    def test_templates_have_no_digits_or_em_dashes(self):
        all_templates = (
            *config.SHORTS_INTRO_TEMPLATES,
            config.SHORTS_INTRO_FALLBACK,
            *config.SHORTS_OUTRO_TEMPLATES,
        )
        for template in all_templates:
            with self.subTest(template=template):
                self.assertIsNone(re.search(r"\d", template))
                self.assertNotIn("\u2014", template)


if __name__ == "__main__":
    unittest.main()
