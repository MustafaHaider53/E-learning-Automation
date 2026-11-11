"""All 114 surahs with ayat counts, plus fuzzy name matching."""
from __future__ import annotations

import difflib
import re

# (number, name, ayat_count)
SURAHS: list[tuple[int, str, int]] = [
    (1, "Al-Fatiha", 7), (2, "Al-Baqarah", 286), (3, "Aal-Imran", 200), (4, "An-Nisa", 176),
    (5, "Al-Maidah", 120), (6, "Al-Anam", 165), (7, "Al-Araf", 206), (8, "Al-Anfal", 75),
    (9, "At-Tawbah", 129), (10, "Yunus", 109), (11, "Hud", 123), (12, "Yusuf", 111),
    (13, "Ar-Rad", 43), (14, "Ibrahim", 52), (15, "Al-Hijr", 99), (16, "An-Nahl", 128),
    (17, "Al-Isra", 111), (18, "Al-Kahf", 110), (19, "Maryam", 98), (20, "Taha", 135),
    (21, "Al-Anbiya", 112), (22, "Al-Hajj", 78), (23, "Al-Muminun", 118), (24, "An-Nur", 64),
    (25, "Al-Furqan", 77), (26, "Ash-Shuara", 227), (27, "An-Naml", 93), (28, "Al-Qasas", 88),
    (29, "Al-Ankabut", 69), (30, "Ar-Rum", 60), (31, "Luqman", 34), (32, "As-Sajdah", 30),
    (33, "Al-Ahzab", 73), (34, "Saba", 54), (35, "Fatir", 45), (36, "Ya-Sin", 83),
    (37, "As-Saffat", 182), (38, "Sad", 88), (39, "Az-Zumar", 75), (40, "Ghafir", 85),
    (41, "Fussilat", 54), (42, "Ash-Shura", 53), (43, "Az-Zukhruf", 89), (44, "Ad-Dukhan", 59),
    (45, "Al-Jathiyah", 37), (46, "Al-Ahqaf", 35), (47, "Muhammad", 38), (48, "Al-Fath", 29),
    (49, "Al-Hujurat", 18), (50, "Qaf", 45), (51, "Adh-Dhariyat", 60), (52, "At-Tur", 49),
    (53, "An-Najm", 62), (54, "Al-Qamar", 55), (55, "Ar-Rahman", 78), (56, "Al-Waqiah", 96),
    (57, "Al-Hadid", 29), (58, "Al-Mujadilah", 22), (59, "Al-Hashr", 24), (60, "Al-Mumtahanah", 13),
    (61, "As-Saff", 14), (62, "Al-Jumuah", 11), (63, "Al-Munafiqun", 11), (64, "At-Taghabun", 18),
    (65, "At-Talaq", 12), (66, "At-Tahrim", 12), (67, "Al-Mulk", 30), (68, "Al-Qalam", 52),
    (69, "Al-Haqqah", 52), (70, "Al-Maarij", 44), (71, "Nuh", 28), (72, "Al-Jinn", 28),
    (73, "Al-Muzzammil", 20), (74, "Al-Muddaththir", 56), (75, "Al-Qiyamah", 40), (76, "Al-Insan", 31),
    (77, "Al-Mursalat", 50), (78, "An-Naba", 40), (79, "An-Naziat", 46), (80, "Abasa", 42),
    (81, "At-Takwir", 29), (82, "Al-Infitar", 19), (83, "Al-Mutaffifin", 36), (84, "Al-Inshiqaq", 25),
    (85, "Al-Buruj", 22), (86, "At-Tariq", 17), (87, "Al-Ala", 19), (88, "Al-Ghashiyah", 26),
    (89, "Al-Fajr", 30), (90, "Al-Balad", 20), (91, "Ash-Shams", 15), (92, "Al-Layl", 21),
    (93, "Ad-Duha", 11), (94, "Ash-Sharh", 8), (95, "At-Tin", 8), (96, "Al-Alaq", 19),
    (97, "Al-Qadr", 5), (98, "Al-Bayyinah", 8), (99, "Az-Zalzalah", 8), (100, "Al-Adiyat", 11),
    (101, "Al-Qariah", 11), (102, "At-Takathur", 8), (103, "Al-Asr", 3), (104, "Al-Humazah", 9),
    (105, "Al-Fil", 5), (106, "Quraysh", 4), (107, "Al-Maun", 7), (108, "Al-Kawthar", 3),
    (109, "Al-Kafirun", 6), (110, "An-Nasr", 3), (111, "Al-Masad", 5), (112, "Al-Ikhlas", 4),
    (113, "Al-Falaq", 5), (114, "An-Nas", 6),
]

