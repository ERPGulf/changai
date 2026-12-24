"""Run from anywhere: python -m unittest discover -s docs/knowledge-packs/tools/tests"""
import subprocess
import sys
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
CHECKER = TESTS.parent / "check_pack.py"
MESSAGE = "  PROBLEM: metric '{}': fixed_filters custom_zatca_status uses '{}', which is not listed in status values"


class StatusFilterCheck(unittest.TestCase):
    def test_unlisted_status_values_are_reported(self):
        # cwd=TESTS so the checker reads tests/fixtures/ as the app's fields
        result = subprocess.run(
            [sys.executable, str(CHECKER), "broken_status_filter_sample.yaml"],
            cwd=TESTS, capture_output=True, text=True,
        )
        problems = [line for line in result.stdout.splitlines() if "PROBLEM:" in line]
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(problems, [
            MESSAGE.format("Bad Equals", "Cleared"),
            MESSAGE.format("Bad Not Equals", "Cleard"),
            MESSAGE.format("Bad In", "Reported"),
            MESSAGE.format("Bad Not In", "Not submitted"),
        ])


if __name__ == "__main__":
    unittest.main()
