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
import os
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
    ap.add_argument("--teacher-id", default="", help="Optional teacher identifier to namespace auth, progress, and report files")
    ap.add_argument("--teacher-name", default="", help="Optional teacher display name for reports")
    ap.add_argument(
        "--filter-by-portal-roster",
        action="store_true",
        help="Scan this teacher's Student Manager cards in 200ms and only evaluate matching ITS records",
    )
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

    teacher_id = (args.teacher_id or "").strip()
    teacher_label = (args.teacher_name or teacher_id or "").strip()
    suffix = f"_{teacher_id}" if teacher_id else ""

    progress_file = ROOT / "state" / f"progress_{run_date}{suffix}.json"
    progress_file.parent.mkdir(exist_ok=True)
    progress = json.loads(progress_file.read_text()) if progress_file.exists() else {}

    audit_file = ROOT / "state" / f"audit_{run_date}{suffix}.json"
    audit_data = (
        json.loads(audit_file.read_text())
        if audit_file.exists()
        else {"date": run_date, "teacher_id": teacher_id, "teacher_name": teacher_label or "Main", "portal_roster": {}, "students": {}}
    )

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

    print(f"\n🚀 Launching browser{f' for teacher [{teacher_label}]' if teacher_label else ''}...")

    retries = cfg["run"].get("max_retries_per_student", 2)
    matched_its: set[str] | None = None

    with Bot(cfg, teacher_id=teacher_id or None) as bot:
        try:
            bot.ensure_logged_in_and_on_student_manager()
            audit_data["login_status"] = "OK"
            audit_data["login_error"] = ""
        except Exception as login_exc:
            err_msg = str(login_exc)[:350]
            print(f"❌ Portal login failed{f' for [{teacher_label}]' if teacher_label else ''}: {err_msg}")
            audit_data["login_status"] = "LOGIN_ERROR"
            audit_data["login_error"] = err_msg
            audit_data["username"] = os.environ.get("SITE_USERNAME", "").strip()
            audit_file.write_text(json.dumps(audit_data, indent=2, ensure_ascii=False))
            report_file = ROOT / "reports" / f"report_{run_date}{suffix}.csv"
            report_file.parent.mkdir(exist_ok=True)
            with report_file.open("w", newline="", encoding="utf-8") as f:
                writer = csv.writer(f)
                writer.writerow(["Date", "Teacher", "ITS", "Name", "Status", "Result", "Error", "Screenshot"])
                writer.writerow([run_date, teacher_label or "Main", "-", teacher_label or "Main", "error", "LOGIN_ERROR", err_msg, ""])
            return 2

        portal_roster = bot.get_portal_roster()
        audit_data["portal_roster"] = portal_roster
        audit_file.write_text(json.dumps(audit_data, indent=2, ensure_ascii=False))

        if args.filter_by_portal_roster:
            portal_roster_its = set(portal_roster.keys())
            before_count = len(actions_to_run)
            actions_to_run = [a for a in actions_to_run if a.record.its in portal_roster_its]
            matched_its = {a.record.its for a in actions_to_run}
            print(
                f"🔍 Portal Roster Auto-Discovery{f' ({teacher_label})' if teacher_label else ''}: "
                f"found {len(portal_roster_its)} student card(s) on portal; "
                f"matched {len(actions_to_run)} of {before_count} Supabase record(s)."
            )
            if not actions_to_run:
                print("ℹ️ No matching Supabase students on this teacher's portal today. Exiting cleanly.")

        for a in actions_to_run:
            its = a.record.its
            name = a.record.name
            print(f"\nProcessing {name} ({its})...")

            for attempt in range(retries + 1):
                try:
                    result = bot.enter(a)
                    print(f"  Result: {result}")

                    shot = ""
                    if result == "NOT_FOUND_ON_PORTAL":
                        shot = bot.screenshot(f"{run_date}{suffix}_{its}_not_found")
                        print("  ⚠️ Student not found on portal list. Logged and skipped.")

                    progress[its] = {
                        "result": result,
                        "status": a.record.status.value,
                        "screenshot": shot,
                    }
                    audit_entry = dict(bot.last_audit or {})
                    audit_entry["result"] = result
                    if "marhala" in result.lower() or "ikhtebaar" in result.lower():
                        audit_entry["marhala_pending"] = True
                    audit_data["students"][its] = audit_entry
                    break
                except Exception as e:
                    print(f"  ⚠️ Attempt {attempt + 1} error: {e}")
                    if attempt == retries:
                        shot = bot.screenshot(f"{run_date}{suffix}_{its}_fail")
                        progress[its] = {
                            "result": "FAILED",
                            "error": str(e)[:300],
                            "screenshot": shot,
                            "status": a.record.status.value,
                        }
                        audit_data["students"][its] = {
                            **dict(bot.last_audit or {}),
                            "result": "FAILED",
                            "error": str(e)[:300],
                        }
                    # Refresh to clean state
                    try:
                        bot.ensure_logged_in_and_on_student_manager()
                    except Exception:
                        pass

            progress_file.write_text(json.dumps(progress, indent=2))
            audit_file.write_text(json.dumps(audit_data, indent=2, ensure_ascii=False))

    # Generate CSV summary report
    report_file = ROOT / "reports" / f"report_{run_date}{suffix}.csv"
    report_file.parent.mkdir(exist_ok=True)
    report_records = [r for r in records if matched_its is None or r.its in matched_its]
    with report_file.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        if teacher_id:
            writer.writerow(["Date", "Teacher", "ITS", "Name", "Status", "Result", "Error", "Screenshot"])
            for r in report_records:
                p = progress.get(r.its, {})
                writer.writerow([
                    run_date, teacher_label, r.its, r.name, r.status.value,
                    p.get("result", "PENDING"), p.get("error", ""), p.get("screenshot", "")
                ])
        else:
            writer.writerow(["Date", "ITS", "Name", "Status", "Result", "Error", "Screenshot"])
            for r in report_records:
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

    print(f"\n📊 Summary{f' [{teacher_label}]' if teacher_label else ''}: {success_count} completed/skipped, {not_found_count} not found on portal, {failed_count} failed.")
    print(f"📄 Detailed report saved to: {report_file}")
    return 0 if failed_count == 0 else 2


if __name__ == "__main__":
    sys.exit(main())
