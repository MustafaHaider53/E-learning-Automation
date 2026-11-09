"""Misri Quran Mushaf Syllabus Engine.

Curriculum progression:
  Phase 1: Sipara 30 down to Sipara 26 (Surah 114 An-Naas down to Surah 46 Al-Ahqaf).
  Phase 2: Sipara 1 up to Sipara 25 (Surah 1 Al-Fatiha up to Surah 45 Al-Jathiyah).

Within each Surah, Ayahs run 1 to N.
Assigns every (Surah, Ayah) a monotonic Syllabus Rank in [1 .. 6236].
"""
from __future__ import annotations

import re
from typing import Tuple

from . import surahs

# 114 down to 46 (69 surahs)
PHASE_1_SURAHS: list[int] = list(range(114, 45, -1))
# 1 up to 45 (45 surahs)
PHASE_2_SURAHS: list[int] = list(range(1, 46))

# Full 114 surahs in curriculum order
SYLLABUS_ORDER: list[int] = PHASE_1_SURAHS + PHASE_2_SURAHS

# Lookup: surah number -> position in SYLLABUS_ORDER (0 .. 113)
SURAH_SYLLABUS_INDEX: dict[int, int] = {s: i for i, s in enumerate(SYLLABUS_ORDER)}

# Map surah number -> ayah count
SURAH_AYAH_COUNTS: dict[int, int] = {n: count for n, _, count in surahs.SURAHS}

# Cumulative ayah offset before each surah in syllabus order
_OFFSETS: dict[int, int] = {}
_cum = 0
for _s in SYLLABUS_ORDER:
    _OFFSETS[_s] = _cum
    _cum += SURAH_AYAH_COUNTS[_s]

TOTAL_AYAHS_IN_SYLLABUS = _cum  # 6236

# Misri Mushaf start page of each surah (standard 604-page Amiri/Medina layout)
SURAH_START_PAGE: dict[int, int] = {
    1: 1, 2: 2, 3: 50, 4: 77, 5: 106, 6: 128, 7: 151, 8: 177, 9: 187, 10: 208,
    11: 221, 12: 235, 13: 249, 14: 255, 15: 262, 16: 267, 17: 282, 18: 293, 19: 305, 20: 312,
    21: 322, 22: 332, 23: 342, 24: 350, 25: 359, 26: 367, 27: 377, 28: 385, 29: 396, 30: 404,
    31: 411, 32: 415, 33: 418, 34: 428, 35: 434, 36: 440, 37: 446, 38: 453, 39: 458, 40: 467,
    41: 477, 42: 483, 43: 489, 44: 496, 45: 499, 46: 502, 47: 507, 48: 511, 49: 515, 50: 518,
    51: 520, 52: 523, 53: 526, 54: 528, 55: 531, 56: 534, 57: 537, 58: 542, 59: 545, 60: 549,
    61: 551, 62: 553, 63: 554, 64: 556, 65: 558, 66: 560, 67: 562, 68: 564, 69: 566, 70: 568,
    71: 570, 72: 572, 73: 574, 74: 575, 75: 577, 76: 578, 77: 580, 78: 582, 79: 583, 80: 585,
    81: 586, 82: 587, 83: 587, 84: 589, 85: 590, 86: 591, 87: 591, 88: 592, 89: 593, 90: 594,
    91: 595, 92: 595, 93: 596, 94: 596, 95: 597, 96: 597, 97: 598, 98: 598, 99: 599, 100: 599,
    101: 600, 102: 600, 103: 601, 104: 601, 105: 601, 106: 602, 107: 602, 108: 602, 109: 603, 110: 603,
    111: 603, 112: 604, 113: 604, 114: 604
}


def syllabus_rank(surah: int | str, ayah: int | str) -> int:
    """Return monotonic rank 1..6236 for (surah, ayah) in syllabus progression."""
    s_res = surahs.resolve(surah)
    if not s_res:
        raise ValueError(f"Unknown surah: {surah}")
    s_num, _, count = s_res
    a_num = int(ayah)
    a_num = max(1, min(a_num, count))
    return _OFFSETS[s_num] + a_num


def get_surah_for_page(page: int) -> int:
    """Return the surah number for a given 604-page Misri Mushaf page."""
    p = max(1, min(int(page), 604))
    candidate = 1
    for s_num in range(1, 115):
        if SURAH_START_PAGE[s_num] <= p:
            candidate = s_num
        else:
            break
    return candidate


def parse_web_previous_hifz(text: str) -> tuple[int, int] | None:
    """Parse string like 'Previous Hifz Entered :-Surah al-Qamar ( 12) - (06/11/2026)'

    Returns (surah_number, ayah_number) or None.
    """
    if not text:
        return None
    # Match Surah name and ayah in parentheses, e.g. "Surah al-Qamar ( 12) - (06/11/2026)"
    m = re.search(r"Surah\s+([^()]+?)\s*\(\s*(\d+)\s*\)", text, re.IGNORECASE)
    if not m:
        return None
    surat_name = m.group(1).strip()
    ayah_str = m.group(2).strip()
    s_res = surahs.resolve(surat_name)
    if not s_res:
        return None
    return s_res[0], int(ayah_str)


def compare_progress(
    web_surah: int | str,
    web_ayah: int | str,
    excel_surah: int | str,
    excel_ayah: int | str
) -> int:
    """Compare web previous hifz position vs target excel position.

    Returns:
      > 0: Web is FORWARD (ahead of excel) -> Skip Jadeed.
      == 0: Web is MATCHED (equal to excel) -> Skip Jadeed.
      < 0: Web is BACKWARD (behind excel) -> Need to enter target Jadeed.
    """
    r_web = syllabus_rank(web_surah, web_ayah)
    r_excel = syllabus_rank(excel_surah, excel_ayah)
    return r_web - r_excel
