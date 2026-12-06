"""100% Read-Only Multi-Teacher Login & Roster Audit Runner.

Reads active teachers from config/teachers.csv, verifies each login on
elearningquran.com in an isolated browser context, scrapes their read-only
Student Manager roster, reconciles against Mukhayyam + After-School Supabase DBs,
and writes a styled Excel report (including dedicated Login_Errors sheet).

SAFE BY DESIGN: Never clicks Present, Absent, Uzur, Holiday, Skip, or Submit.
"""
from __future__ import annotations

import csv
import json
import os
import ssl
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
import yaml
from playwright.sync_api import sync_playwright

from . import selectors as S

ROOT = Path(__file__).resolve().parent.parent
PKT_TZ = timezone(timedelta(hours=5))

SUPABASE_PROGRAMS = [
    (
        "Mukhayyam",
        os.getenv("MAIN_SUPABASE_URL") or "https://zpumlchzlyqdlxbgugcn.supabase.co",
        os.getenv("MAIN_SUPABASE_KEY")
        or "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJzdXBhYmFzZSIsInJlZiI6InpwdW1sY2h6bHlxZGx4Ymd1Z2NuIiwicm9sZSI6ImFub24iLCJpYXQiOjE3ODAzODQyMTEsImV4cCI6MjA5NTk2MDIxMX0.6DwH9YIVfl7hH7rJRZ6LdlFaYtToYlktHj9dMPsayiY",
    ),
    (
        "After-School",
        os.getenv("AFTER_SCHOOL_SUPABASE_URL") or "https://plvqjblfupapsasopjej.supabase.co",
        os.getenv("AFTER_SCHOOL_SUPABASE_KEY")
        or "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJzdXBhYmFzZSIsInJlZiI6InBsdnFqYmxmdXBhcHNhc29wamVqIiwicm9sZSI6ImFub24iLCJpYXQiOjE3OTU2NzEwNjEsImV4cCI6MjExMTI0NzA2MX0.PXFpa7-o1XZaRarKIjhK0nkrav2rMX8kYWuu2urpX8M",
    ),
]


def fetch_software_students() -> dict[str, dict[str, Any]]:
    """Fetch all students from Mukhayyam + After-School Supabase DBs indexed by ITS."""
    by_its: dict[str, dict[str, Any]] = {}
    ctx = ssl.create_default_context()
    for prog_name, base_url, key in SUPABASE_PROGRAMS:
        url = f"{base_url}/rest/v1/students?select=id,full_name,its,class_name&order=full_name.asc"
        req = urllib.request.Request(url, headers={"apikey": key, "Authorization": f"Bearer {key}"})
        with urllib.request.urlopen(req, context=ctx, timeout=20) as resp:
            rows = json.loads(resp.read().decode("utf-8"))
        for r in rows:
            name = str(r.get("full_name") or "").strip()
            if not name or name.lower() == "test_student":
                continue
            its = str(r.get("its") or "").split(".")[0].strip()
            if not (its.isdigit() and len(its) == 8):
                continue
            cls = str(r.get("class_name") or "").strip()
            # Distinguish Pre-Mukhayyam (Class 5-A) vs Main Mukhayyam
            label = prog_name
            if prog_name == "Mukhayyam":
                label = "Pre-Mukhayyam" if "5" in cls else "Main Mukhayyam"
            if its in by_its:
                if label not in by_its[its]["programs"]:
                    by_its[its]["programs"].append(label)
            else:
                by_its[its] = {
                    "its": its,
                    "name": name,
                    "class_name": cls,
                    "programs": [label],
                }
    return by_its