# Common alternate spellings -> surah number
ALIASES: dict[str, int] = {
    "fatihah": 1, "baqara": 2, "imran": 3, "aliimran": 3, "nisaa": 4, "maida": 5, "anaam": 6,
    "aaraf": 7, "tauba": 9, "taubah": 9, "tawba": 9, "raad": 13, "bani israil": 17, "baniisrail": 17,
    "isra": 17, "kahaf": 18, "mominoon": 23, "muminoon": 23, "noor": 24, "shuara": 26,
    "ankaboot": 29, "room": 30, "sajda": 32, "yaseen": 36, "yasin": 36, "saad": 38, "momin": 40,
    "hamim sajdah": 41, "hamimsajdah": 41, "zukhruf": 43, "dukhan": 44, "jasiya": 45, "jathiya": 45,
    "hujraat": 49, "zariyat": 51, "dhariyat": 51, "toor": 52, "rehman": 55, "waqia": 56,
    "mujadila": 58, "mumtahina": 60, "jumua": 62, "jumma": 62, "munafiqoon": 63, "tahreem": 66,
    "haaqqa": 69, "maarij": 70, "nooh": 71, "muzammil": 73, "muddassir": 74, "dahr": 76,
    "nazi'at": 79, "naziat": 79, "abas": 80, "takweer": 81, "mutaffifeen": 83, "burooj": 85,
    "aala": 87, "ghashiya": 88, "lail": 92, "inshirah": 94, "alamnashrah": 94, "teen": 95,
    "zilzal": 99, "zilzaal": 99, "adiyaat": 100, "qaria": 101, "takasur": 102, "humaza": 104,
    "feel": 105, "quraish": 106, "maaoon": 107, "kausar": 108, "kauthar": 108, "kafiroon": 109,
    "lahab": 111, "tabbat": 111, "ikhlaas": 112, "naas": 114,
}

_ARTICLE = re.compile(r"^(al|an|ar|as|at|ash|az|ad|adh|aal)")


def _norm(s: str) -> str:
    s = str(s or "").lower()
    # Map portal ASP.NET question-mark encoding glitches to correct Surah names
    s = s.replace("?alaq", "talaq").replace("?ashr", "hashr").replace("?ur", "tur").replace("?ujurat", "hujurat")
    s = re.sub(r"[^a-z ]", "", s).strip()
    s = re.sub(r"^(surah|surat|sura)\s*", "", s)
    s = s.replace(" ", "")
    return _ARTICLE.sub("", s) or s


_INDEX: dict[str, int] = {}
for _n, _name, _ in SURAHS:
    _INDEX[_norm(_name)] = _n
for _alias, _n in ALIASES.items():
    _INDEX[_norm(_alias)] = _n


def resolve(value: str | int) -> tuple[int, str, int] | None:
    """Return (number, canonical_name, ayat_count) or None. Accepts number or name."""
    s = str(value).strip()
    if not s:
        return None
    if s.isdigit():
        n = int(s)
        return SURAHS[n - 1] if 1 <= n <= 114 else None
    key = _norm(s)
    if key in _INDEX:
        return SURAHS[_INDEX[key] - 1]
    match = difflib.get_close_matches(key, _INDEX.keys(), n=1, cutoff=0.8)
    return SURAHS[_INDEX[match[0]] - 1] if match else None


assert len(SURAHS) == 114 and sum(c for *_, c in SURAHS) == 6236

