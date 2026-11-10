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

    # 2. Fetch today's listening sessions (Murajat)
    sessions = query_supabase(
        "listening_sessions",
        {
            "select": "id,student_id,mode,page_number,mistake_counts(manual_marks,talqeen,is_zero_marks)",
            "activity_date": f"eq.{date_str}",
            "mode": "eq.murajat",
        },
    )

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

        has_activity = bool(st_murajat or st_jadeed or is_no_jadeed)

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


# Fallback Name Matching Keywords for the 18 Class Students
STUDENT_NAME_KEYWORDS = [
    {"its": "40160362", "match": ["arwa", "ujjain"]},
    {"its": "50183694", "match": ["amatullah", "ujjain"]},
    {"its": "50488272", "match": ["amatullah", "darugar"]},
    {"its": "50183034", "match": ["burhanuddin", "hamza", "ujjain"]},
    {"its": "40160376", "match": ["burhanuddin", "murtaza", "burhani"]},
    {"its": "40914078", "match": ["burhanuddin", "moiz", "burhani"]},
    {"its": "50172041", "match": ["burhanuddin", "marvi"]},
    {"its": "40160322", "match": ["burhanuddin", "master"]},
    {"its": "40162143", "match": ["batool", "maimoon"]},
    {"its": "40160347", "match": ["hussaina", "patan"]},
    {"its": "40476180", "match": ["insiyah", "haryana"]},
    {"its": "40909321", "match": ["insiyah", "rajkot"]},
    {"its": "50488295", "match": ["insiya", "kerai"]},
    {"its": "40160113", "match": ["kumail", "kapasi"]},
    {"its": "50497904", "match": ["maria", "rasheed"]},
    {"its": "40160307", "match": ["taha", "rassa"]},
    {"its": "40904425", "match": ["zahra", "junagadh"]},
    {"its": "40184379", "match": ["zahra", "terai"]},
]


def update_excel_file(evaluations: List[Dict[str, Any]], target_date: Optional[str] = None) -> Path:
    """Updates data/Daily_Evaluation.xlsx with today's evaluations."""
    date_str = target_date or str(date.today())

    if not EXCEL_PATH.exists():
        print(f"[ERROR] Template Excel not found at {EXCEL_PATH}")
        sys.exit(1)

    wb = openpyxl.load_workbook(EXCEL_PATH)
    ws = wb["Daily Evaluation"]

    # Index evaluations by ITS and by keywords
    by_its = {r["its"]: r for r in evaluations if r.get("its")}

    updated_count = 0
    # Iterate through rows in sheet (Row 1 is header)
    for row_idx in range(2, ws.max_row + 1):
        cell_its = str(ws.cell(row=row_idx, column=2).value or "").strip()
        cell_name = str(ws.cell(row=row_idx, column=3).value or "").strip()

        if not cell_its:
            continue

        # Find matching student record
        matched_record = by_its.get(cell_its)

        if not matched_record:
            # Try fuzzy keyword match
            c_name_lower = cell_name.lower()
            for kw in STUDENT_NAME_KEYWORDS:
                if kw["its"] == cell_its or all(k in c_name_lower for k in kw["match"]):
                    # Match against evaluations by name
                    for ev in evaluations:
                        ev_name = ev["full_name"].lower()
                        if all(k in ev_name for k in kw["match"]):
                            matched_record = ev
                            break
                    if matched_record:
                        break

        # Set date (Col 1)
        ws.cell(row=row_idx, column=1, value=date_str)

        if matched_record:
            updated_count += 1
            status = matched_record["status"]
            ws.cell(row=row_idx, column=4, value=status)

            if status == "present":
                ws.cell(row=row_idx, column=5, value=matched_record["juz"] or "")
                ws.cell(row=row_idx, column=6, value=matched_record["juz_marks"] or "")
                ws.cell(row=row_idx, column=7, value=matched_record["surat"] or "")
                ws.cell(row=row_idx, column=8, value=matched_record["ayah"] or "")
                ws.cell(row=row_idx, column=9, value=matched_record["marks"] or "")
                print(f"  [+] {cell_its} {cell_name}: PRESENT | Juz: {matched_record['juz']} (Marks: {matched_record['juz_marks']}) | Jadeed: {matched_record['surat']} Ayah {matched_record['ayah']}")
            else:
                ws.cell(row=row_idx, column=5, value=None)
                ws.cell(row=row_idx, column=6, value=None)
                ws.cell(row=row_idx, column=7, value=None)
                ws.cell(row=row_idx, column=8, value=None)
                ws.cell(row=row_idx, column=9, value=None)
                print(f"  [-] {cell_its} {cell_name}: ABSENT (No recitation recorded today)")
        else:
            # Student not in Supabase, mark absent as safe default
            ws.cell(row=row_idx, column=4, value="absent")
            ws.cell(row=row_idx, column=5, value=None)
            ws.cell(row=row_idx, column=6, value=None)
            ws.cell(row=row_idx, column=7, value=None)
            ws.cell(row=row_idx, column=8, value=None)
            ws.cell(row=row_idx, column=9, value=None)
            print(f"  [?] {cell_its} {cell_name}: Not found in Supabase (marked absent)")

    wb.save(EXCEL_PATH)
    print(f"\n[OK] Successfully saved {updated_count} student evaluations to {EXCEL_PATH.name}")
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
