from __future__ import annotations

"""The staleness thresholds have one source, and this test keeps it that way.

Before 2026-11 the numbers existed three times: views_config.md, shared_config.py
and PROCESS_WORKFLOW.md. They had drifted (2/5/10 against 3/7/14), and no test
connected them. These assertions fail as soon as a second copy reappears.
"""

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "assistant_brain" / "scripts"))

from shared_config import DEFAULT_STALE_DAYS, STALE_THRESHOLDS, stale_threshold  # noqa: E402

VIEWS_CONFIG = ROOT / "assistant_brain" / "views_config.md"
WORKFLOWS = ROOT / "assistant_brain" / "workflows"


class ThresholdSourceTests(unittest.TestCase):
    def test_thresholds_are_parsed_from_views_config(self) -> None:
        """The dict must reflect the Markdown table, not a hardcoded literal."""
        text = VIEWS_CONFIG.read_text(encoding="utf-8")
        section = text.split("## Staleness Thresholds", 1)[1].split("## ", 1)[0]
        expected = {
            m.group(1): int(m.group(2))
            for m in re.finditer(r"^\|\s*(P\d)\b[^|]*\|\s*(\d+)\s*days?", section, re.MULTILINE)
        }
        self.assertTrue(expected, "no thresholds parsed from views_config.md")
        self.assertEqual(expected, STALE_THRESHOLDS)

    def test_every_configured_priority_is_present(self) -> None:
        for priority in ("P1", "P2", "P3"):
            self.assertIn(priority, STALE_THRESHOLDS)

    def test_fallback_is_one_of_the_configured_tiers(self) -> None:
        """An unknown priority must not get a number no config file states."""
        self.assertIn(
            DEFAULT_STALE_DAYS,
            set(STALE_THRESHOLDS.values()),
            "the default is outside every configured tier",
        )
        self.assertEqual(DEFAULT_STALE_DAYS, stale_threshold("P9"))
        self.assertEqual(DEFAULT_STALE_DAYS, stale_threshold(None))

    def test_a_configured_priority_beats_the_default(self) -> None:
        for priority, days in STALE_THRESHOLDS.items():
            self.assertEqual(days, stale_threshold(priority))


class NoDuplicateThresholdTests(unittest.TestCase):
    def test_no_workflow_restates_the_threshold_table(self) -> None:
        """A second copy is how the numbers drifted apart before."""
        offenders = []
        for path in sorted(WORKFLOWS.glob("*.md")):
            text = path.read_text(encoding="utf-8")
            # "| P1 | > 2 days |" style rows, in any workflow.
            if re.search(r"^\|\s*P\d\s*\|\s*>\s*\d+\s*days?", text, re.MULTILINE):
                offenders.append(path.name)
        self.assertEqual([], offenders, f"threshold table duplicated in: {offenders}")

    def test_no_script_hardcodes_a_priority_threshold(self) -> None:
        """.get(priority, 10) was neither P1, P2 nor P3 — catch its return."""
        offenders = []
        for path in sorted((ROOT / "assistant_brain" / "scripts").glob("*.py")):
            if path.name == "shared_config.py":
                continue
            for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if re.search(r"STALE_THRESHOLDS\.get\(", line) or re.search(
                    r"stale_threshold\([^)]*\)\s*if", line
                ):
                    continue
                if re.search(r"STALE_THRESHOLDS\s*=", line):
                    offenders.append(f"{path.name}:{lineno}")
        self.assertEqual([], offenders, f"thresholds restated in: {offenders}")


if __name__ == "__main__":
    unittest.main()
