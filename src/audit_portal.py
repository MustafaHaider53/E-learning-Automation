"""Read-only eLearning Portal Audit & Reconciliation Runner.

SAFE BY DESIGN:
  - NEVER clicks Present, Absent, Uzur, Holiday, Skip, or Submit.
  - Scans ALL Student Manager cards ({its: name, status_titles}) in <1s.
  - Optionally probes each student's arrow read-only to detect card-click Marhala Pending
    (Dues Pending), First-Time Evaluation, No Class, or visible Previous Hifz Entered
    (for students currently sitting on the Jadeed screen).
  - Reconciles against Supabase snapshot and builds the 7-tab Master Excel workbook.

Usage:
  .venv/bin/python -m src.audit_portal --program Mukhayyam
  .venv/bin/python -m src.audit_portal --program Mukhayyam --send-alert --alert-to you@gmail.com
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import yaml
from dotenv import load_dotenv

from . import selectors as S
from . import syllabus
from .bot import Bot
from .build_audit_excel import (
    compute_changes_vs_baseline,
    send_changes_alert_email,
    today_pkt,
    write_master_excel,
    _reconcile,
)
from .fetch_supabase_daily import save_software_roster_snapshot

ROOT = Path(__file__).resolve().parent.parent


def probe_student_readonly(bot: Bot, its: str, card_info: dict) -> dict:
    """Strictly read-only probe of one student card. NEVER submits any form."""
    f = bot.frame
    audit: dict = {"its": its, "teacher_name": "Main"}
    if card_info.get("completed_today"):
        audit["already_completed"] = True
        audit["result"] = "Evaluation already completed today"
        return audit
    if card_info.get("no_class_today"):
        audit["no_class"] = True
        audit["result"] = "No class today"
        return audit

    bot._ensure_on_student_list()
    btn = f.locator(S.STUDENT_BUTTON.format(its=its))
    if btn.count() == 0:
        audit["result"] = "NOT_FOUND_ON_PORTAL"
        return audit

    btn.scroll_into_view_if_needed()
    btn.click()
    bot.page.wait_for_timeout(700)

    # Check SweetAlert modal (iframe or top page)
    for target in (f, bot.page):
        swal = target.locator(S.SWAL_MODAL)
        if swal.count() > 0 and swal.first.is_visible():
            raw_msg = swal.first.inner_text().strip()
            low = raw_msg.lower()
            bot._confirm_swal(force_cleanup=True)
            bot._ensure_on_student_list()
            if "marhala" in low or "ikhtebaar" in low:
                audit.update({
                    "marhala_pending": True,
                    "marhala_stage": "card_click",
                    "portal_message": raw_msg[:200],
                    "result": "SKIPPED (Marhala Ikhtebaar pending)",
                })
                return audit
            if "first time" in low:
                audit["first_time"] = True
                audit["result"] = "First time evaluation"
                return audit
            if "no class" in low or "not scheduled" in low:
                audit["no_class"] = True
                audit["result"] = "No class today"
                return audit
            if "already completed" in low or "already evaluated" in low:
                audit["already_completed"] = True
                audit["result"] = "Evaluation already completed today"
                return audit
            audit["result"] = raw_msg[:150]
            return audit

    # Wait briefly to see which screen opened (NEVER click Present/Submit!)
    for _ in range(8):
        if f.locator(S.SWAL_MODAL).count() > 0 or bot.page.locator(S.SWAL_MODAL).count() > 0:
            raw_msg = bot._confirm_swal(force_cleanup=True)
            bot._ensure_on_student_list()
            if "marhala" in raw_msg.lower() or "ikhtebaar" in raw_msg.lower():
                audit.update({
                    "marhala_pending": True,
                    "marhala_stage": "jadeed_load",
                    "portal_message": raw_msg[:200],
                    "result": "SKIPPED (Marhala Ikhtebaar pending)",
                })
                return audit
            audit["result"] = raw_msg[:150]
            return audit

        if f.locator(S.PREVIOUS_HIFZ_HEADER).count() > 0 and f.locator(S.PREVIOUS_HIFZ_HEADER).last.is_visible():
            # Poll briefly until AJAX populates Surah name (avoid "undefined")
            prev_txt = ""
            for _ in range(6):
                cand = f.locator(S.PREVIOUS_HIFZ_HEADER).last.inner_text().strip()
                if cand and "undefined" not in cand and len(cand) > 20:
                    prev_txt = cand
                    break
                if cand:
                    prev_txt = cand
                bot.page.wait_for_timeout(400)
            parsed = syllabus.parse_web_previous_hifz(prev_txt)
            if parsed:
                audit.update({
                    "web_surah": parsed[0],
                    "web_ayah": parsed[1],
                    "web_raw": prev_txt[:200],
                    "result": f"Read-only Hifz: Surah {parsed[0]}:{parsed[1]}",
                })
            else:
                audit["web_raw"] = prev_txt[:200]
                audit["result"] = "Jadeed screen open (no previous hifz text)"
            bot._ensure_on_student_list()
            return audit

        if f.locator(S.BTN_PRESENT).is_visible():
            if f.locator(S.FIRST_TIME_BANNER).count() > 0 or f.locator("*:has-text('evaluating this student for the first time')").count() > 0:
                audit["first_time"] = True
                audit["result"] = "First time evaluation"
            else:
                audit["result"] = "Attendance not marked yet (will capture Hifz during daily run)"
            bot._ensure_on_student_list()
            return audit

        if f.locator("button#button_murajahSubmit, .juz-selection-container").first.is_visible():
            audit["result"] = "Murajaah screen open (will capture Hifz during daily run)"
            bot._ensure_on_student_list()
            return audit

        bot.page.wait_for_timeout(350)

    bot._ensure_on_student_list()
    audit["result"] = "Matched on portal"
    return audit


def main() -> int:
    ap = argparse.ArgumentParser(description="100% Read-Only eLearning Portal Audit & 7-Tab Excel Generator")
    ap.add_argument("--program", default="Mukhayyam")
    ap.add_argument("--date", default=None)
    ap.add_argument("--teacher-id", default="")
    ap.add_argument("--teacher-name", default="Main")
    ap.add_argument("--roster-only", action="store_true", help="Skip per-card click probes (instant <2s roster diff only)")
    ap.add_argument("--send-alert", action="store_true")
    ap.add_argument("--force-alert", action="store_true")
    ap.add_argument("--alert-to", default="")
    args = ap.parse_args()

    load_dotenv(ROOT / "config" / ".env")
    cfg = yaml.safe_load((ROOT / "config" / "settings.yaml").read_text(encoding="utf-8"))
    run_date = args.date or today_pkt()
    prog_slug = "".join(c for c in args.program if c.isalnum() or c in ("_", "-")) or "Mukhayyam"

    # 1. Fetch fresh Supabase software snapshot
    sw_path = save_software_roster_snapshot(run_date)
    sw_payload = json.loads(sw_path.read_text(encoding="utf-8"))
    sw_its_set = {
        str(s.get("its") or "").split(".")[0].strip()
        for s in sw_payload.get("students", [])
        if str(s.get("its") or "").split(".")[0].strip().isdigit()
    }

    # 2. Scan portal read-only
    audit_payload = {
        "date": run_date,
        "teacher_id": args.teacher_id,
        "teacher_name": args.teacher_name,
        "portal_roster": {},
        "students": {},
    }
    with Bot(cfg, teacher_id=args.teacher_id or None) as bot:
        bot.ensure_logged_in_and_on_student_manager()
        roster = bot.get_portal_roster()
        audit_payload["portal_roster"] = roster
        print(f"[*] Found {len(roster)} student card(s) on eLearning portal.")

        if not args.roster_only:
            matched = [its for its in sorted(roster.keys()) if its in sw_its_set]
            print(f"[*] Read-only probing {len(matched)} matched student(s) (NEVER clicks Present/Submit)...")
            for idx, its in enumerate(matched, start=1):
                try:
                    res = probe_student_readonly(bot, its, roster[its])
                    audit_payload["students"][its] = res
                    if res.get("marhala_pending") or res.get("web_surah") or res.get("first_time"):
                        print(f"  [{idx}/{len(matched)}] {its} ({roster[its].get('name', '')}): {res.get('result')}")
                except Exception as e:
                    print(f"  [{idx}/{len(matched)}] {its} probe warning: {e}")
                    audit_payload["students"][its] = {"its": its, "result": f"Probe skipped: {str(e)[:120]}"}
                    try:
                        bot.ensure_logged_in_and_on_student_manager()
                    except Exception:
                        pass

    suffix = f"_{args.teacher_id}" if args.teacher_id else ""
    audit_path = ROOT / "state" / f"audit_{run_date}{suffix}.json"
    audit_path.write_text(json.dumps(audit_payload, indent=2, ensure_ascii=False), encoding="utf-8")

    # 3. Build 7-tab Master Excel
    rec = _reconcile(sw_payload, [audit_payload])
    out_path = ROOT / "reports" / f"eLearning_Audit_{prog_slug}_{run_date}.xlsx"
    write_master_excel(rec, args.program, run_date, out_path)

    c = rec["counts"]
    print(f"\n📊 Read-Only Audit Complete ({args.program} · {run_date}):")
    print(f"   Software: {c['software_total']} | Portal: {c['portal_total']} | Matched: {c['matched_total']}")
    print(f"   1. eLearning Behind       : {c['behind']}")
    print(f"   2. eLearning Ahead        : {c['ahead']}")
    print(f"   3. Dues / Marhala Pending : {c['dues_pending']}")
    print(f"   4. Portal Only            : {c['portal_only']}")
    print(f"   5. Software Only          : {c['software_only']}")
    print(f"   6. Synced & Other         : {c['synced_other']}")
    print(f"📄 Master Excel saved to: {out_path}")

    baseline_path = ROOT / "state" / f"audit_baseline_{prog_slug.lower()}.json"
    changes = compute_changes_vs_baseline(rec, baseline_path)
    if args.send_alert or args.force_alert:
        if changes["has_changes"] or args.force_alert:
            recipient = (args.alert_to or "mustafahaider523@gmail.com").strip()
            send_changes_alert_email(args.program, run_date, rec, changes, out_path, recipient)
        else:
            print("✅ No changes detected since last baseline — skipping email.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

