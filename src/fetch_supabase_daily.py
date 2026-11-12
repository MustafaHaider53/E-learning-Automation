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


def update_excel_file(evaluations: List[Dict[str, Any]], target_date: Optional[str] = None) -> Path:
    """Rebuilds data/Daily_Evaluation.xlsx with only valid students.

    Per User Rules:
    1. Students present in software AND on the portal get written with their ITS for evaluation.
    2. Students in software who are NOT on the portal website are skipped from portal entry.
    3. Students who are NOT in software or whose ITS is missing are SKIPPED ENTIRELY (never marked absent).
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

    # Index evaluations by student
    ev_by_its: Dict[str, Dict[str, Any]] = {}
    skipped_not_on_portal: List[str] = []
    skipped_no_its: List[str] = []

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
            ]
        return [date_str, its, name, "present", None, None, None, None, 8]

    row_idx = 2
    present = 0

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
        print(f"\n-- Skipped {len(skipped_no_its)} students with missing ITS / not in software --")
        for s in skipped_no_its:
            print(f"  [?] {s}")

    wb.save(EXCEL_PATH)
    print(f"\n[OK] Saved {row_idx - 2} portal rows to {EXCEL_PATH.name} ({present} present, 0 absent)")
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
