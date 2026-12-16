import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import gui


class SettingsSecretTests(unittest.TestCase):
    def test_keys_are_saved_in_environment_not_python_source(self):
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "config.py"
            original = 'GEMINI_API_KEY = ""\nPEXELS_API_KEY = ""\n'
            config_path.write_text(original, encoding="utf-8")
            with patch.object(gui, "ROOT", directory), patch.object(gui.config, "GEMINI_API_KEY", ""), patch.object(gui.config, "PEXELS_API_KEY", ""):
                response = gui.app.test_client().post("/api/save-settings", json={
                    "gemini_key": "example-test-gemini-value",
                    "pexels_key": "example-test-pexels-value",
                })
            self.assertTrue(response.get_json()["ok"])
            self.assertEqual(config_path.read_text(encoding="utf-8"), original)
            env_text = (Path(directory) / ".env").read_text(encoding="utf-8")
            self.assertIn("example-test-gemini-value", env_text)
            self.assertIn("example-test-pexels-value", env_text)


if __name__ == "__main__":
    unittest.main()
