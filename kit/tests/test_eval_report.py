"""Tier 0 unit tests for kit/scripts/eval_report.py against real recorded jobs."""

from __future__ import annotations

import os
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

import json
import subprocess
import sys
import unittest
from pathlib import Path

KIT_DIR = Path(__file__).resolve().parent.parent
SCRIPT = KIT_DIR / "scripts" / "eval_report.py"
SAMPLE_JOB = KIT_DIR / "jobs" / "examples_v4_fix3_run1"


class TestEvalReport(unittest.TestCase):
    def test_eval_report_json_output_and_parity(self) -> None:
        if not SAMPLE_JOB.is_dir():
            self.skipTest("Sample job directory absent")
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), str(SAMPLE_JOB), "--json"],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        data = json.loads(proc.stdout)
        self.assertIn("trials", data)
        self.assertEqual(len(data["trials"]), 6)
        self.assertEqual(data["n_trials"], 6)
        self.assertIn("quota_projection", data)
        self.assertIn("atif_valid_count", data)


if __name__ == "__main__":
    unittest.main()
