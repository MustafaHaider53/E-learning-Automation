# eLearning Quran Hifz Evaluation Automation

Automated daily evaluations for Mahad Al-Zahra eLearning Quran teacher portal using Playwright & Python.

## Features
- **Accurate Locators**: Locates each student card by ITS ID (`#arr_container<ITS>`).
- **Misri Quran Syllabus Progression**:
  - Implements the curriculum: **Sipara 30 down to 26 (backward)**, then **Sipara 1 up to 25 (forward)**.
  - Supports entering either **Surah + Ayah** or **Misri Mushaf Page (1-604)**.
- **Smart Jadeed Comparison (Forward vs Backward)**:
  - Compares the portal's *Previous Hifz Entered* with the Excel target using the syllabus sequence.
  - **If Web is Forward or Equal**: Automatically clicks **Skip** on Jadeed (no duplicate/backward entries).
  - **If Web is Backward**: Automatically advances Surah & Ayah to the target (**Max Jadeed**), rates stars, and submits.
- **Missing Student & Schedule Guards**:
  - If a student in Excel is not found on the portal: logs `NOT_FOUND_ON_PORTAL`, captures a screenshot, and moves to the next student without crashing.
  - If a "No class today" / "No class Found" alert appears: dismisses the dialog, logs `NO_CLASS_TODAY`, and continues smoothly.
- **All Attendance Conditions Supported**:
  - `present` (evaluates Murajaah & Jadeed)
  - `absent` (marks Absent + confirms popup)
  - `uzur` (marks Uzur + confirms popup)
  - `holiday` (marks Holiday + confirms popup)
- **Murajaah (Tasmee / Juz) Multi-Juz Support**:
  - Select one or multiple Juz (e.g., Juz 28, 29).
  - Assigns star rating (1 to 10 stars) per Juz.
  - Automatically clicks **Skip** if no Murajaah is recited.
- **Marhala Ikhtebaar Pending Detection**:
  - Automatically catches the system's "Marhala Ikhtebaar pending" popup and safely returns to the student list without errors.
  - Skips Jadeed entry if marked as `marhala_pending: yes`.
- **Jadeed Selection (Surah & Aayah)**:
  - Stepper adjusts the Aayah and Surah scroll selectors to match the target end Ayah.
  - Assigns star rating (1 to 10 stars).
  - Automatically clicks **Skip** if no Jadeed is recited.
- **Saved Session**:
  - Reuses your Chrome login session (`state/auth.json`) so you do not need to re-enter your password or handle repeated logins daily.
- **Dry-run Mode & Progress Tracking**:
  - Inspect everything before any browser action.
  - Generates detailed CSV reports in `reports/` with screenshot captures for any failed steps.

---

## Daily Usage

### 1. Fill your data
Use either Excel (`data/template.xlsx`) or CSV (`data/sample.csv`).

| Column | Description | Example |
|---|---|---|
| `date` | Evaluation date | `2026-11-09` |
| `its` | 8-digit ITS number | `40160362` |
| `name` | Student name | `Arwa bai Ujjainwala` |
| `status` | Attendance status | `present` / `absent` / `uzur` / `holiday` |
| `murajaah_juz` | Juz recited (comma separated for multiple) | `28` or `28, 29` |
| `murajaah_marks` | Stars (1-10) for Murajaah | `8` or `8, 9` |
| `jadeed_surat` | Surah name or number | `al-Qamar` or `54` |
| `jadeed_ayah` | Target end Ayah | `15` |
| `jadeed_marks` | Stars (1-10) for Jadeed | `8` |
| `marhala_pending`| `yes` or `no` | `no` |

### 2. Preview with Dry-Run
```bash
./run.sh --file data/template.xlsx --dry-run
```

### 3. Run the Evaluation
```bash
./run.sh --file data/template.xlsx
```

### 4. Retry Only Incomplete or Failed Students
```bash
./run.sh --file data/template.xlsx --only-failed
```

# E-learning-Automation
