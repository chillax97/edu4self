import os
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


class SettingsGeneratedTest(unittest.TestCase):
    def test_generated_settings_match_the_table(self):
        result = subprocess.run(
            [sys.executable, os.path.join(ROOT, "tools", "gen_settings.py"), "--check"],
            cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0,
                         "Generated settings are stale; run python3 tools/gen_settings.py\n"
                         + result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
