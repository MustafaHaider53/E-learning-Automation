"""Build a styled Multi-Sheet eLearning Reconciliation Excel Workbook and optional
'Changes-Only' Alert Email (supports both single-teacher Mukhayyam and multi-teacher
Inter-School / After-School / Atfaal runs).

Sheets generated:
  0. Summary                  — KPI counts across all categories
  1. 1_Elearning_Behind       — Portal Previous Hifz is behind our software
  2. 2_Elearning_Ahead        — Portal Previous Hifz is ahead of our software
  3. 3_Dues_Marhala_Pending   — Portal shows Marhala Ikhtebaar pending (treated as Dues Pending)
  4. 4_Portal_Only            — Present on eLearning portal, missing from our software
  5. 5_Software_Only          — Present in our software, missing from eLearning portal
  6. 6_Synced_&_Other         — Synced / Already Completed / First Time / No Class / Failed
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import smtplib
import sys
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path
from typing import Any

import openpyxl
from dotenv import load_dotenv
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from . import surahs, syllabus

ROOT = Path(__file__).resolve().parent.parent

try:
    from zoneinfo import ZoneInfo
    PKT_TZ = ZoneInfo("Asia/Karachi")
except Exception:
    PKT_TZ = timezone(timedelta(hours=5))


def today_pkt() -> str:
    return datetime.now(PKT_TZ).strftime("%Y-%m-%d")


def _fmt_surah(s_num_or_name: Any, ayah: Any, page: Any = None, dt: str = "") -> str:
    if not s_num_or_name:
        return "—"
    s_res = surahs.resolve(s_num_or_name)
    s_lbl = s_res[1] if s_res else str(s_num_or_name)
    parts = [s_lbl]
    if ayah:
        parts.append(f"A:{ayah}")
    if page:
        parts.append(f"P:{page}")
    out = " · ".join(parts)
    if dt:
        out += f" ({dt})"
    return out


def _clean_its(raw: Any) -> str:
    return str(raw or "").split(".")[0].strip()


def _reconcile(
    software_payload: dict[str, Any],
    teacher_audits: list[dict[str, Any]],
) -> dict[str, Any]:
    """Combine software roster snapshot + 1..N teacher portal audit JSONs into 6 clean buckets."""
    sw_students = software_payload.get("students") or []
    sw_by_its: dict[str, dict[str, Any]] = {}
    sw_missing_its: list[dict[str, Any]] = []
    for st in sw_students:
        its = _clean_its(st.get("its"))
        if its.isdigit() and len(its) == 8:
            sw_by_its[its] = st
        else:
            sw_missing_its.append(st)

    # Merge portal rosters across all teacher accounts (track which teacher holds each ITS + login errors)
    portal_by_its: dict[str, dict[str, Any]] = {}
    audit_by_its: dict[str, dict[str, Any]] = {}
    login_errors: list[dict[str, Any]] = []
    for ta in teacher_audits:
        t_name = str(ta.get("teacher_name") or ta.get("teacher_id") or "Main").strip()
        if ta.get("login_status") == "LOGIN_ERROR" or ta.get("login_error"):
            login_errors.append({
                "teacher_id": str(ta.get("teacher_id") or "").strip(),
                "teacher_name": t_name,
                "username": str(ta.get("username") or "").strip(),
                "error": str(ta.get("login_error") or "Login failed").strip(),
            })
        for raw_its, card in (ta.get("portal_roster") or {}).items():
            its = _clean_its(raw_its)
            if not its:
                continue
            card_dict = card if isinstance(card, dict) else {"name": str(card or "")}
            if its not in portal_by_its:
                portal_by_its[its] = {
                    "its": its,
                    "portal_name": str(card_dict.get("name") or "").strip(),
                    "teachers": [t_name],
                    "completed_today": bool(card_dict.get("completed_today")),
                    "no_class_today": bool(card_dict.get("no_class_today")),
                }
            else:
                if t_name not in portal_by_its[its]["teachers"]:
                    portal_by_its[its]["teachers"].append(t_name)
                if not portal_by_its[its]["portal_name"] and card_dict.get("name"):
                    portal_by_its[its]["portal_name"] = str(card_dict.get("name")).strip()

        for raw_its, st_aud in (ta.get("students") or {}).items():
            its = _clean_its(raw_its)
            if not its:
                continue
            merged = dict(st_aud or {})
            merged.setdefault("teacher_name", t_name)
            # Prefer an audit entry that has actual position or marhala info over a generic skip
            prev = audit_by_its.get(its)
            if not prev or merged.get("web_surah") or merged.get("marhala_pending"):
                audit_by_its[its] = merged

    behind: list[dict[str, Any]] = []
    ahead: list[dict[str, Any]] = []
    dues_pending: list[dict[str, Any]] = []
    portal_only: list[dict[str, Any]] = []
    software_only: list[dict[str, Any]] = []
    synced_other: list[dict[str, Any]] = []

    # 1. Tab 4: Portal Only (ITS on eLearning, not in Main Supabase)
    for its, p_info in sorted(portal_by_its.items()):
        if its not in sw_by_its:
            portal_only.append({
                "its": its,
                "portal_name": p_info["portal_name"] or "(Name not visible on card)",
                "teacher": ", ".join(p_info["teachers"]),
                "action": "Add student to our software or verify ITS mismatch",
            })

    # 2. Tab 5: Software Only (in Supabase, missing from ALL portal teacher rosters)
    for its, st in sorted(sw_by_its.items(), key=lambda kv: kv[1].get("name", "")):
        if its not in portal_by_its:
            lj = st.get("latest_jadeed") or {}
            software_only.append({
                "its": its,
                "name": st.get("name", ""),
                "class_name": st.get("class_name", ""),
                "email": st.get("email", ""),
                "software_latest": _fmt_surah(lj.get("surah_number") or lj.get("surah_name"), lj.get("ayah_number"), lj.get("page_number"), lj.get("activity_date", "")),
                "action": "Add student to eLearning portal or verify ITS",
            })
    for st in sorted(sw_missing_its, key=lambda x: x.get("name", "")):
        lj = st.get("latest_jadeed") or {}
        software_only.append({
            "its": st.get("its") or "MISSING ITS",
            "name": st.get("name", ""),
            "class_name": st.get("class_name", ""),
            "email": st.get("email", ""),
            "software_latest": _fmt_surah(lj.get("surah_number") or lj.get("surah_name"), lj.get("ayah_number"), lj.get("page_number"), lj.get("activity_date", "")),
            "action": "Invalid / Missing 8-digit ITS in software",
        })

    # 3. Matched students (present in BOTH Software & eLearning Portal)
    matched_its = sorted(set(sw_by_its.keys()) & set(portal_by_its.keys()), key=lambda k: sw_by_its[k].get("name", ""))
    for its in matched_its:
        st = sw_by_its[its]
        p_info = portal_by_its[its]
        aud = audit_by_its.get(its) or {}
        t_lbl = aud.get("teacher_name") or ", ".join(p_info["teachers"])
        lj = st.get("latest_jadeed") or {}
        nizam = st.get("nizam") or "new"
        sw_surah = lj.get("surah_number") or lj.get("surah_name")
        sw_ayah = lj.get("ayah_number")
        sw_latest_str = _fmt_surah(sw_surah, sw_ayah, lj.get("page_number"), lj.get("activity_date", ""))

        web_surah = aud.get("web_surah")
        web_ayah = aud.get("web_ayah")
        web_latest_str = _fmt_surah(web_surah, web_ayah) if web_surah else (aud.get("web_raw") or "—")
        result_str = str(aud.get("result") or "")

        # Priority 1: Marhala Pending -> Dues Pending (Tab 3)
        if aud.get("marhala_pending") or "marhala" in result_str.lower() or "ikhtebaar" in result_str.lower():
            dues_pending.append({
                "its": its,
                "name": st.get("name", ""),
                "class_name": st.get("class_name", ""),
                "teacher": t_lbl,
                "email": st.get("email", ""),
                "software_latest": sw_latest_str,
                "portal_message": aud.get("portal_message") or result_str or "Marhala Ikhtebaar pending",
                "stage": aud.get("marhala_stage") or "portal",
                "status": "Dues / Marhala Pending",
            })
            continue

        # Priority 2: We have BOTH portal Previous Hifz & software latest Jadeed -> compare with student's Nizam!
        if web_surah and web_ayah and sw_surah and sw_ayah:
            try:
                cmp_val = syllabus.compare_progress(web_surah, web_ayah, sw_surah, sw_ayah, nizam=nizam)
                pg_gap = syllabus.approx_page_gap(web_surah, web_ayah, sw_surah, sw_ayah, nizam=nizam)
            except Exception:
                cmp_val = int(aud.get("cmp") or 0)
                pg_gap = 0.0

            if cmp_val < 0:
                behind.append({
                    "its": its,
                    "name": st.get("name", ""),
                    "class_name": st.get("class_name", ""),
                    "teacher": t_lbl,
                    "nizam": nizam.upper(),
                    "software_latest": sw_latest_str,
                    "portal_latest": web_latest_str,
                    "ayah_gap": abs(cmp_val),
                    "page_gap": f"~{abs(pg_gap):.1f}p behind",
                    "result": result_str or "Pending sync",
                })
                continue
            if cmp_val > 0:
                ahead.append({
                    "its": its,
                    "name": st.get("name", ""),
                    "class_name": st.get("class_name", ""),
                    "teacher": t_lbl,
                    "nizam": nizam.upper(),
                    "software_latest": sw_latest_str,
                    "portal_latest": web_latest_str,
                    "ayah_gap": abs(cmp_val),
                    "page_gap": f"~{abs(pg_gap):.1f}p ahead",
                    "action": "eLearning is ahead — verify if teacher missed logging in software",
                })
                continue

            synced_other.append({
                "its": its,
                "name": st.get("name", ""),
                "class_name": st.get("class_name", ""),
                "teacher": t_lbl,
                "category": "Synced (Exact Match)",
                "software_latest": sw_latest_str,
                "portal_latest": web_latest_str,
                "notes": result_str or "Portal matches software",
            })
            continue

        # Priority 3: Other matched states (First Time, Already Completed Today, No Class, Failed, No Software Jadeed)
        if result_str == "FAILED":
            cat = "Failed"
        elif aud.get("first_time") or "first time" in result_str.lower():
            cat = "First-Time Evaluation"
        elif aud.get("already_completed") or p_info.get("completed_today") or "already completed" in result_str.lower():
            cat = "Already Completed Today"
        elif aud.get("no_class") or p_info.get("no_class_today") or "no class" in result_str.lower():
            cat = "No Class Today"
        elif not sw_surah:
            cat = "No Jadeed in Software Yet"
        else:
            cat = "Matched (Not Audited Yet)"

        synced_other.append({
            "its": its,
            "name": st.get("name", ""),
            "class_name": st.get("class_name", ""),
            "teacher": t_lbl,
            "category": cat,
            "software_latest": sw_latest_str,
            "portal_latest": web_latest_str,
            "notes": aud.get("error") or result_str or "—",
        })

    return {
        "counts": {
            "software_total": len(sw_students),
            "portal_total": len(portal_by_its),
            "matched_total": len(matched_its),
            "behind": len(behind),
            "ahead": len(ahead),
            "dues_pending": len(dues_pending),
            "portal_only": len(portal_only),
            "software_only": len(software_only),
            "synced_other": len(synced_other),
            "login_errors": len(login_errors),
        },
        "behind": behind,
        "ahead": ahead,
        "dues_pending": dues_pending,
        "portal_only": portal_only,
        "software_only": software_only,
        "synced_other": synced_other,
        "login_errors": login_errors,
    }


def _style_sheet(ws, headers: list[str], rows: list[list[Any]], header_hex: str, tab_hex: str) -> None:
    ws.sheet_properties.tabColor = tab_hex
    header_fill = PatternFill(start_color=header_hex, end_color=header_hex, fill_type="solid")
    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    body_font = Font(name="Calibri", size=10.5, color="1E293B")
    zebra_fill = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")
    thin = Side(border_style="thin", color="E2E8F0")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    ws.append(headers)
    ws.row_dimensions[1].height = 24
    for col_idx in range(1, len(headers) + 1):
        c = ws.cell(row=1, column=col_idx)
        c.fill = header_fill
        c.font = header_font
        c.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
        c.border = border

    for r_idx, row in enumerate(rows, start=2):
        ws.append(["" if v is None else v for v in row])
        ws.row_dimensions[r_idx].height = 20
        for col_idx in range(1, len(headers) + 1):
            c = ws.cell(row=r_idx, column=col_idx)
            c.font = body_font
            c.alignment = Alignment(horizontal="left", vertical="center", wrap_text=False)
            c.border = border
            if r_idx % 2 == 1:
                c.fill = zebra_fill

    ws.freeze_panes = "A2"
    if rows:
        ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{len(rows) + 1}"

    # Auto-fit columns cleanly
    for col_idx in range(1, len(headers) + 1):
        max_len = len(str(headers[col_idx - 1]))
        for r_idx in range(2, len(rows) + 2):
            val = str(ws.cell(row=r_idx, column=col_idx).value or "")
            if len(val) > max_len:
                max_len = len(val)
        ws.column_dimensions[get_column_letter(col_idx)].width = min(46, max(12, max_len + 3))


def write_master_excel(rec: dict[str, Any], program: str, run_date: str, out_path: Path) -> Path:
    wb = openpyxl.Workbook()
    c = rec["counts"]

    # Tab 0: Summary Dashboard
    ws_sum = wb.active
    ws_sum.title = "Summary"
    summary_rows = [
        ["Program", program, f"Generated on {run_date} (PKT)"],
        ["Total Software Students (Supabase)", c["software_total"], "Excludes test_student"],
        ["Total Portal Student Cards (eLearning)", c["portal_total"], "Combined across active teacher account(s)"],
        ["Matched Students (Both Systems)", c["matched_total"], "Matched by 8-digit ITS"],
        ["", "", ""],
        ["1. eLearning BEHIND Software", c["behind"], "Automation advances these students forward"],
        ["2. eLearning AHEAD of Software", c["ahead"], "Automation skips Jadeed — verify if teacher missed logging in app"],
        ["3. Dues / Marhala Pending", c["dues_pending"], "Portal blocked by Marhala Ikhtebaar — follow up as Dues Pending"],
        ["4. Present on eLearning ONLY", c["portal_only"], "Exists on portal but missing from our software"],
        ["5. Present in Software ONLY", c["software_only"], "Exists in software but no card on eLearning portal"],
        ["6. Synced & Other Matched", c["synced_other"], "Exact match, Already Completed, First-Time, No Class, or No Jadeed yet"],
        ["7. Teacher Login Errors", c.get("login_errors", 0), "Teacher account(s) that failed to sign in to eLearning — check password"],
    ]
    _style_sheet(ws_sum, ["Metric / Category", "Count", "Action / Meaning"], summary_rows, "0E6B50", "0E6B50")

    # Tab 1: 1_Elearning_Behind
    _style_sheet(
        wb.create_sheet("1_Elearning_Behind"),
        ["ITS", "Student Name", "Class", "Portal Teacher", "Nizam", "Software Latest", "eLearning Latest", "Gap (Ayahs)", "Approx Pages Behind", "Status / Result"],
        [
            [r["its"], r["name"], r["class_name"], r["teacher"], r["nizam"], r["software_latest"], r["portal_latest"], r["ayah_gap"], r["page_gap"], r["result"]]
            for r in rec["behind"]
        ],
        "0F766E",
        "14B8A6",
    )

    # Tab 2: 2_Elearning_Ahead
    _style_sheet(
        wb.create_sheet("2_Elearning_Ahead"),
        ["ITS", "Student Name", "Class", "Portal Teacher", "Nizam", "Software Latest", "eLearning Latest", "Gap (Ayahs)", "Approx Pages Ahead", "Action Needed"],
        [
            [r["its"], r["name"], r["class_name"], r["teacher"], r["nizam"], r["software_latest"], r["portal_latest"], r["ayah_gap"], r["page_gap"], r["action"]]
            for r in rec["ahead"]
        ],
        "B45309",
        "F59E0B",
    )

    # Tab 3: 3_Dues_Marhala_Pending
    _style_sheet(
        wb.create_sheet("3_Dues_Marhala_Pending"),
        ["ITS", "Student Name", "Class", "Portal Teacher", "Parent Email", "Software Latest", "Portal Message", "Stage Detected", "Follow-Up Status"],
        [
            [r["its"], r["name"], r["class_name"], r["teacher"], r["email"], r["software_latest"], r["portal_message"], r["stage"], r["status"]]
            for r in rec["dues_pending"]
        ],
        "B91C1C",
        "EF4444",
    )

    # Tab 4: 4_Portal_Only
    _style_sheet(
        wb.create_sheet("4_Portal_Only"),
        ["ITS", "Portal Student Name", "Portal Teacher", "Action Needed"],
        [[r["its"], r["portal_name"], r["teacher"], r["action"]] for r in rec["portal_only"]],
        "6D28D9",
        "8B5CF6",
    )

    # Tab 5: 5_Software_Only
    _style_sheet(
        wb.create_sheet("5_Software_Only"),
        ["ITS", "Student Name", "Class", "Parent Email", "Software Latest", "Action Needed"],
        [[r["its"], r["name"], r["class_name"], r["email"], r["software_latest"], r["action"]] for r in rec["software_only"]],
        "475569",
        "64748B",
    )

    # Tab 6: 6_Synced_&_Other
    _style_sheet(
        wb.create_sheet("6_Synced_&_Other"),
        ["ITS", "Student Name", "Class", "Portal Teacher", "Category", "Software Latest", "eLearning Latest", "Notes"],
        [
            [r["its"], r["name"], r["class_name"], r["teacher"], r["category"], r["software_latest"], r["portal_latest"], r["notes"]]
            for r in rec["synced_other"]
        ],
        "1D4ED8",
        "3B82F6",
    )

    # Tab 7: 7_Login_Errors
    _style_sheet(
        wb.create_sheet("7_Login_Errors"),
        ["Teacher ID", "Teacher Name", "Username", "Login Error Detail"],
        [
            [r["teacher_id"], r["teacher_name"], r["username"], r["error"]]
            for r in rec.get("login_errors", [])
        ],
        "991B1B",
        "DC2626",
    )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out_path)
    return out_path


def compute_changes_vs_baseline(rec: dict[str, Any], baseline_path: Path) -> dict[str, Any]:
    """Compare today's audit categories against the previous saved baseline so we only
    email when something ACTUALLY changed or failed!
    """
    prev = json.loads(baseline_path.read_text(encoding="utf-8")) if baseline_path.exists() else None
    is_first_baseline = prev is None

    cur_portal_only = {r["its"]: r for r in rec["portal_only"]}
    cur_sw_only = {r["its"]: r for r in rec["software_only"]}
    cur_dues = {r["its"]: r for r in rec["dues_pending"]}
    cur_ahead = {r["its"]: r for r in rec["ahead"]}
    cur_all_portal = set(cur_portal_only.keys()) | {
        r["its"] for bucket in ("behind", "ahead", "dues_pending", "synced_other") for r in rec[bucket]
    }
    failed = [r for r in rec["synced_other"] if r.get("category") == "Failed"]
    login_errors = list(rec.get("login_errors") or [])

    if is_first_baseline:
        changes = {
            "is_first_baseline": True,
            "new_portal_only": list(cur_portal_only.values()),
            "removed_from_portal": [],
            "new_software_only": list(cur_sw_only.values()),
            "new_dues_pending": list(cur_dues.values()),
            "new_ahead": list(cur_ahead.values()),
            "failed": failed,
            "login_errors": login_errors,
        }
    else:
        prev_portal_only = set(prev.get("portal_only_its") or [])
        prev_sw_only = set(prev.get("software_only_its") or [])
        prev_dues = set(prev.get("dues_its") or [])
        prev_ahead = set(prev.get("ahead_its") or [])
        prev_all_portal = set(prev.get("all_portal_its") or [])

        removed_its = sorted(prev_all_portal - cur_all_portal)
        changes = {
            "is_first_baseline": False,
            "new_portal_only": [cur_portal_only[k] for k in sorted(set(cur_portal_only) - prev_portal_only)],
            "removed_from_portal": [{"its": k} for k in removed_its],
            "new_software_only": [cur_sw_only[k] for k in sorted(set(cur_sw_only) - prev_sw_only)],
            "new_dues_pending": [cur_dues[k] for k in sorted(set(cur_dues) - prev_dues)],
            "new_ahead": [cur_ahead[k] for k in sorted(set(cur_ahead) - prev_ahead)],
            "failed": failed,
            "login_errors": login_errors,
        }

    # Persist updated baseline
    baseline_path.parent.mkdir(parents=True, exist_ok=True)
    baseline_path.write_text(
        json.dumps(
            {
                "updated_at": datetime.now(PKT_TZ).isoformat(),
                "all_portal_its": sorted(cur_all_portal),
                "portal_only_its": sorted(cur_portal_only.keys()),
                "software_only_its": sorted(cur_sw_only.keys()),
                "dues_its": sorted(cur_dues.keys()),
                "ahead_its": sorted(cur_ahead.keys()),
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    has_changes = any(
        len(changes[k]) > 0
        for k in ("new_portal_only", "removed_from_portal", "new_software_only", "new_dues_pending", "new_ahead", "failed", "login_errors")
    )
    changes["has_changes"] = has_changes
    return changes


def send_changes_alert_email(
    program: str,
    run_date: str,
    rec: dict[str, Any],
    changes: dict[str, Any],
    excel_path: Path,
    recipient: str,
) -> bool:
    sender = (os.getenv("SENDER_EMAIL") or "").strip()
    password = (os.getenv("SENDER_PASSWORD") or "").replace(" ", "").strip()
    smtp_host = (os.getenv("SMTP_SERVER") or "smtp.gmail.com").strip()
    smtp_port = int(os.getenv("SMTP_PORT") or 465)

    if not sender or not password or not recipient:
        print("[WARN] SMTP credentials (SENDER_EMAIL / SENDER_PASSWORD) or ALERT_EMAIL not set; skipping email.")
        return False

    c = rec["counts"]

    def _sec(title: str, color: str, items: list[str]) -> str:
        if not items:
            return ""
        lis = "".join(f"<li style='margin:3px 0;font-size:13px;color:#1e293b;'>{x}</li>" for x in items[:25])
        more = f"<div style='font-size:12px;color:#64748b;margin-top:4px;'>…and {len(items) - 25} more (see attached Excel)</div>" if len(items) > 25 else ""
        return (
            f"<div style='margin:10px 0;padding:10px 12px;border-left:4px solid {color};background:#f8fafc;border-radius:6px;'>"
            f"<div style='font-weight:700;font-size:13.5px;color:{color};margin-bottom:4px;'>{title} ({len(items)})</div>"
            f"<ul style='margin:0;padding-left:18px;'>{lis}</ul>{more}</div>"
        )

    blocks = [
        _sec("🔐 Teacher Login Errors", "#991b1b", [f"{r['teacher_name']} ({r['username']}): {r['error']}" for r in changes.get("login_errors", [])]),
        _sec("🔴 Newly Dues / Marhala Pending", "#b91c1c", [f"{r['name']} ({r['its']} · {r['class_name']})" for r in changes["new_dues_pending"]]),
        _sec("⚠️ Newly Ahead on eLearning", "#b45309", [f"{r['name']} ({r['its']}): Portal {r['portal_latest']} vs App {r['software_latest']}" for r in changes["new_ahead"]]),
        _sec("🆕 New on eLearning (Not in Software)", "#6d28d9", [f"{r['portal_name']} ({r['its']} · {r['teacher']})" for r in changes["new_portal_only"]]),
        _sec("🆕 New in Software (Not on eLearning)", "#475569", [f"{r['name']} ({r['its']} · {r['class_name']})" for r in changes["new_software_only"]]),
        _sec("➖ Removed from eLearning Portal", "#0f766e", [f"ITS {r['its']}" for r in changes["removed_from_portal"]]),
        _sec("❌ Automation Failures", "#dc2626", [f"{r['name']} ({r['its']}): {r['notes']}" for r in changes["failed"]]),
    ]
    badge_hdr = "Initial Reconciliation Baseline" if changes.get("is_first_baseline") else "Changes Detected"
    html = f"""<!doctype html><html><body style="margin:0;padding:10px;background:#f4f2ec;font-family:Arial,sans-serif;">
    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:580px;margin:0 auto;background:#ffffff;border-radius:10px;border:1px solid #e2ddd2;table-layout:fixed;">
      <tr><td style="background:#0E6B50;color:#ffffff;padding:14px 16px;">
        <div style="font-size:16px;font-weight:700;">MSB eLearning Sync Alert · {program}</div>
        <div style="font-size:12px;opacity:0.9;margin-top:2px;">{run_date} · {badge_hdr}</div>
      </td></tr>
      <tr><td style="padding:14px 16px;">
        <table role="presentation" width="100%" cellspacing="0" cellpadding="6" style="border-collapse:collapse;font-size:12.5px;margin-bottom:10px;">
          <tr style="background:#f1f5f9;">
            <td><b>Behind:</b> {c['behind']}</td><td><b>Ahead:</b> {c['ahead']}</td><td><b>Dues:</b> {c['dues_pending']}</td>
          </tr>
          <tr style="background:#f8fafc;">
            <td><b>Portal-Only:</b> {c['portal_only']}</td><td><b>Software-Only:</b> {c['software_only']}</td><td><b>Matched:</b> {c['matched_total']}</td>
          </tr>
        </table>
        {"".join(blocks)}
        <p style="font-size:12px;color:#64748b;margin-top:12px;">The full 7-tab Excel workbook (<b>{excel_path.name}</b>) is attached.</p>
      </td></tr>
    </table></body></html>"""

    msg = EmailMessage()
    msg["Subject"] = f"[MSB eLearning] {program} Alert ({run_date}) — {badge_hdr}"
    msg["From"] = f"MSB Hifz Automation <{sender}>"
    msg["To"] = recipient
    msg.set_content(f"MSB eLearning Sync Alert ({program} - {run_date}). See attached {excel_path.name}.")
    msg.add_alternative(html, subtype="html")
    msg.add_attachment(
        excel_path.read_bytes(),
        maintype="application",
        subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename=excel_path.name,
    )

    with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=25) as srv:
        srv.login(sender, password)
        srv.send_message(msg)
    print(f"[OK] Sent Changes-Only Alert email with attached Excel to {recipient}")
    return True


def main() -> int:
    ap = argparse.ArgumentParser(description="Build 7-tab eLearning Reconciliation Excel + Changes-Only Alert")
    ap.add_argument("--program", default="Mukhayyam", help="Program label (Mukhayyam, InterSchool, AfterSchool, Atfaal)")
    ap.add_argument("--date", default=None, help="Run date YYYY-MM-DD (defaults to today PKT)")
    ap.add_argument("--software-snapshot", type=Path, default=None)
    ap.add_argument("--audit-glob", default=None, help="Glob for teacher audit JSONs (default state/audit_<date>*.json)")
    ap.add_argument("--output", type=Path, default=None)
    ap.add_argument("--send-alert", action="store_true", help="Email alert ONLY if changes/issues detected")
    ap.add_argument("--force-alert", action="store_true", help="Send alert email even if zero changes")
    ap.add_argument("--alert-to", default="", help="Recipient email (defaults to ALERT_EMAIL env or mustafahaider523@gmail.com)")
    args = ap.parse_args()

    load_dotenv(ROOT / "config" / ".env")
    run_date = args.date or today_pkt()
    prog_slug = "".join(c for c in args.program if c.isalnum() or c in ("_", "-")) or "Mukhayyam"

    sw_path = args.software_snapshot or (ROOT / "state" / f"software_roster_{run_date}.json")
    if not sw_path.exists():
        print(f"[ERROR] Software roster snapshot not found: {sw_path}")
        return 1
    sw_payload = json.loads(sw_path.read_text(encoding="utf-8"))

    pattern = args.audit_glob or str(ROOT / "state" / f"audit_{run_date}*.json")
    audit_files = sorted(glob.glob(pattern, recursive=True))
    teacher_audits = [json.loads(Path(p).read_text(encoding="utf-8")) for p in audit_files]
    print(f"[*] Reconciling {sw_payload.get('student_count', 0)} software students against {len(teacher_audits)} portal audit file(s)...")

    if not teacher_audits and not args.force_alert:
        print(
            "[WARN] 0 portal audit file(s) found (e.g. dry-run or browser did not run). "
            "Skipping Excel & alert email to avoid a false 100% Software-Only report."
        )
        return 0

    rec = _reconcile(sw_payload, teacher_audits)
    out_path = args.output or (ROOT / "reports" / f"eLearning_Audit_{prog_slug}_{run_date}.xlsx")
    write_master_excel(rec, args.program, run_date, out_path)

    c = rec["counts"]
    print(f"\n📊 Reconciliation Summary ({args.program} · {run_date}):")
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
            recipient = (args.alert_to or os.getenv("ALERT_EMAIL") or "mustafahaider523@gmail.com").strip()
            send_changes_alert_email(args.program, run_date, rec, changes, out_path, recipient)
        else:
            print("✅ No new changes or issues since last run — skipping alert email (zero spam).")
    return 0


if __name__ == "__main__":
    sys.exit(main())

