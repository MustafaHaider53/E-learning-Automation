"""
Fetch today's recitation records from Supabase and populate data/Daily_Evaluation.xlsx.
Matches each student by ITS ID or name, pulls Murajat (Juz + Marks) and Jadeed (Surah + Ayah + Marks),
and marks attendance (present / absent).
"""
from __future__ import annotations

import os
import random
import sys
import json
import ssl
import urllib.parse
import urllib.request
import urllib.error
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
import openpyxl

try:
    from zoneinfo import ZoneInfo
    PKT_TZ = ZoneInfo("Asia/Karachi")
except Exception:
    PKT_TZ = timezone(timedelta(hours=5))

# Base Paths
BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
EXCEL_PATH = DATA_DIR / "Daily_Evaluation.xlsx"


def today_pkt() -> str:
    """Return today's date in Pakistan Standard Time (Asia/Karachi, UTC+5)."""
    return datetime.now(PKT_TZ).strftime("%Y-%m-%d")


def load_config() -> tuple[str, str]:
    """Loads Supabase URL and Key from .env or fallback to Project_M secrets."""
    url = os.getenv("SUPABASE_URL", "")
    key = os.getenv("SUPABASE_KEY", "")

    # Try .env in current folder
    env_file = BASE_DIR / ".env"
    if env_file.exists():
        with open(env_file, "r") as f:
            for line in f:
                line = line.strip()
                if line.startswith("SUPABASE_URL="):
                    url = line.split("=", 1)[1].strip().strip('"').strip("'")
                elif line.startswith("SUPABASE_KEY="):
                    key = line.split("=", 1)[1].strip().strip('"').strip("'")

    # Fallback to Project_M/.streamlit/secrets.toml if running locally
    if not url or not key:
        secrets_path = BASE_DIR.parent / "Project_M" / ".streamlit" / "secrets.toml"
        if secrets_path.exists():
            with open(secrets_path, "r") as f:
                for line in f:
                    line = line.strip()
                    if line.startswith("SUPABASE_URL"):
                        url = line.split("=", 1)[1].strip().strip('"').strip("'")
                    elif line.startswith("SUPABASE_KEY"):
                        key = line.split("=", 1)[1].strip().strip('"').strip("'")

    if not url or not key:
        print("[ERROR] SUPABASE_URL or SUPABASE_KEY not found. Please set them in .env")
        sys.exit(1)

    return url, key


