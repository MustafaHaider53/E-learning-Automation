"""Data models for student daily evaluation."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class Status(str, Enum):
    PRESENT = "present"
    ABSENT = "absent"
    HOLIDAY = "holiday"
    UZUR = "uzur"

    @classmethod
    def parse(cls, raw: str) -> "Status":
        v = (raw or "").strip().lower()
        aliases = {
            "p": "present", "present": "present",
            "a": "absent", "absent": "absent",
            "h": "holiday", "holiday": "holiday",
            "u": "uzur", "uzur": "uzur", "uzr": "uzur", "excused": "uzur", "leave": "uzur"
        }
        if v not in aliases:
            raise ValueError(f"Unknown status '{raw}' (allowed: present, absent, holiday, uzur)")
        return cls(aliases[v])


@dataclass
class JuzEvaluation:
    juz: int
    marks: int


@dataclass
class StudentRecord:
    row: int
    date: str
    its: str
    name: str
    status: Status
    murajaah: list[JuzEvaluation] = field(default_factory=list)
    jadeed_surat: str | None = None
    jadeed_surat_no: int | None = None
    jadeed_ayah: int | None = None
    jadeed_page: int | None = None
    jadeed_marks: int | None = None
    marhala_pending: bool = False
    nizam: str = "new"
    remarks: str = ""


@dataclass
class EntryAction:
    record: StudentRecord
    skip_reason: str = ""
    notes: list[str] = field(default_factory=list)