def load_teachers_csv(path: Path) -> list[dict[str, str]]:
    teachers: list[dict[str, str]] = []
    with path.open(encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if not (r.get("username") or "").strip():
                continue
            if (r.get("active") or "yes").strip().lower() not in ("yes", "y", "true", "1", ""):
                continue
            teachers.append({k: (v or "").strip() for k, v in r.items()})
    return teachers


def check_teacher_account(browser, cfg: dict, teacher: dict[str, str]) -> dict[str, Any]:
    """Login in a fresh isolated context and scan Student Manager roster read-only."""
    mgr_url = cfg["site"]["manager_url"]
    login_url = cfg["site"].get("login_url", "https://www.elearningquran.com/Login.aspx")
    tid = teacher["teacher_id"]
    uname = teacher["username"]
    pwd = teacher["password"]

    result: dict[str, Any] = {
        "teacher_id": tid,
        "teacher_name": teacher["teacher_name"],
        "its": teacher["its"],
        "username": uname,
        "program": teacher.get("program", ""),
        "login_status": "LOGIN_ERROR",
        "error_detail": "",
        "portal_teacher_name": "",
        "roster": {},
    }

    dialogs: list[str] = []
    ctx = browser.new_context(viewport={"width": 1280, "height": 850})
    page = ctx.new_page()
    page.set_default_timeout(15000)

    def _on_dialog(dlg):
        dialogs.append(dlg.message)
        try:
            dlg.accept()
        except Exception:
            pass

    page.on("dialog", _on_dialog)

    try:
        # Step 1: Go to teacher login form cleanly
        page.goto("https://www.elearningquran.com/", wait_until="domcontentloaded", timeout=25000)
        page.wait_for_timeout(1000)
        try:
            if page.locator(S.LOGIN_USERNAME).count() == 0:
                page.click("a.dropdown-toggle:has-text('Login')", timeout=5000)
                page.wait_for_timeout(400)
                page.click("a#Home_Menu_New_desk_teacher1_link", timeout=5000)
                page.wait_for_selector(S.LOGIN_USERNAME, timeout=10000)
        except Exception:
            page.goto(login_url, wait_until="domcontentloaded", timeout=20000)
        page.wait_for_selector(S.LOGIN_USERNAME, timeout=10000)

        # Step 2: Fill credentials and submit (no_wait_after avoids hanging on slow ASP.NET redirects)
        page.fill(S.LOGIN_USERNAME, uname)
        page.fill(S.LOGIN_PASSWORD, pwd)
        page.locator(S.LOGIN_SUBMIT).click(timeout=25000, no_wait_after=True)
        for _ in range(16):
            page.wait_for_timeout(500)
            u_now = page.url.lower()
            if ("teacher.elearningquran.com" in u_now or "teachers.elearningquran.com" in u_now) and "login" not in u_now:
                break
            if dialogs:
                break
        page.wait_for_timeout(1000)

        # Check for login errors (JS alert, SweetAlert, inline error text, or still on login/home page)
        err_bits: list[str] = []
        if dialogs:
            err_bits.extend(dialogs)

        cur_url = page.url.lower()
        is_logged_in = (
            "teacher.elearningquran.com" in cur_url
            or "teachers.elearningquran.com" in cur_url
        ) and "login" not in cur_url
        if not is_logged_in:
            # Scrape any visible error message on the login modal/page
            try:
                msg = page.evaluate(
                    """() => {
                        const sels = ['.swal-text', '.swal-title', '[id*="lblErr"]', '[id*="lblMsg"]', '.alert-danger', '.text-danger', '#lblMessage', 'span[style*="color:Red"]', 'span[style*="color: red"]'];
                        const found = [];
                        for (const s of sels) {
                            document.querySelectorAll(s).forEach(el => {
                                const t = (el.innerText || '').trim();
                                if (t && t.length > 2) found.push(t);
                            });
                        }
                        return [...new Set(found)].join(' | ');
                    }"""
                )
                if msg:
                    err_bits.append(msg)
            except Exception:
                pass
            result["login_status"] = "LOGIN_ERROR"
            result["error_detail"] = " | ".join(err_bits) if err_bits else f"Login did not redirect to Teacher Portal (stayed on {page.url})"
            return result

        # Save per-teacher authenticated session cleanly for future runs!
        (ROOT / "state").mkdir(exist_ok=True)
        ctx.storage_state(path=str(ROOT / "state" / f"auth_{tid}.json"))

        # Grab official teacher name shown in topbar/profile if visible
        try:
            t_lbl = page.evaluate(
                """() => {
                    const el = document.querySelector('.user-info, .profile-name, #lblName, #lblTeacherName, .navbar .dropdown-toggle');
                    return el ? (el.innerText || '').trim().split('\\n')[0] : '';
                }"""
            )
            result["portal_teacher_name"] = t_lbl or ""
        except Exception:
            pass

        # Step 3: Navigate to Student Manager (read-only!)
        page.goto(mgr_url, wait_until="domcontentloaded", timeout=25000)
        page.wait_for_timeout(2500)
        if page.locator(S.FRAME_STUDENT_MANAGER).count() == 0:
            menu_btn = page.locator(S.MENU_STUDENT_LIST)
            if menu_btn.count() > 0:
                menu_btn.click()
                page.wait_for_timeout(3000)

        if page.locator(S.FRAME_STUDENT_MANAGER).count() == 0:
            result["login_status"] = "OK"
            result["error_detail"] = f"Logged in, but Student Manager iframe not found (URL: {page.url})"
            return result

        frame = page.frame_locator(S.FRAME_STUDENT_MANAGER)
        # Click 'ALL' alphabet filter FIRST (so teachers with 0 students starting with 'A' still show all their students!)
        try:
            frame.locator(S.ALPHABET_ALL_BTN).last.wait_for(timeout=12000)
            if frame.locator("div.alphabox.alphaselected:has-text('ALL')").count() == 0:
                frame.locator(S.ALPHABET_ALL_BTN).last.click()
                page.wait_for_timeout(2000)
        except Exception:
            pass

        # Wait briefly for cards after clicking ALL
        try:
            frame.locator("button[id^='arr_container']").first.wait_for(timeout=12000)
        except Exception:
            result["login_status"] = "OK"
            result["error_detail"] = "0 students currently visible in Student Manager"
            return result

        # Scrape all visible student cards read-only
        cards = frame.locator("button[id^='arr_container']").evaluate_all(
            """(buttons) => {
                const out = {};
                for (const btn of buttons) {
                    const rawId = btn.getAttribute('id') || '';
                    const its = rawId.replace('arr_container', '').trim();
                    if (!its) continue;
                    const card = btn.parentElement;
                    let name = '';
                    if (card) {
                        const uname = (card.querySelector('p.user_name')?.innerText || '').trim();
                        const skill = (card.querySelector('p.skill')?.innerText || '').trim();
                        name = `${uname} ${skill}`.trim();
                    }
                    out[its] = name || its;
                }
                return out;
            }"""
        )
        result["login_status"] = "OK"
        result["roster"] = cards if isinstance(cards, dict) else {}
        return result

    except Exception as exc:
        result["login_status"] = "LOGIN_ERROR"
        result["error_detail"] = (" | ".join(dialogs) + " | " if dialogs else "") + str(exc)[:220]
        return result
    finally:
        try:
            ctx.close()
        except Exception:
            pass


def build_excel(results: list[dict[str, Any]], sw_by_its: dict[str, dict[str, Any]], out_path: Path) -> None:
    wb = openpyxl.Workbook()
    hdr_fill = PatternFill("solid", fgColor="0E6B50")
    err_fill = PatternFill("solid", fgColor="B91C1C")
    ok_bg = PatternFill("solid", fgColor="DCFCE7")
    err_bg = PatternFill("solid", fgColor="FEE2E2")
    warn_bg = PatternFill("solid", fgColor="FEF3C7")
    hdr_font = Font(bold=True, color="FFFFFF", size=11)
    thin = Side(style="thin", color="CBD5E1")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    # Map every portal student -> list of teacher(s) holding them
    portal_owners: dict[str, list[tuple[str, str, str]]] = {}
    for res in results:
        for st_its, st_name in res["roster"].items():
            portal_owners.setdefault(st_its, []).append((res["its"], res["teacher_name"], st_name))

    # Sheet 1: Teacher Logins Summary
    ws1 = wb.active
    ws1.title = "1_Teacher_Logins"
    cols1 = [
        "Teacher ITS", "Teacher Name", "Program", "Username",
        "Login Status", "Error Detail", "Portal Students",
        "Matched Mukhayyam", "Matched After-School", "Portal-Only (Not in Software)"
    ]
    ws1.append(cols1)
    for c in range(1, len(cols1) + 1):
        cell = ws1.cell(1, c); cell.fill = hdr_fill; cell.font = hdr_font; cell.alignment = Alignment(horizontal="center")

    login_errors = []
    for res in results:
        roster = res["roster"]
        m_mukh = 0
        m_after = 0
        p_only = 0
        for st_its in roster:
            sw = sw_by_its.get(st_its)
            if not sw:
                p_only += 1
            else:
                if any("Mukhayyam" in p for p in sw["programs"]):
                    m_mukh += 1
                if "After-School" in sw["programs"]:
                    m_after += 1

        row_vals = [
            res["its"], res["teacher_name"], res["program"], res["username"],
            res["login_status"], res["error_detail"], len(roster),
            m_mukh, m_after, p_only
        ]
        ws1.append(row_vals)
        r_idx = ws1.max_row
        status_cell = ws1.cell(r_idx, 5)
        if res["login_status"] == "OK":
            status_cell.fill = ok_bg
            status_cell.font = Font(bold=True, color="166534")
        else:
            status_cell.fill = err_bg
            status_cell.font = Font(bold=True, color="991B1B")
            login_errors.append(res)
        for cell in ws1[r_idx]:
            cell.border = border

    for col, w in [("A", 14), ("B", 22), ("C", 24), ("D", 30), ("E", 15), ("F", 42), ("G", 15), ("H", 18), ("I", 18), ("J", 24)]:
        ws1.column_dimensions[col].width = w
    ws1.freeze_panes = "A2"

    # Sheet 2: Login Errors Only
    ws2 = wb.create_sheet("2_Login_Errors")
    cols2 = ["Teacher ITS", "Teacher Name", "Program", "Username", "Error Detail"]
    ws2.append(cols2)
    for c in range(1, len(cols2) + 1):
        cell = ws2.cell(1, c); cell.fill = err_fill; cell.font = hdr_font
    if login_errors:
        for res in login_errors:
            ws2.append([res["its"], res["teacher_name"], res["program"], res["username"], res["error_detail"]])
            for cell in ws2[ws2.max_row]:
                cell.fill = err_bg; cell.border = border
    else:
        ws2.append(["—", "All teacher accounts logged in cleanly!", "", "", "0 login errors"])
    for col, w in [("A", 14), ("B", 22), ("C", 24), ("D", 32), ("E", 55)]:
        ws2.column_dimensions[col].width = w
    ws2.freeze_panes = "A2"

    # Sheet 3: Software vs Portal Coverage (Mukhayyam + After-School)
    ws3 = wb.create_sheet("3_Student_Coverage")
    cols3 = ["Student ITS", "Student Name", "Software Program(s)", "Class", "Status", "Tagged Teacher Account(s)"]
    ws3.append(cols3)
    for c in range(1, len(cols3) + 1):
        cell = ws3.cell(1, c); cell.fill = hdr_fill; cell.font = hdr_font

    for its, sw in sorted(sw_by_its.items(), key=lambda kv: (kv[1]["programs"][0], kv[1]["name"])):
        owners = portal_owners.get(its, [])
        status = "MATCHED ON PORTAL" if owners else "MISSING FROM PORTAL"
        owner_str = "; ".join(f"{tname} ({tits})" for tits, tname, _ in owners) if owners else "—"
        ws3.append([its, sw["name"], "; ".join(sw["programs"]), sw["class_name"], status, owner_str])
        r_idx = ws3.max_row
        st_cell = ws3.cell(r_idx, 5)
        st_cell.fill = ok_bg if owners else err_bg
        st_cell.font = Font(bold=True, color="166534" if owners else "991B1B")
        for cell in ws3[r_idx]:
            cell.border = border

    # Also append Portal-Only students (on a teacher's eLearning account, not in Mukhayyam or After-School DB)
    for its, owners in sorted(portal_owners.items()):
        if its in sw_by_its:
            continue
        p_name = owners[0][2]
        owner_str = "; ".join(f"{tname} ({tits})" for tits, tname, _ in owners)
        ws3.append([its, p_name, "—", "", "PORTAL ONLY (Not in Mukh/After-School DB)", owner_str])
        r_idx = ws3.max_row
        st_cell = ws3.cell(r_idx, 5)
        st_cell.fill = warn_bg
        st_cell.font = Font(bold=True, color="92400E")
        for cell in ws3[r_idx]:
            cell.border = border

    for col, w in [("A", 14), ("B", 34), ("C", 26), ("D", 14), ("E", 34), ("F", 38)]:
        ws3.column_dimensions[col].width = w
    ws3.freeze_panes = "A2"

    out_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out_path)


