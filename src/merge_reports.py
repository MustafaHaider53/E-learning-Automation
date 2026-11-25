"""Consolidate per-teacher CSV evaluation reports into a single master report.

Cross-references against the fetched master Excel file to flag any students
whose ITS was not found on ANY teacher's portal roster.
"""
from __future__ import annotations

import argparse
import csv
import os
from collections import Counter
from pathlib import Path
import openpyxl


def load_master_students(excel_path: Path) -> list[dict[str, str]]:
    if not excel_path.exists():
        return []
    wb = openpyxl.load_workbook(excel_path, data_only=True)
    ws = wb["Daily Evaluation"] if "Daily Evaluation" in wb.sheetnames else wb.active
    it = ws.iter_rows(values_only=True)
    header = [str(h or "").strip().lower() for h in next(it)]
    rows = []
    for vals in it:
        if all(v in (None, "") for v in vals):
            continue
        row = {h: ("" if v is None else str(v).strip()) for h, v in zip(header, vals) if h}
        its = row.get("its", "").split(".")[0].strip()
        if its:
            rows.append({
                "date": row.get("date", ""),
                "its": its,
                "name": row.get("name", ""),
                "status": row.get("status", "present"),
            })
    return rows


def main() -> int:
    ap = argparse.ArgumentParser(description="Merge per-teacher evaluation reports into a master CSV")
    ap.add_argument("--input-dir", required=True, type=Path, help="Directory containing per-teacher report_*.csv files")
    ap.add_argument("--master-excel", required=True, type=Path, help="Path to Daily_Evaluation Excel")
    ap.add_argument("--output", required=True, type=Path, help="Output path for consolidated master CSV")
    ap.add_argument("--title", default="Daily Evaluation Master Summary", help="Summary header title")
    args = ap.parse_args()

    csv_files = sorted(args.input_dir.rglob("report_*.csv"))
    merged_rows: list[dict[str, str]] = []
    seen_its: set[str] = set()
    teacher_stats: dict[str, Counter] = {}

    for csv_path in csv_files:
        with csv_path.open(newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            for row in reader:
                its = (row.get("ITS") or "").strip()
                teacher = (row.get("Teacher") or csv_path.stem).strip()
                result = (row.get("Result") or "PENDING").strip()
                merged_rows.append({
                    "Date": (row.get("Date") or "").strip(),
                    "Teacher": teacher,
                    "ITS": its,
                    "Name": (row.get("Name") or "").strip(),
                    "Status": (row.get("Status") or "").strip(),
                    "Result": result,
                    "Error": (row.get("Error") or "").strip(),
                    "Screenshot": (row.get("Screenshot") or "").strip(),
                })
                if its:
                    seen_its.add(its)
                bucket = teacher_stats.setdefault(teacher, Counter())
                if result.startswith("DONE"):
                    bucket["done"] += 1
                elif result.startswith("SKIPPED"):
                    bucket["skipped"] += 1
                elif result == "FAILED":
                    bucket["failed"] += 1
                else:
                    bucket["other"] += 1

    # Flag any Supabase students not found on ANY teacher's portal
    master_students = load_master_students(args.master_excel)
    unmapped_count = 0
    for st in master_students:
        if st["its"] not in seen_its:
            unmapped_count += 1
            merged_rows.append({
                "Date": st["date"],
                "Teacher": "-",
                "ITS": st["its"],
                "Name": st["name"],
                "Status": st["status"],
                "Result": "NOT_FOUND_ON_ANY_PORTAL",
                "Error": "ITS not present in any configured teacher's portal roster",
                "Screenshot": "",
            })

    args.output.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = ["Date", "Teacher", "ITS", "Name", "Status", "Result", "Error", "Screenshot"]
    with args.output.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(merged_rows)

    total_done = sum(c["done"] for c in teacher_stats.values())
    total_skipped = sum(c["skipped"] for c in teacher_stats.values())
    total_failed = sum(c["failed"] for c in teacher_stats.values())

    lines = [
        f"## {args.title}",
        "",
        f"- **Master Supabase Students (with ITS)**: {len(master_students)}",
        f"- **Teachers Processed**: {len(teacher_stats)}",
        f"- **Done**: {total_done} | **Skipped**: {total_skipped} | **Failed**: {total_failed} | **Not Found on Any Portal**: {unmapped_count}",
        "",
        "| Teacher | Done | Skipped | Failed |",
        "| :--- | :---: | :---: | :---: |",
    ]
    for t_name, c in sorted(teacher_stats.items()):
        lines.append(f"| {t_name} | {c['done']} | {c['skipped']} | {c['failed']} |")

    summary_md = "\n".join(lines) + "\n"
    print(summary_md)
    print(f"📄 Consolidated report saved to: {args.output}")

    gh_summary = os.getenv("GITHUB_STEP_SUMMARY")
    if gh_summary:
        with open(gh_summary, "a", encoding="utf-8") as sf:
            sf.write(summary_md)

    return 0 if total_failed == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())

