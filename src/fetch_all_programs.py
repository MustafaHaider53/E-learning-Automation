"""
Unified Multi-Program Fetcher for MSB eLearning Automation.

Fetches today's recitation records from ALL configured Supabase programs:
  - Mukhayyam      (SUPABASE_URL / SUPABASE_KEY)
  - After-School   (AFTER_SCHOOL_SUPABASE_URL / AFTER_SCHOOL_SUPABASE_KEY)
  - Atfaal         (ATFAAL_SUPABASE_URL / ATFAAL_SUPABASE_KEY)
  - Inter-School   (INTER_SCHOOL_SUPABASE_URL / INTER_SCHOOL_SUPABASE_KEY)

Intelligently merges students who appear in more than one program (by 8-digit ITS):
  - Combines today's Murajat Siparas/marks without duplicating Juz
  - Keeps the more advanced Jadeed progress (respecting Old vs New Nizam)
  - Tags each student's program(s) in the unified software roster snapshot so the
    single 8-tab Audit Excel has zero false cross-program 'Portal Only' noise.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from . import fetch_supabase_daily as fsd
from . import syllabus

ROOT = Path(__file__).resolve().parent.parent

PROGRAMS = [
    ("Mukhayyam", "SUPABASE_URL", "SUPABASE_KEY"),
    ("After-School", "AFTER_SCHOOL_SUPABASE_URL", "AFTER_SCHOOL_SUPABASE_KEY"),
    ("Atfaal", "ATFAAL_SUPABASE_URL", "ATFAAL_SUPABASE_KEY"),
    ("Inter-School", "INTER_SCHOOL_SUPABASE_URL", "INTER_SCHOOL_SUPABASE_KEY"),
]


def _parse_int_list(val: Any) -> list[int]:
    if not val:
        return []
    out: list[int] = []
    for part in str(val).split(","):
        p = part.strip()
        if not p:
            continue
        try:
            out.append(int(float(p)))
        except ValueError:
            pass
    return out


def _pick_more_advanced_jadeed(a: dict[str, Any], b: dict[str, Any], nizam: str) -> dict[str, Any]:
    """Return whichever record ('a' or 'b') has further-ahead Jadeed progress."""
    has_a = bool(a.get("surat") and a.get("ayah"))
    has_b = bool(b.get("surat") and b.get("ayah"))
    if has_a and not has_b:
        return a
    if has_b and not has_a:
        return b
    if not has_a and not has_b:
        return a
    try:
        cmp = syllabus.compare_progress(
            a["surat"], int(a["ayah"]), b["surat"], int(b["ayah"]), nizam=nizam
        )
        # cmp > 0 means a is ahead of b; cmp < 0 means b is ahead of a
        return a if cmp >= 0 else b
    except Exception:
        return a


def _merge_eval_records(existing: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    """Merge two program records for the same 8-digit ITS."""
    merged = dict(existing)

    # Preserve Old Nizam if either program inferred 'old'
    nizam = "old" if (existing.get("nizam") == "old" or incoming.get("nizam") == "old") else "new"
    merged["nizam"] = nizam

    # Combine today's Murajat Juz + Marks (deduplicated by Juz)
    juz_map: dict[int, int] = {}
    for rec in (existing, incoming):
        j_list = _parse_int_list(rec.get("juz"))
        m_list = _parse_int_list(rec.get("juz_marks"))
        for i, j in enumerate(j_list):
            m = m_list[i] if i < len(m_list) else 8
            if j not in juz_map:
                juz_map[j] = m

    if juz_map:
        merged["juz"] = ", ".join(str(j) for j in juz_map.keys())
        merged["juz_marks"] = ", ".join(str(m) for m in juz_map.values())
    else:
        merged["juz"] = None
        merged["juz_marks"] = None

    # Keep the further-ahead Jadeed between the two programs
    winner = _pick_more_advanced_jadeed(existing, incoming, nizam)
    merged["surat"] = winner.get("surat")
    merged["ayah"] = winner.get("ayah")
    merged["marks"] = winner.get("marks") if (winner.get("marks") and int(winner["marks"]) >= 8) else (random.choice([8, 9]) if merged["surat"] else None)

    return merged


def _merge_snapshot_student(existing: dict[str, Any], incoming: dict[str, Any], prog_name: str) -> dict[str, Any]:
    """Merge two software roster snapshot rows for the same 8-digit ITS."""
    merged = dict(existing)
    progs = list(existing.get("programs") or [])
    if prog_name not in progs:
        progs.append(prog_name)
    merged["programs"] = progs

    cls_base = existing.get("raw_class_name") or incoming.get("class_name") or ""
    merged["raw_class_name"] = cls_base
    prog_tag = " + ".join(progs)
    merged["class_name"] = f"[{prog_tag}] {cls_base}".strip() if cls_base else f"[{prog_tag}]"

    if not merged.get("email") and incoming.get("email"):
        merged["email"] = incoming["email"]

    nizam = "old" if (existing.get("nizam") == "old" or incoming.get("nizam") == "old") else "new"
    merged["nizam"] = nizam

    lj_a = existing.get("latest_jadeed")
    lj_b = incoming.get("latest_jadeed")
    if lj_b and not lj_a:
        merged["latest_jadeed"] = lj_b
    elif lj_a and lj_b:
        try:
            cmp = syllabus.compare_progress(
                lj_a.get("surah_number") or lj_a.get("surah_name"),
                int(lj_a.get("ayah_number") or 1),
                lj_b.get("surah_number") or lj_b.get("surah_name"),
                int(lj_b.get("ayah_number") or 1),
                nizam=nizam,
            )
            if cmp < 0:
                merged["latest_jadeed"] = lj_b
        except Exception:
            pass
    return merged


def main() -> int:
    ap = argparse.ArgumentParser(description="Fetch and merge today's evaluations across ALL configured Supabase programs")
    ap.add_argument("--date", default="", help="Target date YYYY-MM-DD (defaults to today in PKT)")
    ap.add_argument("--output", type=Path, default=ROOT / "data" / "Daily_Evaluation_All.xlsx")
    ap.add_argument("--snapshot-out", type=Path, default=None)
    args = ap.parse_args()

    date_str = args.date.strip() or fsd.today_pkt()
    snapshot_out = args.snapshot_out or (ROOT / "state" / f"software_roster_all_{date_str}.json")

    merged_evals_by_its: dict[str, dict[str, Any]] = {}
    merged_snap_by_its: dict[str, dict[str, Any]] = {}
    snap_no_its: list[dict[str, Any]] = []
    active_programs: list[str] = []

    for prog_name, url_env, key_env in PROGRAMS:
        url = (os.getenv(url_env) or "").strip()
        key = (os.getenv(key_env) or "").strip()
        if not url or not key:
            print(f"[SKIP] {prog_name}: {url_env}/{key_env} not configured.")
            continue

        print(f"\n============================================================")
        print(f"[*] Fetching program: {prog_name} ({date_str})")
        print(f"============================================================")
        os.environ["SUPABASE_URL"] = url
        os.environ["SUPABASE_KEY"] = key
        fsd.SUPABASE_URL = url
        fsd.SUPABASE_KEY = key

        evals = fsd.fetch_today_evaluations(date_str)
        active_programs.append(prog_name)

        added_p = 0
        merged_p = 0
        for rec in evals:
            its = str(rec.get("its") or "").split(".")[0].strip()
            if not (its.isdigit() and len(its) == 8):
                continue
            if its in merged_evals_by_its:
                merged_evals_by_its[its] = _merge_eval_records(merged_evals_by_its[its], rec)
                merged_p += 1
            else:
                merged_evals_by_its[its] = dict(rec)
                added_p += 1
        print(f"[OK] {prog_name}: {len(evals)} fetched ({added_p} unique ITS added, {merged_p} overlapped & merged)")

        # Also save per-program snapshot and merge into unified snapshot
        prog_slug = prog_name.lower().replace(" ", "-")
        prog_snap_path = ROOT / "state" / f"software_roster_{prog_slug}_{date_str}.json"
        try:
            fsd.save_software_roster_snapshot(date_str, output_path=prog_snap_path)
            snap_data = json.loads(prog_snap_path.read_text(encoding="utf-8"))
            for st in snap_data.get("students") or []:
                its = str(st.get("its") or "").strip()
                if its.isdigit() and len(its) == 8:
                    if its in merged_snap_by_its:
                        merged_snap_by_its[its] = _merge_snapshot_student(merged_snap_by_its[its], st, prog_name)
                    else:
                        cls_base = str(st.get("class_name") or "").strip()
                        entry = dict(st)
                        entry["programs"] = [prog_name]
                        entry["raw_class_name"] = cls_base
                        entry["class_name"] = f"[{prog_name}] {cls_base}".strip() if cls_base else f"[{prog_name}]"
                        merged_snap_by_its[its] = entry
                else:
                    entry = dict(st)
                    entry["programs"] = [prog_name]
                    cls_base = str(st.get("class_name") or "").strip()
                    entry["class_name"] = f"[{prog_name}] {cls_base}".strip() if cls_base else f"[{prog_name}]"
                    snap_no_its.append(entry)
        except Exception as exc:
            print(f"[WARN] Could not build snapshot for {prog_name}: {exc}")

    if not active_programs:
        print("[ERROR] No Supabase program credentials configured!")
        return 1

    all_evals = sorted(merged_evals_by_its.values(), key=lambda r: (r.get("full_name") or "").lower())
    fsd.update_excel_file(all_evals, date_str, output_path=args.output, dynamic_roster=True)

    all_snap_students = sorted(merged_snap_by_its.values(), key=lambda r: (r.get("name") or "").lower()) + snap_no_its
    snapshot_out.parent.mkdir(parents=True, exist_ok=True)
    snapshot_payload = {
        "date": date_str,
        "programs": active_programs,
        "generated_at": datetime.now(fsd.PKT_TZ).isoformat(),
        "student_count": len(all_snap_students),
        "students": all_snap_students,
    }
    snapshot_out.write_text(json.dumps(snapshot_payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\n[OK] Unified Run Ready! Programs: {', '.join(active_programs)}")
    print(f"[OK] Total unique students with valid ITS in Excel: {len(all_evals)} -> {args.output}")
    print(f"[OK] Unified software roster snapshot ({len(all_snap_students)} students) -> {snapshot_out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
