#!/usr/bin/env python3
"""Validate a storyboard.json and optionally write qa-report.json."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from project import read_json, validate, write_json


def main() -> int:
    if len(sys.argv) < 2:
        print("Usage: python validate_story.py <storyboard.json> [--write-report]", file=sys.stderr)
        return 1
    path = Path(sys.argv[1]).resolve()
    report = validate(read_json(path, {}) or {})
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if "--write-report" in sys.argv[2:]:
        write_json(path.parent / "qa-report.json", report)
    return 0 if report["valid"] else 1


if __name__ == "__main__":
    sys.exit(main())