def query_supabase(
    endpoint: str,
    params: Optional[Dict[str, str]] = None,
    paginate: bool = True,
    max_rows: int = 10000,
) -> List[Dict[str, Any]]:
    """Helper to query Supabase REST API via standard library urllib with automatic pagination."""
    url, key = load_config()
    query_str = f"?{urllib.parse.urlencode(params)}" if params else ""
    full_url = f"{url}/rest/v1/{endpoint}{query_str}"
    ctx = ssl.create_default_context()

    # If an explicit limit is provided or pagination disabled, perform a single request
    if not paginate or (params and "limit" in params):
        req = urllib.request.Request(
            full_url,
            headers={
                "apikey": key,
                "Authorization": f"Bearer {key}",
                "Content-Type": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(req, context=ctx, timeout=25) as resp:
                data = resp.read().decode("utf-8")
                return json.loads(data) if data.strip() else []
        except urllib.error.HTTPError as e:
            err_msg = e.read().decode("utf-8") if e.fp else str(e)
            print(f"[Supabase HTTP Error {e.code}] {full_url}: {err_msg}")
            return []
        except Exception as e:
            print(f"[Supabase Error] {e}")
            return []

    # Paginated fetch in chunks of 1000 rows (PostgREST default cap)
    all_rows: List[Dict[str, Any]] = []
    page_size = 1000
    offset = 0
    while offset < max_rows:
        end = min(offset + page_size - 1, max_rows - 1)
        req = urllib.request.Request(
            full_url,
            headers={
                "apikey": key,
                "Authorization": f"Bearer {key}",
                "Content-Type": "application/json",
                "Range-Unit": "items",
                "Range": f"{offset}-{end}",
            },
        )
        try:
            with urllib.request.urlopen(req, context=ctx, timeout=25) as resp:
                data = resp.read().decode("utf-8")
                batch = json.loads(data) if data.strip() else []
                all_rows.extend(batch)
                if len(batch) < page_size:
                    break
                offset += page_size
        except urllib.error.HTTPError as e:
            if e.code == 416:  # Range Not Satisfiable (reached end cleanly)
                break
            err_msg = e.read().decode("utf-8") if e.fp else str(e)
            print(f"[Supabase HTTP Error {e.code}] {full_url}: {err_msg}")
            break
        except Exception as e:
            print(f"[Supabase Error] {e}")
            break

    return all_rows


def fetch_today_evaluations(target_date: Optional[str] = None) -> List[Dict[str, Any]]:
    """
    Fetches all students, their Murajat listening sessions with marks,
    and Jadeed entries for the specified date.
    """
    date_str = target_date or today_pkt()
    print(f"[*] Querying Supabase for evaluations on date: {date_str}...")

    # 1. Fetch Students (with fallback if its column does not exist yet)
    students = query_supabase("students", {"select": "id,full_name,its"})
    if not students:
        students = query_supabase("students", {"select": "id,full_name"})

    if not students:
        print("[!] No students returned from Supabase.")
        return []

    # 2. Fetch today's listening sessions (strictly murajat mode per user rule; juzulhali is ignored)
    all_sessions = query_supabase(
        "listening_sessions",
        {
            "select": "id,student_id,mode,page_number,mistake_counts(manual_marks,talqeen,is_zero_marks)",
            "activity_date": f"eq.{date_str}",
        },
    )
    sessions = [s for s in all_sessions if s.get("mode") == "murajat"]
    attended_ids = {s["student_id"] for s in all_sessions}

    # 3. Fetch today's Jadeed entries
    jadeed_entries = query_supabase(
        "jadeed_entries",
        {
            "select": "id,student_id,surah_id,page_number,ayah_number,volume,created_at,surahs(number,name_en)",
            "activity_date": f"eq.{date_str}",
            "order": "created_at.asc",
        },
    )

    # 4. Fetch today's Jadeed daily status (to check for no_jadeed flag)
    jadeed_daily = query_supabase(
        "jadeed_daily",
        {"select": "student_id,no_jadeed", "activity_date": f"eq.{date_str}"},
    )
    no_jadeed_map = {row["student_id"]: bool(row.get("no_jadeed")) for row in jadeed_daily}

    # Group Murajat by student_id
    murajat_by_student: Dict[str, List[Dict[str, Any]]] = {}
    for s in sessions:
        st_id = s["student_id"]
        murajat_by_student.setdefault(st_id, []).append(s)

    # Group Jadeed by student_id
    jadeed_by_student: Dict[str, List[Dict[str, Any]]] = {}
    for j in jadeed_entries:
        st_id = j["student_id"]
        jadeed_by_student.setdefault(st_id, []).append(j)

    # Bulk-fetch recent historical Jadeed entries (last 120 days) in 1 paginated query
    # to avoid N+1 per-student HTTP requests when scaling to hundreds of students.
    cutoff_date = (datetime.strptime(date_str, "%Y-%m-%d") - timedelta(days=120)).strftime("%Y-%m-%d")
    recent_hist_entries = query_supabase(
        "jadeed_entries",
        {
            "select": "student_id,surah_id,page_number,ayah_number,activity_date,created_at,surahs(number,name_en)",
            "activity_date": f"gte.{cutoff_date}",
            "order": "activity_date.desc,created_at.desc",
        },
        max_rows=10000,
    )
    latest_hist_jadeed: Dict[str, Dict[str, Any]] = {}
    hist_surah_seq: Dict[str, List[int]] = {}
    for h in recent_hist_entries:
        st_id = h.get("student_id")
        if st_id and st_id not in latest_hist_jadeed:
            latest_hist_jadeed[st_id] = h
    # Build chronological (oldest -> newest) Surah sequence per student for Old/New Nizam inference
    for h in reversed(recent_hist_entries):
        st_id = h.get("student_id")
        if not st_id:
            continue
        s_obj = h.get("surahs") or {}
        if isinstance(s_obj, list):
            s_obj = s_obj[0] if s_obj else {}
        s_num = int(s_obj.get("number") or h.get("surah_id") or 0)
        if s_num:
            hist_surah_seq.setdefault(st_id, []).append(s_num)

    # Also fetch recent Murajat Siparas (last 120 days) for single-entry Old Nizam fallback
    recent_hist_murajat = query_supabase(
        "listening_sessions",
        {
            "select": "student_id,page_number",
            "mode": "eq.murajat",
            "activity_date": f"gte.{cutoff_date}",
        },
        max_rows=10000,
    )
    hist_murajat_juz: Dict[str, List[int]] = {}
    for m in recent_hist_murajat:
        st_id = m.get("student_id")
        p_num = m.get("page_number")
        if st_id and p_num is not None:
            try:
                j_int = int(p_num)
                if 1 <= j_int <= 30:
                    hist_murajat_juz.setdefault(st_id, []).append(j_int)
            except (ValueError, TypeError):
                pass

    from . import syllabus

    # Map compiled records per student
    records = []
    for st in students:
        st_id = st["id"]
        full_name = st["full_name"]
        its = str(st.get("its") or "").strip()

        st_murajat = murajat_by_student.get(st_id, [])
        st_jadeed = jadeed_by_student.get(st_id, [])
        is_no_jadeed = no_jadeed_map.get(st_id, False)

        has_activity = bool(st_id in attended_ids or st_jadeed or is_no_jadeed or st_id in no_jadeed_map)

        # Calculate Murajat Juz (Sipara) and Marks
        juz_list: List[int] = []
        marks_list: List[int] = []
        seen_juz: set[int] = set()
        for sess in st_murajat:
            p_num = sess.get("page_number")
            if p_num is not None:
                j_int = int(p_num)
                # Calculate marks
                mc = sess.get("mistake_counts") or {}
                if isinstance(mc, list) and mc:
                    mc = mc[0]
                manual_m = mc.get("manual_marks")
                if manual_m is not None:
                    calc_marks = max(1, min(10, int(round(float(manual_m)))))
                else:
                    talqeen = int(mc.get("talqeen") or 0)
                    calc_marks = max(1, min(10, int(round(10 - 0.5 * talqeen))))

                if j_int in seen_juz:
                    idx = juz_list.index(j_int)
                    marks_list[idx] = calc_marks
                else:
                    seen_juz.add(j_int)
                    juz_list.append(j_int)
                    marks_list.append(calc_marks)

        juz_str = ", ".join(str(j) for j in juz_list) if juz_list else None
        juz_marks_str = ", ".join(str(m) for m in marks_list) if marks_list else None

        # Calculate Jadeed (Surah + Ayah)
        surat_val = None
        ayah_val = None
        jadeed_marks_val = None

        if st_jadeed and not is_no_jadeed:
            last_entry = st_jadeed[-1]
            surah_data = last_entry.get("surahs") or {}
            surat_val = surah_data.get("name_en") or surah_data.get("number")
            ayah_val = last_entry.get("ayah_number")
            # Never copy Murajat marks into Jadeed; always default Jadeed marks to 8 or 9
            jadeed_marks_val = random.choice([8, 9])
        else:
            # Fallback to most recent historical Jadeed (from bulk map)
            # Enables the portal bot to advance if portal is behind the student's actual progress
            h = latest_hist_jadeed.get(st_id)
            if h:
                surah_data = h.get("surahs") or {}
                surat_val = surah_data.get("name_en") or surah_data.get("number")
                ayah_val = h.get("ayah_number")
                jadeed_marks_val = random.choice([8, 9])

        # Infer student Nizam ('old' vs 'new') from chronological Jadeed history + Murajat fallback
        st_seq = list(hist_surah_seq.get(st_id, []))
        for j_row in st_jadeed:
            so = j_row.get("surahs") or {}
            if isinstance(so, list):
                so = so[0] if so else {}
            sn = int(so.get("number") or j_row.get("surah_id") or 0)
            if sn and (not st_seq or st_seq[-1] != sn):
                st_seq.append(sn)
        st_mr_juz = list(hist_murajat_juz.get(st_id, [])) + juz_list
        st_nizam = syllabus.infer_nizam_from_surahs(st_seq, murajat_juz=st_mr_juz)

        # Per user instruction: "no absences in any case" - all students are marked present
        records.append({
            "student_id": st_id,
            "full_name": full_name,
            "its": its,
            "status": "present",
            "juz": juz_str,
            "juz_marks": juz_marks_str,
            "surat": surat_val,
            "ayah": ayah_val,
            "marks": jadeed_marks_val,
            "nizam": st_nizam,
        })

    return records


# Verified roster of 22 students with ITS numbers. All 22 exist on the eLearning portal.
ALL_STUDENTS_ROSTER = [
    {"its": "40160362", "name": "Arwa Zoeb Ujjainwala", "match": ["arwa", "ujjain"], "on_portal": True},
    {"its": "50488272", "name": "Amatullah Taha Darugarwala", "match": ["amatullah", "darugar"], "on_portal": True},
    {"its": "50183034", "name": "Burhanuddin Hamza Ujjainwala", "match": ["burhanuddin", "hamza", "ujjain"], "on_portal": True},
    {"its": "40914078", "name": "Burhanuddin Mu. Murtaza Burhani", "match": ["burhanuddin", "murtaza", "burhani"], "on_portal": True},
    {"its": "40160376", "name": "Burhanuddin Moiz Burhani", "match": ["burhanuddin", "moiz", "burhani"], "on_portal": True},
    {"its": "50172041", "name": "Burhanuddin Mu. Aliasghar Marvi", "match": ["burhanuddin", "marvi"], "on_portal": True},
    {"its": "40160322", "name": "Burhanuddin Idresshussain Master", "match": ["burhanuddin", "master"], "on_portal": True},
    {"its": "40162143", "name": "Batool Shk Aliasghar Maimoon", "match": ["batool", "maimoon"], "on_portal": True},
    {"its": "40160347", "name": "Hussaina Hussain Patanwala", "match": ["hussaina", "patan"], "on_portal": True},
    {"its": "50488295", "name": "Insiya Mu. Shabbir Kerai", "match": ["kerai"], "on_portal": True},
    {"its": "40160113", "name": "Kumail Mufaddal Kapasi", "match": ["kumail", "kapasi"], "on_portal": True},
    {"its": "40160307", "name": "Taha Mu. Mufaddal Rassawala", "match": ["taha", "rassa"], "on_portal": True},
    {"its": "40184379", "name": "Zahra Mufaddal Hamid", "match": ["zahra", "hamid"], "on_portal": True},
    {"its": "50488279", "name": "Burhanuddin Ammar Dawoodi", "match": ["burhanuddin", "ammar", "dawoodi"], "on_portal": True},
    {"its": "40905655", "name": "Malikulashter Moiz Kapasi", "match": ["malikulashter", "kapasi"], "on_portal": True},
    {"its": "40160391", "name": "Insiya Yousuf Bhurya", "match": ["insiyah", "yousuf", "bhurya"], "on_portal": True},
    {"its": "50488258", "name": "Burhanuddin Abbas Mandviwala", "match": ["burhanuddin", "abbas", "mandvi"], "on_portal": True},
    {"its": "50181033", "name": "Saifuddin Hussain Multanwala", "match": ["saifuddin", "multan"], "on_portal": True},
    {"its": "40160343", "name": "Ruqaiyah Ali Asghar Hazari", "match": ["ruqaiyah", "hazari"], "on_portal": True},
    {"its": "40160310", "name": "Hussaina Mohammed Petiwala", "match": ["hussaina", "peti"], "on_portal": True},
    {"its": "50488256", "name": "Insiyah Mufaddal Gheewala", "match": ["insiyah", "ghee"], "on_portal": True},
    {"its": "50488270", "name": "Tasneem Shabbir Kutyanawala", "match": ["tasneem", "kutyana"], "on_portal": True},
]

# Quick lookups
ROSTER_BY_ITS = {s["its"]: s for s in ALL_STUDENTS_ROSTER}
IGNORED_STUDENT_NAMES = {"test_student"}


def _norm_name(name: str) -> str:
    """Lowercase and drop spaces/punctuation for robust name matching."""
    return "".join(c for c in str(name or "").lower() if c.isalnum())


def _match_student(full_name: str, its: Optional[str] = None) -> Optional[Dict[str, Any]]:
    if its and str(its).strip() in ROSTER_BY_ITS:
        return ROSTER_BY_ITS[str(its).strip()]
    n = _norm_name(full_name)
    for s in ALL_STUDENTS_ROSTER:
        if all(k in n for k in s["match"]):
            return s
    return None


def _write_row(ws, row_idx: int, values: List[Any]) -> None:
    # Always write "" (never None) so stale values from older runs are cleared
    for col, val in enumerate(values, start=1):
        ws.cell(row=row_idx, column=col, value="" if val is None else val)


def update_excel_file(
    evaluations: List[Dict[str, Any]],
    target_date: Optional[str] = None,
    output_path: Optional[Path] = None,
    dynamic_roster: bool = False,
) -> Path:
    """Rebuilds the target Daily Evaluation Excel file with valid students.

    Modes:
    - Default (Main School): matches against verified ALL_STUDENTS_ROSTER.
    - --dynamic-roster (After-School / Multi-Teacher): includes every Supabase student
      who has a valid numeric 8-digit ITS (ignoring test_student and missing ITS).
    """
    date_str = target_date or today_pkt()
    out_path = Path(output_path) if output_path else EXCEL_PATH
    out_path.parent.mkdir(parents=True, exist_ok=True)

    if EXCEL_PATH.exists():
        wb = openpyxl.load_workbook(EXCEL_PATH)
        ws = wb["Daily Evaluation"] if "Daily Evaluation" in wb.sheetnames else wb.active
        if ws.max_row > 1:
            ws.delete_rows(2, ws.max_row - 1)
        # Ensure Nizam header exists in column 10 even on pre-existing workbooks
        if str(ws.cell(row=1, column=10).value or "").strip().lower() != "nizam":
            ws.cell(row=1, column=10, value="Nizam")
    else:
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Daily Evaluation"
        _write_row(ws, 1, ["Date", "ITS", "Name", "Status", "Juz", "Juz Marks", "Surat", "Ayah", "Marks", "Nizam"])

    def ev_values(its: str, name: str, ev: Optional[Dict[str, Any]]) -> List[Any]:
        # User Rule: "no absences in any case" -> all students are present
        if ev:
            return [
                date_str,
                its,
                name,
                "present",
                ev.get("juz"),
                ev.get("juz_marks"),
                ev.get("surat"),
                ev.get("ayah"),
                ev.get("marks") or 8,
                ev.get("nizam") or "new",
            ]
        return [date_str, its, name, "present", None, None, None, None, 8, "new"]

    row_idx = 2
    present = 0
    skipped_not_on_portal: List[str] = []
    skipped_no_its: List[str] = []

    if dynamic_roster:
        print("\n-- Dynamic Roster Students (After-School / All Supabase Students with Valid ITS) --")
        seen_its: set[str] = set()
        for ev in evaluations:
            name = str(ev.get("full_name") or "").strip()
            if not name or name.lower() in IGNORED_STUDENT_NAMES:
                continue
            raw_its = str(ev.get("its") or "").split(".")[0].strip()
            if not (raw_its.isdigit() and len(raw_its) == 8):
                skipped_no_its.append(f"{name} (its='{raw_its}')")
                continue
            if raw_its in seen_its:
                continue
            seen_its.add(raw_its)

            vals = ev_values(raw_its, name, ev)
            present += 1
            if ev.get("juz") or ev.get("surat"):
                rec_juz = ev.get("juz") or "-"
                rec_marks = ev.get("juz_marks") or "-"
                rec_jadeed = f"{ev.get('surat')} Ayah {ev.get('ayah')}" if ev.get("surat") else "-"
                nz_tag = " [OLD NIZAM]" if ev.get("nizam") == "old" else ""
                print(f"  [+] {raw_its} {name}{nz_tag}: PRESENT | Murajat Juz: {rec_juz} (Marks: {rec_marks}) | Jadeed: {rec_jadeed}")
            else:
                print(f"  [+] {raw_its} {name}: PRESENT (no recitation today -> Murajaah will auto-select)")
            _write_row(ws, row_idx, vals)
            row_idx += 1
    else:
        # Index evaluations by student against verified Main School roster
        ev_by_its: Dict[str, Dict[str, Any]] = {}
        for ev in evaluations:
            if ev["full_name"].strip().lower() in IGNORED_STUDENT_NAMES:
                continue
            st_match = _match_student(ev["full_name"], ev.get("its"))
            if not st_match:
                skipped_no_its.append(ev["full_name"])
                continue

            its = st_match["its"]
            if not st_match.get("on_portal"):
                skipped_not_on_portal.append(f"{its} - {ev['full_name']}")
                continue

            ev_by_its[its] = ev

        print("\n-- Portal Students (in software and on website) --")
        portal_roster = [s for s in ALL_STUDENTS_ROSTER if s.get("on_portal")]
        for st in portal_roster:
            its = st["its"]
            ev = ev_by_its.get(its)
            vals = ev_values(its, st["name"], ev)
            present += 1
            if ev and (ev.get("juz") or ev.get("surat")):
                rec_juz = ev.get("juz") or "-"
                rec_marks = ev.get("juz_marks") or "-"
                rec_jadeed = f"{ev.get('surat')} Ayah {ev.get('ayah')}" if ev.get("surat") else "-"
                print(f"  [+] {its} {st['name']}: PRESENT | Murajat Juz: {rec_juz} (Marks: {rec_marks}) | Jadeed: {rec_jadeed}")
            else:
                print(f"  [+] {its} {st['name']}: PRESENT (no recitation today -> Murajaah will auto-select)")
            _write_row(ws, row_idx, vals)
            row_idx += 1

    if skipped_not_on_portal:
        print(f"\n-- Skipped {len(skipped_not_on_portal)} software students who are NOT on website portal --")
        for s in skipped_not_on_portal:
            print(f"  [~] {s}")

    if skipped_no_its:
        print(f"\n-- Skipped {len(skipped_no_its)} students with missing/invalid ITS --")
        for s in skipped_no_its[:50]:
            print(f"  [?] {s}")
        if len(skipped_no_its) > 50:
            print(f"  ... and {len(skipped_no_its) - 50} more.")

    wb.save(out_path)
    print(f"\n[OK] Saved {row_idx - 2} portal rows to {out_path.name} ({present} present, 0 absent)")
    return out_path


def save_software_roster_snapshot(
    target_date: Optional[str] = None,
    output_path: Optional[Path] = None,
) -> Path:
    """Save a complete read-only snapshot of all software students (with class, email,
    all-time latest Jadeed, and inferred Nizam) for reconciliation & Excel audit reports.
    """
    from . import syllabus

    date_str = target_date or today_pkt()
    out = Path(output_path) if output_path else (BASE_DIR / "state" / f"software_roster_{date_str}.json")
    out.parent.mkdir(parents=True, exist_ok=True)

    # Fetch students with class_name & email (graceful fallback if schema lacks optional columns)
    students = query_supabase("students", {"select": "id,full_name,its,class_name,email"})
    if not students:
        students = query_supabase("students", {"select": "id,full_name,its,email"})
    if not students:
        students = query_supabase("students", {"select": "id,full_name,its"})

    # Fetch all historical Jadeed entries in 1 paginated call (ascending so we can infer Nizam + latest)
    all_jadeed = query_supabase(
        "jadeed_entries",
        {
            "select": "student_id,surah_id,page_number,ayah_number,activity_date,created_at,surahs(number,name_en)",
            "order": "activity_date.asc,created_at.asc",
        },
        max_rows=20000,
    )

    surah_seq_by_st: Dict[str, List[int]] = {}
    latest_by_st: Dict[str, Dict[str, Any]] = {}
    for row in all_jadeed:
        sid = row.get("student_id")
        if not sid:
            continue
        s_obj = row.get("surahs") or {}
        if isinstance(s_obj, list):
            s_obj = s_obj[0] if s_obj else {}
        s_num = int(s_obj.get("number") or row.get("surah_id") or 0)
        if s_num:
            surah_seq_by_st.setdefault(sid, []).append(s_num)
        latest_by_st[sid] = {
            "surah_number": s_num,
            "surah_name": s_obj.get("name_en") or "",
            "page_number": row.get("page_number"),
            "ayah_number": row.get("ayah_number"),
            "activity_date": row.get("activity_date") or "",
        }

    all_murajat = query_supabase(
        "listening_sessions",
        {"select": "student_id,page_number", "mode": "eq.murajat"},
        max_rows=20000,
    )
    murajat_juz_by_st: Dict[str, List[int]] = {}
    for m in all_murajat:
        sid = m.get("student_id")
        p_num = m.get("page_number")
        if sid and p_num is not None:
            try:
                j_int = int(p_num)
                if 1 <= j_int <= 30:
                    murajat_juz_by_st.setdefault(sid, []).append(j_int)
            except (ValueError, TypeError):
                pass

    compiled = []
    for st in students:
        name = str(st.get("full_name") or "").strip()
        if not name or name.lower() in IGNORED_STUDENT_NAMES:
            continue
        raw_its = str(st.get("its") or "").split(".")[0].strip()
        sid = st["id"]
        compiled.append({
            "student_id": sid,
            "its": raw_its,
            "name": name,
            "class_name": str(st.get("class_name") or "").strip(),
            "email": str(st.get("email") or "").strip(),
            "nizam": syllabus.infer_nizam_from_surahs(
                surah_seq_by_st.get(sid, []),
                murajat_juz=murajat_juz_by_st.get(sid, []),
            ),
            "latest_jadeed": latest_by_st.get(sid),
        })

    payload = {
        "date": date_str,
        "generated_at": datetime.now(PKT_TZ).isoformat(),
        "student_count": len(compiled),
        "students": compiled,
    }
    out.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[OK] Saved software roster snapshot ({len(compiled)} students) to {out.name}")
    return out


def main():
    import argparse
    parser = argparse.ArgumentParser(description="Fetch today's evaluations from Supabase -> Daily_Evaluation.xlsx")
    parser.add_argument("--date", help="Target date in YYYY-MM-DD format (defaults to today in PKT)")
    parser.add_argument("--output", help="Optional output Excel path (defaults to data/Daily_Evaluation.xlsx)")
    parser.add_argument(
        "--dynamic-roster",
        action="store_true",
        help="Include all Supabase students with valid 8-digit ITS (for After-School / multi-teacher mode)",
    )
    parser.add_argument(
        "--snapshot-out",
        help="Optional path for software roster JSON snapshot (defaults to state/software_roster_<date>.json)",
    )
    args = parser.parse_args()

    evals = fetch_today_evaluations(args.date)
    out = Path(args.output) if args.output else None
    update_excel_file(evals, args.date, output_path=out, dynamic_roster=args.dynamic_roster)
    try:
        save_software_roster_snapshot(args.date, output_path=Path(args.snapshot_out) if args.snapshot_out else None)
    except Exception as e:
        print(f"[WARN] Could not save software roster snapshot (non-fatal): {e}")


if __name__ == "__main__":
    main()
