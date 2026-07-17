"""Opt-in Stage-5 acceptance test using real plc/robot/visual subprocesses."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]


@unittest.skipUnless(
    os.environ.get("HEIGHT_SORT_RUN_E2E") == "1",
    "set HEIGHT_SORT_RUN_E2E=1 to run the full real-process acceptance suite",
)
class Stage5RealProcessTests(unittest.TestCase):
    def test_all_stage5_scenarios(self) -> None:
        with tempfile.TemporaryDirectory(prefix="height-sort-stage5-") as temporary:
            output = Path(temporary)
            completed = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "tools.run_stage5_e2e",
                    "--scenario",
                    "all",
                    "--simulation-speed",
                    "6",
                    "--output",
                    str(output),
                ],
                cwd=PROJECT_ROOT,
                check=False,
                timeout=600,
                text=True,
                encoding="utf-8",
                capture_output=True,
            )
            summary = json.loads(
                (output / "stage5-summary.json").read_text(encoding="utf-8")
            )
            self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
            self.assertEqual(summary["status"], "passed")
            self.assertEqual(summary["passed_count"], 10)
            self.assertEqual(summary["failed_count"], 0)


if __name__ == "__main__":
    unittest.main()
