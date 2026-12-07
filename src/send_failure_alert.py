"""
Zero-dependency emergency failure alert emailer for MSB eLearning Automation.

Runs in GitHub Actions ONLY when a workflow job/step fails or stops unexpectedly.
Uses only Python standard library so it still sends an alert even if pip/Playwright failed.
"""
from __future__ import annotations

import argparse
import csv
import glob
import html
import json
import os
import smtplib
import sys
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path

PKT = timezone(timedelta(hours=5))


def _pkt_now() -> datetime:
    return datetime.now(PKT)


def _collect_csv_and_audit_errors(search_dirs: list[str]) -> tuple[list[str], list[str]]:
    login_errors: list[str] = []
    student_errors: list[str] = []
    seen_login: set[str] = set()
    seen_student: set[str] = set()

    for root in search_dirs:
        if not root or not Path(root).exists():
            continue

        for p in sorted(glob.glob(f"{root}/**/audit_*.json", recursive=True)):
            try:
                data = json.loads(Path(p).read_text(encoding="utf-8"))
            except Exception:
                continue
            if str(data.get("login_status") or "").upper() == "LOGIN_ERROR":
                tname = data.get("teacher_name") or data.get("teacher_id") or "Unknown Teacher"
                err = data.get("login_error") or "Login failed"
                msg = f"{tname}: {err}"
                if msg not in seen_login:
                    seen_login.add(msg)
                    login_errors.append(msg)
            for its, st in (data.get("students") or {}).items():
                if str(st.get("result") or "").upper() == "FAILED":
                    tname = data.get("teacher_name") or "Main"
                    err = st.get("error") or "Unknown error"
                    msg = f"[{tname}] ITS {its}: {err}"
                    if msg not in seen_student:
                        seen_student.add(msg)
                        student_errors.append(msg)

        for p in sorted(glob.glob(f"{root}/**/report_*.csv", recursive=True)):
            try:
                with Path(p).open(newline="", encoding="utf-8") as f:
                    for row in csv.DictReader(f):
                        res = str(row.get("Result") or "").strip().upper()
                        if res == "LOGIN_ERROR":
                            tname = row.get("Teacher") or "Main"
                            err = row.get("Error") or "Login failed"
                            msg = f"{tname}: {err}"
                            if msg not in seen_login:
                                seen_login.add(msg)
                                login_errors.append(msg)
                        elif res == "FAILED":
                            tname = row.get("Teacher") or "Main"
                            name = row.get("Name") or ""
                            its = row.get("ITS") or ""
                            err = row.get("Error") or "Unknown error"
                            msg = f"[{tname}] {name} ({its}): {err}"
                            if msg not in seen_student:
                                seen_student.add(msg)
                                student_errors.append(msg)
            except Exception:
                continue

    return login_errors, student_errors


def _collect_screenshots(search_dirs: list[str], limit: int = 3) -> list[Path]:
    found: list[Path] = []
    for root in search_dirs:
        if not root or not Path(root).exists():
            continue
        for p in sorted(glob.glob(f"{root}/**/*.png", recursive=True)):
            path = Path(p)
            if path.is_file() and path.stat().st_size > 0:
                found.append(path)
    # Prioritize *_fail*.png first
    found.sort(key=lambda p: (0 if "fail" in p.name.lower() else 1, p.name))
    return found[:limit]


def _read_log_tail(log_file: str | None, max_lines: int = 30) -> str:
    if not log_file or not Path(log_file).exists():
        return ""
    try:
        lines = Path(log_file).read_text(encoding="utf-8", errors="replace").splitlines()
    except Exception:
        return ""
    tail = [ln for ln in lines[-max_lines:] if ln.strip()]
    return "\n".join(tail)


