import re
from dataclasses import dataclass
from typing import Literal

from app.commands.contracts import CommandResult


@dataclass(frozen=True)
class ReminderCommand:
    action: Literal["list_reminders", "create_reminder", "snooze_reminder"]
    task_id: int | None = None
    reminder_id: int | None = None


def parse_reminder_command(message: str) -> ReminderCommand | CommandResult | None:
    text = " ".join(message.split())
    if text in {"הצג תזכורות", "מה התזכורות שלי"}:
        return ReminderCommand(action="list_reminders")
    create = re.fullmatch(r"הוסף תזכורת למשימה\s+(\d+)", text)
    if create:
        task_id = int(create.group(1))
        if not 1 <= task_id <= 9223372036854775807:
            return CommandResult(text="מספר המשימה אינו תקין.", mutated=False)
        return ReminderCommand(action="create_reminder", task_id=task_id)
    snooze = re.fullmatch(
        r"(?:נודניק|דחה)\s+תזכורת\s+(\d+)(?:\s+ל?-?\d+\s*(?:דקות|דקה|שעות|שעה|ימים|יום))?",
        text,
    )
    if snooze:
        reminder_id = int(snooze.group(1))
        if not 1 <= reminder_id <= 9223372036854775807:
            return CommandResult(text="מספר התזכורת אינו תקין.", mutated=False)
        return ReminderCommand(action="snooze_reminder", reminder_id=reminder_id)
    return None


def parse_snooze_minutes(message: str, reference: re.Match[str] | None = None) -> int | None:
    matches = [
        match
        for match in re.finditer(r"(?<!\d)(\d{1,6})\s*(דקות|דקה|שעות|שעה|ימים|יום)(?!\w)", message)
        if reference is None or match.start() >= reference.end() or match.end() <= reference.start()
    ]
    if len(matches) != 1:
        return None
    amount, unit = matches[0].groups()
    multiplier = {"דקה": 1, "דקות": 1, "שעה": 60, "שעות": 60, "יום": 1440, "ימים": 1440}[unit]
    minutes = int(amount) * multiplier
    return minutes if 1 <= minutes <= 525600 else None
