"""Decision engine for what actions to take on eLearning portal."""
from __future__ import annotations

from .models import EntryAction, Status, StudentRecord


def decide(rec: StudentRecord) -> EntryAction:
    action = EntryAction(record=rec)
    s = rec.status

    if s == Status.PRESENT:
        if rec.marhala_pending:
            action.notes.append("Marhala pending: skipping Jadeed entry")
        if not rec.murajaah:
            action.notes.append("No Murajaah provided: will click Skip on Juz section")
        if not rec.jadeed_surat and not rec.marhala_pending:
            action.notes.append("No Jadeed provided: will click Skip on Jadeed section")
    elif s == Status.ABSENT:
        action.notes.append("Marking Absent on attendance page")
    elif s == Status.HOLIDAY:
        action.notes.append("Marking Holiday on attendance page")
    elif s == Status.UZUR:
        action.notes.append("Marking Uzur on attendance page")

    return action