def send_failure_email(
    program: str,
    run_date: str,
    run_url: str,
    job_statuses: list[tuple[str, str]],
    search_dirs: list[str],
    log_file: str | None,
    recipient: str,
) -> bool:
    sender = (os.getenv("SENDER_EMAIL") or "").strip()
    password = (os.getenv("SENDER_PASSWORD") or "").replace(" ", "").strip()
    smtp_host = (os.getenv("SMTP_SERVER") or "smtp.gmail.com").strip()
    smtp_port = int(os.getenv("SMTP_PORT") or 465)

    if not sender or not password or not recipient:
        print("[WARN] SMTP credentials or ALERT_EMAIL missing; cannot send failure alert email.")
        return False

    now_str = _pkt_now().strftime("%Y-%m-%d %I:%M %p PKT")
    login_errors, student_errors = _collect_csv_and_audit_errors(search_dirs)
    screenshots = _collect_screenshots(search_dirs, limit=3)
    log_tail = _read_log_tail(log_file, max_lines=30)

    def _status_badge(st: str) -> str:
        s = (st or "unknown").lower()
        if s == "success":
            bg, fg = "#dcfce7", "#166534"
        elif s in ("failure", "timed_out"):
            bg, fg = "#fee2e2", "#991b1b"
        elif s == "cancelled":
            bg, fg = "#fef3c7", "#92400e"
        else:
            bg, fg = "#f1f5f9", "#475569"
        return f"<span style='display:inline-block;padding:2px 8px;border-radius:10px;background:{bg};color:{fg};font-weight:700;font-size:12px;'>{html.escape(st.upper())}</span>"

    job_rows = "".join(
        f"<tr><td style='padding:6px 8px;border-bottom:1px solid #e2e8f0;font-size:13px;color:#0f172a;'><b>{html.escape(label)}</b></td>"
        f"<td style='padding:6px 8px;border-bottom:1px solid #e2e8f0;text-align:right;'>{_status_badge(st)}</td></tr>"
        for label, st in job_statuses
    )

    def _err_block(title: str, items: list[str]) -> str:
        if not items:
            return ""
        lis = "".join(f"<li style='margin:4px 0;font-size:12.5px;color:#1e293b;'>{html.escape(x)}</li>" for x in items[:20])
        extra = f"<div style='font-size:12px;color:#64748b;margin-top:4px;'>…and {len(items) - 20} more</div>" if len(items) > 20 else ""
        return (
            f"<div style='margin:12px 0;padding:10px 12px;border-left:4px solid #b91c1c;background:#fef2f2;border-radius:6px;'>"
            f"<div style='font-weight:700;font-size:13.5px;color:#991b1b;margin-bottom:4px;'>{html.escape(title)} ({len(items)})</div>"
            f"<ul style='margin:0;padding-left:18px;'>{lis}</ul>{extra}</div>"
        )

    log_html = ""
    if log_tail:
        log_html = (
            "<div style='margin:12px 0;'>"
            "<div style='font-weight:700;font-size:13px;color:#334155;margin-bottom:4px;'>Last Log Lines:</div>"
            f"<pre style='margin:0;padding:10px;background:#0f172a;color:#e2e8f0;border-radius:6px;font-size:11.5px;white-space:pre-wrap;word-break:break-word;overflow-x:auto;'>{html.escape(log_tail)}</pre>"
            "</div>"
        )

    run_btn = (
        f"<div style='margin:14px 0 6px;'>"
        f"<a href='{html.escape(run_url)}' style='display:inline-block;padding:10px 16px;background:#991b1b;color:#ffffff;text-decoration:none;border-radius:8px;font-weight:700;font-size:13px;'>"
        f"🔍 Open GitHub Actions Run Log</a></div>"
        if run_url
        else ""
    )

    shot_note = (
        f"<p style='font-size:12px;color:#64748b;margin-top:8px;'>📎 Attached {len(screenshots)} failure screenshot(s) for quick inspection.</p>"
        if screenshots
        else ""
    )

    body_html = f"""<!doctype html><html><body style="margin:0;padding:10px;background:#f4f2ec;font-family:Arial,sans-serif;">
    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:600px;margin:0 auto;background:#ffffff;border-radius:10px;border:1px solid #fecaca;">
      <tr><td style="background:#991b1b;color:#ffffff;padding:14px 16px;border-radius:10px 10px 0 0;">
        <div style="font-size:16px;font-weight:700;">🚨 MSB eLearning Automation Stopped / Error</div>
        <div style="font-size:12.5px;opacity:0.92;margin-top:3px;">Program: <b>{html.escape(program)}</b> · {html.escape(now_str)}</div>
      </td></tr>
      <tr><td style="padding:14px 16px;">
        <p style="margin:0 0 10px;font-size:13.5px;color:#1e293b;line-height:1.45;">
          The <b>{html.escape(program)}</b> eLearning automation run for <b>{html.escape(run_date)}</b> encountered an error or stopped before completing cleanly.
        </p>
        {f"<table role='presentation' width='100%' cellspacing='0' cellpadding='0' style='border-collapse:collapse;margin:8px 0 12px;background:#f8fafc;border-radius:6px;'>{job_rows}</table>" if job_rows else ""}
        {_err_block("🔐 Teacher Login Errors", login_errors)}
        {_err_block("❌ Failed Student Entries", student_errors)}
        {log_html}
        {run_btn}
        {shot_note}
      </td></tr>
    </table></body></html>"""

    msg = EmailMessage()
    msg["Subject"] = f"🚨 [MSB eLearning ERROR] {program} Automation Failed ({run_date})"
    msg["From"] = f"MSB Hifz Automation <{sender}>"
    msg["To"] = recipient
    plain_lines = [
        f"MSB eLearning Automation FAILED — {program} ({run_date})",
        f"Time: {now_str}",
        *[f"- {k}: {v}" for k, v in job_statuses],
        *([f"Login Errors: {len(login_errors)}"] + login_errors[:10] if login_errors else []),
        *([f"Failed Students: {len(student_errors)}"] + student_errors[:10] if student_errors else []),
        f"Run Log: {run_url}" if run_url else "",
    ]
    msg.set_content("\n".join(x for x in plain_lines if x))
    msg.add_alternative(body_html, subtype="html")

    for sp in screenshots:
        try:
            msg.add_attachment(
                sp.read_bytes(),
                maintype="image",
                subtype="png",
                filename=sp.name,
            )
        except Exception:
            pass

    with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=25) as srv:
        srv.login(sender, password)
        srv.send_message(msg)
    print(f"[OK] Sent Failure Alert email for {program} to {recipient}")
    return True


