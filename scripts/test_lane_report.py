"""Summarise one pytest lane for CI (WP-30.19).

Reads a JUnit XML file and writes one Markdown table row to the GitHub step
summary. It never prints environment values or credentials.

Usage::

    python scripts/test_lane_report.py --lane D --title "PostgreSQL destructive" \
        --junit reports/lane-d.xml --summary "$GITHUB_STEP_SUMMARY"
"""

from __future__ import annotations

import argparse
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

LANES = {
    "A": "Unit / Pure",
    "B": "SQLite Test Integration",
    "C": "PostgreSQL Read-Only",
    "D": "PostgreSQL Destructive Integration",
}


@dataclass(frozen=True)
class LaneResult:
    lane: str
    title: str
    executed: bool
    passed: int
    failed: int
    errors: int
    skipped: int
    note: str = ""

    @property
    def status(self) -> str:
        if not self.executed:
            return "BLOCKED" if self.note else "NOT RUN"
        if self.failed or self.errors:
            return "FAIL"
        if self.passed == 0:
            return "NOT RUN"
        return "PASS"

    def row(self) -> str:
        note = self.note.replace("|", "/") if self.note else "—"
        return (
            f"| {self.lane} | {self.title} | {self.status} | {self.passed} "
            f"| {self.failed} | {self.errors} | {self.skipped} | {note} |"
        )


def parse_junit(path: Path) -> tuple[int, int, int, int]:
    """Return (passed, failed, errors, skipped) from a JUnit XML file."""
    root = ET.parse(path).getroot()
    cases = root.iter("testcase")
    passed = failed = errors = skipped = 0
    for case in cases:
        if case.find("failure") is not None:
            failed += 1
        elif case.find("error") is not None:
            errors += 1
        elif case.find("skipped") is not None:
            skipped += 1
        else:
            passed += 1
    return passed, failed, errors, skipped


def build_result(
    *,
    lane: str,
    junit: Path | None,
    executed: bool,
    note: str = "",
    title: str | None = None,
) -> LaneResult:
    title = title or LANES.get(lane, lane)
    if not executed or junit is None or not junit.exists():
        return LaneResult(lane, title, False, 0, 0, 0, 0, note or "junit report missing")
    passed, failed, errors, skipped = parse_junit(junit)
    return LaneResult(lane, title, True, passed, failed, errors, skipped, note)


def render(results: list[LaneResult]) -> str:
    lines = [
        "| Lane | Purpose | Status | Passed | Failed | Errors | Skipped | Note |",
        "|---|---|---|---|---|---|---|---|",
    ]
    lines.extend(result.row() for result in results)
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lane", required=True, choices=sorted(LANES))
    parser.add_argument("--title", default=None)
    parser.add_argument("--junit", default=None)
    parser.add_argument("--summary", default=None)
    parser.add_argument("--executed", default="yes", choices=["yes", "no"])
    parser.add_argument("--note", default="")
    args = parser.parse_args(argv)

    result = build_result(
        lane=args.lane,
        junit=Path(args.junit) if args.junit else None,
        executed=args.executed == "yes",
        note=args.note,
        title=args.title,
    )
    print(result.row())
    if args.summary:
        summary_path = Path(args.summary)
        header = ""
        if not summary_path.exists():
            header = "### Test lanes\n\n| Lane | Purpose | Status | Passed | Failed | Errors | Skipped | Note |\n"
            header += "|---|---|---|---|---|---|---|---|\n"
        with summary_path.open("a", encoding="utf-8") as handle:
            handle.write(header + result.row() + "\n")
    return 0 if result.status in {"PASS", "NOT RUN", "BLOCKED"} else 1


if __name__ == "__main__":
    sys.exit(main())
