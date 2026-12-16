import unittest
from unittest.mock import patch, Mock

import config
from agents import generation
from agents.providers import openai_provider


class GenerationTests(unittest.TestCase):
    def test_stage_override_selects_google(self):
        with patch.multiple(config, LLM_PROVIDER="openai", LLM_CONNECTION="codex_cli", RESEARCH_PROVIDER="google", RESEARCH_MODEL="gemini-custom", GOOGLE_CONNECTION="gemini_api"):
            self.assertEqual(generation.resolve("research"), ("google", "gemini_api", "gemini-custom"))

    def test_incompatible_connection_fails(self):
        with patch.multiple(config, LLM_PROVIDER="openai", LLM_CONNECTION="agy", SCRIPT_PROVIDER="inherit"):
            with self.assertRaisesRegex(ValueError, "Invalid connection"):
                generation.resolve("script")

    @patch("agents.providers.openai_provider.subprocess.run")
    @patch("agents.providers.openai_provider.shutil.which", return_value="codex")
    def test_codex_uses_selected_model_and_search(self, find, run):
        run.return_value = Mock(returncode=0, stdout="answer", stderr="")
        self.assertEqual(openai_provider.generate_text("prompt", "gpt-test", True), "answer")
        cmd = run.call_args.args[0]
        self.assertIn("--search", cmd)
        self.assertIn("gpt-test", cmd)
        self.assertNotIn("OPENAI_API_KEY", run.call_args.kwargs["env"])

    @patch("agents.providers.openai_provider.generate_image_via_codex", return_value="codex_cli")
    def test_image_uses_codex_when_key_missing(self, fallback):
        with patch.object(config, "OPENAI_API_KEY", ""):
            self.assertEqual(openai_provider.generate_image("prompt", "image.png", "test", (1080, 1920)), "codex_cli")
            fallback.assert_called_once_with("prompt", "image.png", (1080, 1920))

    @patch("agents.providers.openai_provider.generate_image_via_codex", return_value="codex_cli")
    @patch("agents.providers.openai_provider.requests.post")
    def test_image_uses_codex_when_api_unauthorized(self, post, fallback):
        post.return_value.status_code = 401
        with patch.object(config, "OPENAI_API_KEY", "test"):
            self.assertEqual(openai_provider.generate_image("prompt", "image.png", "test", (1080, 1920)), "codex_cli")
        fallback.assert_called_once_with("prompt", "image.png", (1080, 1920))

    @patch("agents.providers.google_provider.generate_text", return_value="google result")
    def test_research_routes_to_google(self, generate):
        with patch.multiple(config, LLM_PROVIDER="openai", LLM_CONNECTION="codex_cli", RESEARCH_PROVIDER="google", RESEARCH_MODEL="gemini-custom", GOOGLE_CONNECTION="agy"):
            self.assertEqual(generation.generate("prompt", stage="research", use_search=True), "google result")
            generate.assert_called_once_with("prompt", "gemini-custom", True, "agy")

    def test_invalid_provider_rejected(self):
        with patch.multiple(config, LLM_PROVIDER="other", SCRIPT_PROVIDER="inherit"):
            with self.assertRaisesRegex(ValueError, "Provider must"):
                generation.resolve("script")


if __name__ == "__main__":
    unittest.main()