def main() -> int:
    ap = argparse.ArgumentParser(description="Send instant failure email alert for MSB eLearning Automation")
    ap.add_argument("--program", required=True, help="Program name (e.g., Mukhayyam, After-School)")
    ap.add_argument("--date", default="", help="Run date YYYY-MM-DD (defaults to today PKT)")
    ap.add_argument("--run-url", default="", help="GitHub Actions run URL")
    ap.add_argument("--job-status", action="append", default=[], help="Job status as 'Label=status' (repeatable)")
    ap.add_argument("--search-dir", action="append", default=[], help="Directories to scan for reports/audits/screenshots")
    ap.add_argument("--log-file", default="", help="Optional path to log file whose tail will be embedded")
    ap.add_argument("--alert-to", default="", help="Recipient email (defaults to ALERT_EMAIL env)")
    args = ap.parse_args()

    run_date = args.date.strip() or _pkt_now().strftime("%Y-%m-%d")
    recipient = (args.alert_to or os.getenv("ALERT_EMAIL") or "mustafahaider523@gmail.com").strip()
    statuses: list[tuple[str, str]] = []
    for item in args.job_status:
        if "=" in item:
            k, v = item.split("=", 1)
            statuses.append((k.strip(), v.strip()))

    search_dirs = args.search_dir or ["reports", "screenshots", "state", "downloaded_reports"]
    try:
        send_failure_email(
            program=args.program,
            run_date=run_date,
            run_url=args.run_url.strip(),
            job_statuses=statuses,
            search_dirs=search_dirs,
            log_file=args.log_file.strip() or None,
            recipient=recipient,
        )
    except Exception as exc:
        print(f"[ERROR] Failed to send failure alert email: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
