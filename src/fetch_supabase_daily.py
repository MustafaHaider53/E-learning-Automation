"""
Fetch today's recitation records from Supabase and populate data/Daily_Evaluation.xlsx.
Matches each student by ITS ID or name, pulls Murajat (Juz + Marks) and Jadeed (Surah + Ayah + Marks),
and marks attendance (present / absent).
"""
from __future__ import annotations

import os
import sys
import json
import ssl
import urllib.request
import urllib.error
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional
import openpyxl

# Base Paths
BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
EXCEL_PATH = DATA_DIR / "Daily_Evaluation.xlsx"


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


def query_supabase(endpoint: str, params: Optional[Dict[str, str]] = None) -> List[Dict[str, Any]]:
    """Helper to query Supabase REST API via standard library urllib."""
    url, key = load_config()
    query_str = f"?{urllib.parse.urlencode(params)}" if params else ""
    full_url = f"{url}/rest/v1/{endpoint}{query_str}"

    req = urllib.request.Request(
        full_url,
        headers={
            "apikey": key,
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        },
    )
    ctx = ssl.create_default_context()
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


def fetch_today_evaluations(target_date: Optional[str] = None) -> List[Dict[str, Any]]:
    """
    Fetches all students, their Murajat listening sessions with marks,
    and Jadeed entries for the specified date.
    """
    date_str = target_date or str(date.today())
    print(f"[*] Querying Supabase for evaluations on date: {date_str}...")

    # 1. Fetch Students (with fallback if its column does not exist yet)
    students = query_supabase("students", {"select": "id,full_name,its"})
    if not students:
        students = query_supabase("students", {"select": "id,full_name"})

    if not students:
        print("[!] No students returned from Supabase.")
        return []

    # 2. Fetch today's listening sessions (ALL modes: murajat, juzulhali, ...)
    # Any session counts as attendance; only murajat sessions are entered as Murajaah Juz.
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
        for sess in st_murajat:
            p_num = sess.get("page_number")
            if p_num is not None:
                juz_list.append(int(p_num))
                # Calculate marks
                mc = sess.get("mistake_counts") or {}
                if isinstance(mc, list) and mc:
                    mc = mc[0]
                manual_m = mc.get("manual_marks")
                if manual_m is not None:
                    marks_list.append(max(1, min(10, int(round(float(manual_m))))))
                else:
                    talqeen = int(mc.get("talqeen") or 0)
                    calc_marks = max(1, min(10, int(round(10 - 0.5 * talqeen))))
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
            # Default jadeed marks to first murajat marks or 8
            jadeed_marks_val = marks_list[0] if marks_list else 8
        else:
            # Fallback to most recent historical Jadeed across all time
            # Enables the portal bot to advance if portal is behind the student's actual progress
            hist_jadeed = query_supabase(
                "jadeed_entries",
                {
                    "select": "id,surah_id,page_number,ayah_number,created_at,surahs(number,name_en)",
                    "student_id": f"eq.{st_id}",
                    "order": "activity_date.desc,created_at.desc",
                    "limit": "1",
                },
            )
            if hist_jadeed:
                h = hist_jadeed[0]
                surah_data = h.get("surahs") or {}
                surat_val = surah_data.get("name_en") or surah_data.get("number")
                ayah_val = h.get("ayah_number")
                jadeed_marks_val = marks_list[0] if marks_list else 8

        records.append({
            "student_id": st_id,
            "full_name": full_name,
            "its": its,
            "status": "present" if has_activity else "absent",
            "juz": juz_str,
            "juz_marks": juz_marks_str,
            "surat": surat_val,
            "ayah": ayah_val,
            "marks": jadeed_marks_val,
        })

    return records


# Portal roster: the 18 students on the eLearning portal (ITS + portal name + keywords
# used to match the Supabase full_name, since Supabase has no ITS column).
STUDENT_NAME_KEYWORDS = [
    {"its": "40160362", "name": "Arwa bai Ujjainwala", "match": ["arwa", "ujjain"]},
    {"its": "50183694", "name": "Amatullah bai Ujjainwala", "match": ["amatullah", "ujjain"]},
    {"its": "50488272", "name": "Amatullah bai Darugarwala", "match": ["amatullah", "darugar"]},
    {"its": "50183034", "name": "Burhanuddin bhai Ujjainwala", "match": ["burhanuddin", "hamza", "ujjain"]},
    {"its": "40160376", "name": "Burhanuddin Bhai Burhani", "match": ["burhanuddin", "murtaza", "burhani"]},
    {"its": "40914078", "name": "Burhanuddin Bhai Burhani", "match": ["burhanuddin", "moiz", "burhani"]},
    {"its": "50172041", "name": "Burhanuddin bhai Marvi", "match": ["burhanuddin", "marvi"]},
    {"its": "40160322", "name": "Burhanuddin bhai Master", "match": ["burhanuddin", "master"]},
    {"its": "40162143", "name": "Batool Bai Maimoon", "match": ["batool", "maimoon"]},
    {"its": "40160347", "name": "Hussaina bai Patanwala", "match": ["hussaina", "patan"]},
    {"its": "40476180", "name": "Insiyah Bai Haryanawala", "match": ["insiyah", "haryana"]},
    {"its": "40909321", "name": "Insiyah bai Rajkotwala", "match": ["insiyah", "rajkot"]},
    {"its": "50488295", "name": "Insiya bai Kerai", "match": ["insiya", "kerai"]},
    {"its": "40160113", "name": "Kumail bhai Kapasi", "match": ["kumail", "kapasi"]},
    {"its": "50497904", "name": "Maria bai Rasheed", "match": ["maria", "rasheed"]},
    {"its": "40160307", "name": "Taha Bhai Rassawala", "match": ["taha", "rassa"]},
    {"its": "40904425", "name": "Zahra bai Junagadhwala", "match": ["zahra", "junagadh"]},
    {"its": "40184379", "name": "Zahra bai Teraiwala", "match": ["zahra", "terai"]},
]