def main() -> int:
    cfg = yaml.safe_load((ROOT / "config" / "settings.yaml").read_text(encoding="utf-8"))
    teachers = load_teachers_csv(ROOT / "config" / "teachers.csv")
    print(f"[*] Loaded {len(teachers)} active teachers from config/teachers.csv")
    sw_by_its = fetch_software_students()
    print(f"[*] Loaded {len(sw_by_its)} unique software students (Mukhayyam + After-School)")

    results: list[dict[str, Any]] = []
    with sync_playwright() as pw:
        launch_kwargs: dict[str, Any] = {"headless": True}
        if not os.getenv("CI"):
            launch_kwargs["channel"] = "chrome"
        browser = pw.chromium.launch(**launch_kwargs)
        try:
            for idx, t in enumerate(teachers, start=1):
                print(f"[{idx}/{len(teachers)}] Testing login for {t['teacher_name']} ({t['its']}) — {t['username']} ...")
                res = check_teacher_account(browser, cfg, t)
                results.append(res)
                if res["login_status"] == "OK":
                    print(f"    OK -> {len(res['roster'])} student(s) on portal" + (f" ({res['error_detail']})" if res["error_detail"] else ""))
                else:
                    print(f"    LOGIN_ERROR -> {res['error_detail']}")
        finally:
            browser.close()

    today_str = datetime.now(PKT_TZ).strftime("%Y-%m-%d")
    out_xlsx = ROOT / "reports" / f"Teachers_Login_Audit_{today_str}.xlsx"
    build_excel(results, sw_by_its, out_xlsx)

    # Also save raw JSON audit snapshot (gitignored in state/)
    out_json = ROOT / "state" / f"teachers_login_audit_{today_str}.json"
    out_json.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")

    ok_cnt = sum(1 for r in results if r["login_status"] == "OK")
    err_cnt = len(results) - ok_cnt
    all_portal = {its for r in results for its in r["roster"]}
    matched_mukh = sum(1 for its, sw in sw_by_its.items() if any("Mukhayyam" in p for p in sw["programs"]) and its in all_portal)
    total_mukh = sum(1 for sw in sw_by_its.values() if any("Mukhayyam" in p for p in sw["programs"]))
    matched_after = sum(1 for its, sw in sw_by_its.items() if "After-School" in sw["programs"] and its in all_portal)
    total_after = sum(1 for sw in sw_by_its.values() if "After-School" in sw["programs"])

    print("\n================ SUMMARY ================")
    print(f"Logins OK: {ok_cnt}/{len(results)} | Login Errors: {err_cnt}")
    print(f"Mukhayyam covered on portal:    {matched_mukh}/{total_mukh}")
    print(f"After-School covered on portal: {matched_after}/{total_after}")
    print(f"Excel saved: {out_xlsx}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

