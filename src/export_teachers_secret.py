"""Export active teachers from config/teachers.csv into GitHub Actions TEACHERS_JSON secret format.

Usage:
  .venv/bin/python -m src.export_teachers_secret --program After-School --out config/teachers_after_school_secret.json
  .venv/bin/python -m src.export_teachers_secret --all --out config/teachers_all_secret.json
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    ap = argparse.ArgumentParser(description="Convert config/teachers.csv to GitHub Secret JSON")
    ap.add_argument("--csv", type=Path, default=ROOT / "config" / "teachers.csv")
    ap.add_argument("--program", default="", help="Optional substring filter on program column (e.g. 'After-School')")
    ap.add_argument("--all", action="store_true", help="Include all active teachers regardless of program")
    ap.add_argument("--out", type=Path, default=None, help="Write JSON to file (gitignored under config/teachers*.json)")
    args = ap.parse_args()

    if not args.csv.exists():
        print(f"[ERROR] Teachers CSV not found: {args.csv}")
        return 1

    prog_filter = "" if args.all else args.program.strip().lower()
    rows = []
    with args.csv.open(encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if (r.get("active") or "yes").strip().lower() not in ("yes", "y", "true", "1", ""):
                continue
            uname = (r.get("username") or "").strip()
            pwd = (r.get("password") or "").strip()
            if not uname or not pwd:
                continue
            prog = (r.get("program") or "").strip()
            if prog_filter and prog_filter not in prog.lower():
                continue
            rows.append({
                "id": (r.get("teacher_id") or r.get("its") or uname).strip(),
                "name": (r.get("teacher_name") or r.get("teacher_id") or uname).strip(),
                "its": (r.get("its") or "").strip(),
                "program": prog,
                "username": uname,
                "password": pwd,
            })

    payload = json.dumps(rows, indent=2, ensure_ascii=False)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(payload + "\n", encoding="utf-8")
        print(f"[OK] Exported {len(rows)} active teacher(s) to {args.out}")
    else:
        print(payload)
    return 0


if __name__ == "__main__":
    sys.exit(main())
