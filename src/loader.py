"""Load the daily data file (xlsx/csv) and validate every row before the browser opens."""
from __future__ import annotations

import csv
import random
from datetime import date
from pathlib import Path
from typing import Any

from . import surahs
from .models import JuzEvaluation, Status, StudentRecord


def _read_rows(path: Path) -> list[dict[str, str]]:
    if path.suffix.lower() == ".csv":
        with path.open(newline="", encoding="utf-8-sig") as f:
            return [{(k or "").strip().lower(): (v or "").strip() for k, v in r.items() if k}
                    for r in csv.DictReader(f)]
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook
        ws = load_workbook(path, data_only=True).active
        it = ws.iter_rows(values_only=True)
        header = [str(h or "").strip().lower() for h in next(it)]
        rows = []
        for vals in it:
            if all(v in (None, "") for v in vals):
                continue
            rows.append({h: ("" if v is None else str(v).strip()) for h, v in zip(header, vals) if h})
        return rows
    raise ValueError(f"Unsupported file type: {path.suffix}")


def _to_bool(v: Any) -> bool:
    return str(v or "").strip().lower() in ("yes", "y", "true", "1", "pending")


def _get_field(row: dict[str, str], *aliases: str) -> str:
    for a in aliases:
        if a in row and row[a] != "":
            return row[a]
    return ""


def load(path: Path, cfg: dict, default_date: str | None = None
         ) -> tuple[list[StudentRecord], list[str]]:
    """Return (valid_records, errors). Tolerant to empty optional columns."""
    vcfg = cfg.get("validation", {})
    mmin, mmax = vcfg.get("marks_min", 1), vcfg.get("marks_max", 10)
    its_len = vcfg.get("its_length", 8)

    records: list[StudentRecord] = []
    errors: list[str] = []
    seen_its: set[str] = set()
    fallback_date = default_date or str(date.today())

    for i, r in enumerate(_read_rows(path), start=2):
        errs: list[str] = []
        its = _get_field(r, "its", "its_id", "its number", "id").split(".")[0].strip()
        name = _get_field(r, "name", "student_name", "student").strip()
        date_str = _get_field(r, "date").strip() or fallback_date
        tag = f"Row {i} ({name or its or '?'})"

        if not its:
            # Completely blank row or empty ITS, skip
            continue

        if not its.isdigit():
            errs.append(f"ITS '{its}' is not numeric")
        elif its_len and len(its) != its_len:
            errs.append(f"ITS '{its}' must be {its_len} digits")
        elif its in seen_its:
            errs.append(f"Duplicate ITS {its} in file")
        seen_its.add(its)

        raw_status = _get_field(r, "status", "attendance").strip()
        if not raw_status:
            # If status column is empty, default to present
            status = Status.PRESENT
        else:
            try:
                status = Status.parse(raw_status)
            except ValueError as e:
                errs.append(str(e))
                status = Status.PRESENT

        marhala_pending = _to_bool(_get_field(r, "marhala_pending", "marhala", "pending"))
        raw_nizam = _get_field(r, "nizam").strip().lower()
        nizam = "old" if raw_nizam == "old" else "new"
        remarks = _get_field(r, "remarks", "notes").strip()

        rec = StudentRecord(
            row=i, date=date_str, its=its, name=name,
            status=status, marhala_pending=marhala_pending, nizam=nizam, remarks=remarks
        )

        # Murajaah / Tasmee parsing (Juz)
        raw_juz = _get_field(r, "juz", "murajaah_juz", "tasmee_juz").strip()
        raw_marks = _get_field(r, "juz_marks", "murajaah_marks", "tasmee_marks", "tasmee").strip()

        if status == Status.PRESENT:
            if raw_juz:
                juz_parts = [p.strip() for p in raw_juz.replace(";", ",").split(",") if p.strip()]
                mark_parts = [p.strip() for p in raw_marks.replace(";", ",").split(",") if p.strip()]
                # If marks empty, default to 8
                if not mark_parts:
                    mark_parts = ["8"] * len(juz_parts)
                # If one mark given for multiple juz, apply to all
                elif len(mark_parts) == 1 and len(juz_parts) > 1:
                    mark_parts = mark_parts * len(juz_parts)

                if len(juz_parts) != len(mark_parts):
                    errs.append(f"Count of juz ({len(juz_parts)}) does not match marks ({len(mark_parts)})")
                else:
                    for j_str, m_str in zip(juz_parts, mark_parts):
                        try:
                            j_val = int(float(j_str))
                            m_val = int(float(m_str))
                            if not (1 <= j_val <= 30):
                                errs.append(f"Juz '{j_val}' out of range (1-30)")
                            elif not (mmin <= m_val <= mmax):
                                errs.append(f"Juz marks {m_val} out of range ({mmin}-{mmax})")
                            else:
                                rec.murajaah.append(JuzEvaluation(juz=j_val, marks=m_val))
                        except ValueError:
                            errs.append(f"Invalid juz/marks number in '{j_str}' / '{m_str}'")

            # Jadeed parsing
            surat_raw = _get_field(r, "surat", "surah", "jadeed_surat").strip()
            ayah_raw = _get_field(r, "ayah", "ayat", "jadeed_ayah", "jadeed_to_ayat").strip()
            page_raw = _get_field(r, "page", "jadeed_page", "mushaf_page").strip()
            j_marks_raw = _get_field(r, "marks", "jadeed_marks", "jadeed_mark").strip()

            if page_raw:
                try:
                    p_val = int(float(page_raw))
                    if 1 <= p_val <= 604:
                        rec.jadeed_page = p_val
                        if not surat_raw:
                            from . import syllabus
                            s_no = syllabus.get_surah_for_page(p_val)
                            surat_raw = str(s_no)
                    else:
                        errs.append(f"Misri mushaf page {p_val} out of range (1-604)")
                except ValueError:
                    errs.append(f"Invalid page number '{page_raw}'")

            if surat_raw or ayah_raw:
                if marhala_pending:
                    # If user manually marked marhala pending, jadeed is skipped
                    pass
                else:
                    s_res = surahs.resolve(surat_raw)
                    if not s_res:
                        errs.append(f"Unknown Surah '{surat_raw}'")
                    else:
                        rec.jadeed_surat_no, rec.jadeed_surat, ayah_count = s_res
                        if ayah_raw:
                            try:
                                a_val = int(float(ayah_raw))
                                if not (1 <= a_val <= ayah_count):
                                    errs.append(f"Ayah {a_val} invalid for {rec.jadeed_surat} (1-{ayah_count})")
                                else:
                                    rec.jadeed_ayah = a_val
                            except ValueError:
                                errs.append(f"Invalid Jadeed ayah '{ayah_raw}'")

                        if j_marks_raw:
                            try:
                                j_m = int(float(j_marks_raw))
                                if not (mmin <= j_m <= mmax):
                                    errs.append(f"Jadeed marks {j_m} out of range ({mmin}-{mmax})")
                                else:
                                    # Enforce minimum 8★ for Jadeed (never below 8)
                                    rec.jadeed_marks = j_m if j_m >= 8 else random.choice([8, 9])
                            except ValueError:
                                errs.append(f"Invalid Jadeed marks '{j_marks_raw}'")
                        else:
                            # Never copy Murajat marks into Jadeed; default to 8 or 9
                            rec.jadeed_marks = random.choice([8, 9])
        else:
            # Absent / Holiday / Uzur
            pass

        if errs:
            errors.extend(f"{tag}: {e}" for e in errs)
        else:
            records.append(rec)

    return records, errors
