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

# Full 114 surahs in New Nizam curriculum order (Siparas 30->26 rev, then 1->25 fwd)
SYLLABUS_ORDER: list[int] = PHASE_1_SURAHS + PHASE_2_SURAHS

# Old Nizam curriculum order (Sipara 30 rev: 114->78, then Siparas 1->29 fwd: 1->77)
OLD_NIZAM_ORDER: list[int] = list(range(114, 77, -1)) + list(range(1, 78))

# Lookup: surah number -> position in SYLLABUS_ORDER (0 .. 113)
SURAH_SYLLABUS_INDEX: dict[int, int] = {s: i for i, s in enumerate(SYLLABUS_ORDER)}

# Map surah number -> ayah count
SURAH_AYAH_COUNTS: dict[int, int] = {n: count for n, _, count in surahs.SURAHS}

# Cumulative ayah offset before each surah in New Nizam and Old Nizam syllabus order
_OFFSETS: dict[int, int] = {}
_cum = 0
for _s in SYLLABUS_ORDER:
    _OFFSETS[_s] = _cum
    _cum += SURAH_AYAH_COUNTS[_s]

_OLD_OFFSETS: dict[int, int] = {}
_cum_old = 0
for _s in OLD_NIZAM_ORDER:
    _OLD_OFFSETS[_s] = _cum_old
    _cum_old += SURAH_AYAH_COUNTS[_s]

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


def syllabus_rank(surah: int | str, ayah: int | str, nizam: str = "new") -> int:
    """Return monotonic rank 1..6236 for (surah, ayah) in syllabus progression."""
    s_res = surahs.resolve(surah)
    if not s_res:
        raise ValueError(f"Unknown surah: {surah}")
    s_num, _, count = s_res
    a_num = int(ayah)
    a_num = max(1, min(a_num, count))
    offsets = _OLD_OFFSETS if nizam == "old" else _OFFSETS
    return offsets[s_num] + a_num


def infer_nizam_from_surahs(
    chronological_surah_nums: list[int],
    murajat_juz: list[int] | None = None,
) -> str:
    """Infer 'old' (30 rev, 1->29 fwd) vs 'new' (30->26 rev, 1->25 fwd) from student history.

    Primary signal: directional transitions in chronological Jadeed Surah history.
    Secondary fallback (only when Jadeed has 0 directional signals and latest Surah is in
    Juz 26-29, i.e. Surahs 46..77): Murajat in Siparas 5..25 proves Old Nizam because
    New Nizam students finish Juz 26-30 before memorizing Juz 1-25.
    """
    old_signals = 0
    new_signals = 0
    if chronological_surah_nums and len(chronological_surah_nums) >= 2:
        for i in range(1, len(chronological_surah_nums)):
            p, c = int(chronological_surah_nums[i - 1]), int(chronological_surah_nums[i])
            if p == c or p == 1 or c == 1:
                continue
            if 46 <= c <= 77 and 2 <= p < c:
                old_signals += 1
            if 46 <= c <= 77 and c < p <= 114:
                new_signals += 1
            if p == 46 and c == 2:
                new_signals += 2
    if old_signals != new_signals:
        return "old" if old_signals > new_signals else "new"

    if chronological_surah_nums and murajat_juz:
        latest_s = int(chronological_surah_nums[-1])
        if 46 <= latest_s <= 77 and any(5 <= int(j) <= 25 for j in murajat_juz):
            return "old"
    return "new"


def approx_mushaf_page(surah: int | str, ayah: int | str) -> float:
    """Estimate fractional Misri Mushaf page (1.0 .. 604.0) for (surah, ayah)."""
    s_res = surahs.resolve(surah)
    if not s_res:
        return 0.0
    s_num, _, count = s_res
    a_num = max(1, min(int(ayah), count))
    start_p = SURAH_START_PAGE[s_num]
    end_p = SURAH_START_PAGE[s_num + 1] if s_num < 114 else 604
    span = max(0.3, float(end_p - start_p))
    return round(start_p + span * (a_num / max(1, count)), 2)


def approx_page_gap(
    web_surah: int | str,
    web_ayah: int | str,
    sw_surah: int | str,
    sw_ayah: int | str,
    nizam: str = "new",
) -> float:
    """Return signed approximate Mushaf pages gap (>0 portal ahead, <0 portal behind)."""
    w_res = surahs.resolve(web_surah)
    s_res = surahs.resolve(sw_surah)
    if not w_res or not s_res:
        return 0.0
    w_s, _, w_cnt = w_res
    s_s, _, s_cnt = s_res
    w_a = max(1, min(int(web_ayah), w_cnt))
    s_a = max(1, min(int(sw_ayah), s_cnt))
    if w_s == s_s:
        diff = approx_mushaf_page(w_s, w_a) - approx_mushaf_page(s_s, s_a)
        return round(diff, 1)

    order = OLD_NIZAM_ORDER if nizam == "old" else SYLLABUS_ORDER
    idx_w = order.index(w_s)
    idx_s = order.index(s_s)
    sign = 1.0 if idx_w > idx_s else -1.0
    lo_idx, hi_idx = (idx_s, idx_w) if idx_w > idx_s else (idx_w, idx_s)
    lo_a, hi_a = (s_a, w_a) if idx_w > idx_s else (w_a, s_a)

    pages = 0.0
    for pos in range(lo_idx, hi_idx + 1):
        sn = order[pos]
        cnt = SURAH_AYAH_COUNTS[sn]
        st_p = SURAH_START_PAGE[sn]
        en_p = SURAH_START_PAGE[sn + 1] if sn < 114 else 604
        span = max(0.3, float(en_p - st_p))
        if pos == lo_idx:
            pages += span * (max(0, cnt - lo_a) / max(1, cnt))
        elif pos == hi_idx:
            pages += span * (hi_a / max(1, cnt))
        else:
            pages += span
    return round(sign * pages, 1)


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
    excel_ayah: int | str,
    nizam: str = "new",
) -> int:
    """Compare web previous hifz position vs target excel position.

    Returns:
      > 0: Web is FORWARD (ahead of excel) -> Skip Jadeed.
      == 0: Web is MATCHED (equal to excel) -> Skip Jadeed.
      < 0: Web is BACKWARD (behind excel) -> Need to enter target Jadeed.
    """
    r_web = syllabus_rank(web_surah, web_ayah, nizam=nizam)
    r_excel = syllabus_rank(excel_surah, excel_ayah, nizam=nizam)
    return r_web - r_excel