# Supabase students to ignore entirely (test accounts etc.)
IGNORED_STUDENT_NAMES = {"test_student"}


def _norm_name(name: str) -> str:
    """Lowercase and drop spaces so 'Ujjain Wala' matches 'ujjain'."""
    return "".join(str(name or "").lower().split())


def _match_roster(full_name: str) -> Optional[Dict[str, Any]]:
    n = _norm_name(full_name)
    for kw in STUDENT_NAME_KEYWORDS:
        if all(k in n for k in kw["match"]):
            return kw
    return None


def _write_row(ws, row_idx: int, values: List[Any]) -> None:
    # Always write "" (never None) so stale values from older runs are cleared
    for col, val in enumerate(values, start=1):
        ws.cell(row=row_idx, column=col, value="" if val is None else val)


def update_excel_file(evaluations: List[Dict[str, Any]], target_date: Optional[str] = None) -> Path:
    """Rebuilds data/Daily_Evaluation.xlsx with ALL Supabase students for the day.

    - Students matched to the portal roster get their ITS (the bot will enter them).
    - Supabase students not on the portal roster are listed with an EMPTY ITS
      (kept for visibility; the loader skips rows without ITS).
    - Portal roster students not found in Supabase are listed as absent.
    """
    date_str = target_date or str(date.today())

    if not EXCEL_PATH.exists():
        print(f"[ERROR] Template Excel not found at {EXCEL_PATH}")
        sys.exit(1)

    wb = openpyxl.load_workbook(EXCEL_PATH)
    ws = wb["Daily Evaluation"]

    # Clear all previous data rows (keep header in row 1)
    if ws.max_row > 1:
        ws.delete_rows(2, ws.max_row - 1)

    roster_hits: Dict[str, Dict[str, Any]] = {}
    unmapped: List[Dict[str, Any]] = []

    for ev in evaluations:
        if ev["full_name"].strip().lower() in IGNORED_STUDENT_NAMES:
            continue
        its = ev.get("its") or ""
        kw = None
        if its:
            kw = next((k for k in STUDENT_NAME_KEYWORDS if k["its"] == its), None)
        if not kw:
            kw = _match_roster(ev["full_name"])
        if kw and kw["its"] not in roster_hits:
            roster_hits[kw["its"]] = ev
        else:
            unmapped.append(ev)

    def ev_values(its: str, name: str, ev: Dict[str, Any]) -> List[Any]:
        if ev["status"] == "present":
            return [date_str, its, name, "present", ev["juz"], ev["juz_marks"],
                    ev["surat"], ev["ayah"], ev["marks"]]
        return [date_str, its, name, "absent", None, None, None, None, None]

    row_idx = 2
    present = absent = 0

    print("\n-- Portal students (will be entered on the website) --")
    for kw in STUDENT_NAME_KEYWORDS:
        ev = roster_hits.get(kw["its"])
        if ev:
            vals = ev_values(kw["its"], kw["name"], ev)
            if ev["status"] == "present":
                present += 1
                print(f"  [+] {kw['its']} {kw['name']} ({ev['full_name']}): PRESENT | Juz: {ev['juz']} (Marks: {ev['juz_marks']}) | Jadeed: {ev['surat']} Ayah {ev['ayah']}")
            else:
                absent += 1
                print(f"  [-] {kw['its']} {kw['name']} ({ev['full_name']}): ABSENT (no recitation recorded)")
        else:
            vals = [date_str, kw["its"], kw["name"], "absent", None, None, None, None, None]
            absent += 1
            print(f"  [?] {kw['its']} {kw['name']}: Not found in Supabase (marked absent)")
        _write_row(ws, row_idx, vals)
        row_idx += 1

    if unmapped:
        print("\n-- Supabase students NOT on portal roster (listed, no ITS -> not entered) --")
        for ev in sorted(unmapped, key=lambda e: e["full_name"]):
            _write_row(ws, row_idx, ev_values("", ev["full_name"], ev))
            row_idx += 1
            tag = "PRESENT" if ev["status"] == "present" else "ABSENT"
            print(f"  [~] {ev['full_name']}: {tag} | Juz: {ev['juz']} | Jadeed: {ev['surat']} Ayah {ev['ayah']}")

    wb.save(EXCEL_PATH)
    print(f"\n[OK] Saved {row_idx - 2} rows to {EXCEL_PATH.name} "
          f"(portal: {present} present / {absent} absent, not on portal: {len(unmapped)})")
    return EXCEL_PATH


def main():
    import argparse
    parser = argparse.ArgumentParser(description="Fetch today's evaluations from Supabase -> Daily_Evaluation.xlsx")
    parser.add_argument("--date", help="Target date in YYYY-MM-DD format (defaults to today)")
    args = parser.parse_args()

    evals = fetch_today_evaluations(args.date)
    update_excel_file(evals, args.date)


if __name__ == "__main__":
    main()
