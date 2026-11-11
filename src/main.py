"""Main execution script for eLearning Quran Hifz Evaluation automation.

Examples:
  ./run.sh --file data/sample.csv --dry-run
  ./run.sh --file data/template.xlsx
  ./run.sh --file data/template.xlsx --only-failed
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import date
from pathlib import Path

import yaml
from dotenv import load_dotenv

from . import loader, rules
from .models import Status

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    ap = argparse.ArgumentParser(description="eLearning Quran Hifz Daily Automation")
    ap.add_argument("--file", required=True, type=Path, help="Path to CSV or Excel file")
    ap.add_argument("--date", default=None, help="Default date (YYYY-MM-DD) if missing in file")
    ap.add_argument("--dry-run", action="store_true", help="Validate and preview actions without opening browser")
    ap.add_argument("--only-failed", action="store_true", help="Only process pending or previously failed rows")
    ap.add_argument("--mark-absent", action="store_true", help="Mark absent students on portal (default skips absent unless evening schedule)")
    args = ap.parse_args()

    cfg_path = ROOT / "config" / "settings.yaml"
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    load_dotenv(ROOT / "config" / ".env")

    records, errors = loader.load(args.file, cfg, default_date=args.date)
    if errors:
        print(f"\n❌ Found {len(errors)} validation issue(s). Please fix the data file:\n")
        for e in errors:
            print("  •", e)
        return 1

    actions = [rules.decide(r) for r in records]
    run_date = args.date or (records[0].date if records else str(date.today()))

    import os
    allow_mark_absent = (
        args.mark_absent
        or os.getenv("MARK_ABSENT", "").lower() in ("1", "true", "yes")
        or os.getenv("GITHUB_EVENT_NAME") == "schedule"
    )

    if not allow_mark_absent:
        print("\nℹ️ Mode: Daytime / Manual Run -> Absent students will be SKIPPED.")
        print("   (Absent students are only marked during the 9:30 PM PKT scheduled run or with --mark-absent)")
    else:
        print("\nℹ️ Mode: Evening Schedule / Finalize -> Absent students WILL be marked on the portal.")

    print(f"\n📋 Preview of {len(actions)} entries for {run_date}:\n")
    print(f"{'ITS':<10} {'Name':<22} {'Status':<10} {'Murajaah':<18} {'Jadeed':<22} {'Notes'}")
    print("-" * 92)
    for a in actions:
        r = a.record
        m_str = ", ".join(f"J{m.juz}:{m.marks}★" for m in r.murajaah) if r.murajaah else "-"
        if r.marhala_pending:
            j_str = "(Marhala pending)"
        elif r.jadeed_surat and r.jadeed_ayah:
            j_str = f"{r.jadeed_surat} A:{r.jadeed_ayah} ({r.jadeed_marks or 8}★)"
        elif r.jadeed_page:
            j_str = f"P:{r.jadeed_page} ({r.jadeed_marks or 8}★)"
        else:
            j_str = "-"
        if not allow_mark_absent and r.status == Status.ABSENT:
            notes_str = "Absent - will skip on portal during daytime run"
        else:
            notes_str = "; ".join(a.notes)
        print(f"{r.its:<10} {r.name[:21]:<22} {r.status.value:<10} {m_str:<18} {j_str:<22} {notes_str}")

    if args.dry_run:
        print("\n✨ Dry run complete. No entries were made in the browser.")
        return 0

    from .bot import Bot

    progress_file = ROOT / "state" / f"progress_{run_date}.json"
    progress_file.parent.mkdir(exist_ok=True)
    progress = json.loads(progress_file.read_text()) if progress_file.exists() else {}

    if args.only_failed:
        actions_to_run = [
            a for a in actions
            if progress.get(a.record.its, {}).get("result", "").upper() not in (
                "DONE", "SKIPPED", "NOT_FOUND_ON_PORTAL", "ALREADY_COMPLETED"
            ) and not progress.get(a.record.its, {}).get("result", "").startswith("DONE")
              and not progress.get(a.record.its, {}).get("result", "").startswith("SKIPPED")
        ]
        print(f"\n🔁 Retrying {len(actions_to_run)} failed/pending student(s)...")
    else:
        actions_to_run = actions

    print(f"\n🚀 Launching browser to process {len(actions_to_run)} student(s)...")

    retries = cfg["run"].get("max_retries_per_student", 2)
    with Bot(cfg) as bot:
        bot.ensure_logged_in_and_on_student_manager()

        for a in actions_to_run:
            its = a.record.its
            name = a.record.name
            print(f"\nProcessing {name} ({its})...")

            # In daytime/manual mode, skip absent students so they aren't marked absent prematurely
            if not allow_mark_absent and a.record.status == Status.ABSENT:
                result = "SKIPPED (Absent - skipped during daytime/manual run)"
                print(f"  Result: {result}")
                progress[its] = {
                    "result": result,
                    "status": a.record.status.value,
                    "screenshot": "",
                }
                progress_file.write_text(json.dumps(progress, indent=2))
                continue

            for attempt in range(retries + 1):
                try:
                    result = bot.enter(a)
                    print(f"  Result: {result}")

                    shot = ""
                    if result == "NOT_FOUND_ON_PORTAL":
                        shot = bot.screenshot(f"{run_date}_{its}_not_found")
                        print("  ⚠️ Student not found on portal list. Logged and skipped.")

                    progress[its] = {
                        "result": result,
                        "status": a.record.status.value,
                        "screenshot": shot,
                    }
                    break
                except Exception as e:
                    print(f"  ⚠️ Attempt {attempt + 1} error: {e}")
                    if attempt == retries:
                        shot = bot.screenshot(f"{run_date}_{its}_fail")
                        progress[its] = {
                            "result": "FAILED",
                            "error": str(e)[:300],
                            "screenshot": shot,
                            "status": a.record.status.value,
                        }
                    # Refresh to clean state
                    try:
                        bot.ensure_logged_in_and_on_student_manager()
                    except Exception:
                        pass

            progress_file.write_text(json.dumps(progress, indent=2))

    # Generate CSV summary report
    report_file = ROOT / "reports" / f"report_{run_date}.csv"
    report_file.parent.mkdir(exist_ok=True)
    with report_file.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["Date", "ITS", "Name", "Status", "Result", "Error", "Screenshot"])
        for r in records:
            p = progress.get(r.its, {})
            writer.writerow([
                run_date, r.its, r.name, r.status.value,
                p.get("result", "PENDING"), p.get("error", ""), p.get("screenshot", "")
            ])

    success_count = sum(
        1 for p in progress.values()
        if p.get("result", "").startswith("DONE") or p.get("result", "").startswith("SKIPPED")
    )
    not_found_count = sum(1 for p in progress.values() if p.get("result") == "NOT_FOUND_ON_PORTAL")
    failed_count = sum(1 for p in progress.values() if p.get("result") == "FAILED")

    print(f"\n📊 Summary: {success_count} completed/skipped, {not_found_count} not found on portal, {failed_count} failed.")
    print(f"📄 Detailed report saved to: {report_file}")
    return 0 if failed_count == 0 else 2


if __name__ == "__main__":
    sys.exit(main())
