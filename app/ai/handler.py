import re
import secrets
import sqlite3
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from datetime import time as local_time
from typing import Literal
from zoneinfo import ZoneInfo

from app.ai.proposals import Proposal
from app.ai.provider import Provider, ProviderError
from app.ai.usage import DailyLimitReached, UsageTracker
from app.commands.contracts import STATUS_LABELS as _STATUS_LABELS
from app.commands.contracts import CommandResult, task_list_line
from app.commands.reminders import parse_reminder_command, parse_snooze_minutes
from app.logging import get_logger
from app.reminders.service import ReminderConflictError, ReminderService
from app.tasks.models import Task, TaskDraft, TaskPatch, TaskPriority, TaskStatus
from app.tasks.service import TaskConflictError, TaskService
from app.tasks.time import AmbiguousLocalTime, NonexistentLocalTime, local_datetime_to_utc

logger = get_logger(__name__)

_PRIORITY_LABELS = {"low": "נמוכה", "normal": "רגילה", "high": "גבוהה"}
_PRIORITY_VALUES: dict[str, Literal["low", "normal", "high"]] = {
    "נמוכה": "low",
    "רגילה": "normal",
    "בינונית": "normal",
    "גבוהה": "high",
}
_CONTEXT_REFERENCE = re.compile(
    r"(?<!\w)(?:אותו|אותה|את זה|המשימה האחרונה|המשימה הזאת|המשימה הזו|אותה משימה)(?!\w)"
)
_CONTEXT_ACTION = re.compile(
    r"^(?:בבקשה\s+)?(?:תמחק|מחק|מחקי|תעביר|תעבירי|העבר|העבירי|"
    r"סמן|סמני|תסמן|תסמני|שנה|שני|תשנה|תשני|עדכן|עדכני|תעדכן|תעדכני|"
    r"שחזר|שחזרי|תשחזר|תשחזרי|פתח|פתחי|תפתח|תפתחי)(?!\w)"
)
_EXPLICIT_TASK_REFERENCE = re.compile(r"(?:משימה|משימת|מספר)(?:\s+מספר)?\s*#?\s*\d+")
_WEEKDAY_REFERENCE = re.compile(
    r"(?<!\w)(?P<prefix>[בל]?)יום\s+"
    r"(?P<day>ראשון|שני|שלישי|רביעי|חמישי|שישי|שבת)(?!\w)"
)
_WEEKDAY_NUMBERS = {
    "ראשון": 6,
    "שני": 0,
    "שלישי": 1,
    "רביעי": 2,
    "חמישי": 3,
    "שישי": 4,
    "שבת": 5,
}
_NEXT_HOUR_REFERENCE = re.compile(r"(?<!\w)(?:לשעה הבאה|בעוד שעה)(?!\w)")
_IMPLICIT_PRIORITY = re.compile(
    r"(?:(?:תעביר|תעבירי|העבר|העבירי|שנה|תשנה|שים)\s+"
    r"(?:(?:אותו|אותה|את המשימה האחרונה)\s+)?"
    r"|(?:את\s+)?המשימה האחרונה\s+(?:תעביר|תעבירי|העבר|העבירי|שנה|תשנה|שים)\s+)"
    r"[לב]?עדיפות\s+(גבוהה|רגילה|בינונית|נמוכה)"
)
_HEBREW_MONTHS = {
    "ינואר": 1,
    "פברואר": 2,
    "מרץ": 3,
    "אפריל": 4,
    "מאי": 5,
    "יוני": 6,
    "יולי": 7,
    "אוגוסט": 8,
    "ספטמבר": 9,
    "אוקטובר": 10,
    "נובמבר": 11,
    "דצמבר": 12,
}
_NAMED_DATE = re.compile(r"(?<!\d)(\d{1,2})\s+ב(" + "|".join(_HEBREW_MONTHS) + r")\s+(\d{4})(?!\d)")
_NAMED_MONTH_DAY = re.compile(r"(?<!\d)\d{1,2}\s+ב(?:" + "|".join(_HEBREW_MONTHS) + r")(?!\w)")
_CREATION_WITH_DUE = re.compile(
    r"(?P<title>.+?)\s+"
    r"(?:(?:ב-?|ל-?|בתאריך\s+)?"
    r"(?:(?P<day>\d{1,2})\s+ב(?P<month>"
    + "|".join(_HEBREW_MONTHS)
    + r")\s+(?P<year>\d{4})|(?P<numeric>\d{1,2}/\d{1,2}/\d{4}|\d{4}-\d{2}-\d{2}))"
    r"|(?P<relative>היום|מחר|מחרתיים))\s+"
    r"(?:(?:בשעה\s+|ב-?))?(?P<hour>\d{1,2}):(?P<minute>\d{2})"
)
_TASK_DUE_PREFIX = re.compile(
    r"(?:קבע|קבעי|תזיז|תזיזי|העבר|העבירי|תעביר|תעבירי|"
    r"עדכן|עדכני|תעדכן|תעדכני|שנה|שני|תשנה|תשני)"
    r"\s+(?:את\s+)?(?:ה?משימה|משימת|מספר)(?:\s+מספר)?\s*#?\s*\d+"
)
_PERMANENT_DELETE = re.compile(
    r"(?:מחק|מחקי|תמחק|תמחקי)\s+(?:את\s+)?"
    r"(?:ה?משימה|משימת|מספר)(?:\s+מספר)?\s*#?\s*\d+\s+לצמיתות"
)


def _parse_explicit_due(
    match: re.Match[str], now: datetime | None, timezone: ZoneInfo
) -> tuple[date, local_time]:
    time_value = local_time(int(match.group("hour")), int(match.group("minute")))
    relative = match.group("relative")
    numeric = match.group("numeric")
    if relative is not None:
        if now is None or now.utcoffset() is None:
            raise RuntimeError("The injected clock must return an aware datetime")
        days = {"היום": 0, "מחר": 1, "מחרתיים": 2}[relative]
        date_value = now.astimezone(timezone).date() + timedelta(days=days)
    elif numeric is not None:
        if "/" in numeric:
            day, month, year = (int(value) for value in numeric.split("/"))
            date_value = date(year, month, day)
        else:
            date_value = date.fromisoformat(numeric)
    else:
        date_value = date(
            int(match.group("year")),
            _HEBREW_MONTHS[match.group("month")],
            int(match.group("day")),
        )
    return date_value, time_value


def _resolve_next_hour(message: str, now: datetime, timezone: ZoneInfo) -> str | None:
    matches = list(_NEXT_HOUR_REFERENCE.finditer(message))
    if not matches:
        return message
    if len(matches) != 1:
        return None
    match = matches[0]
    before, after = message[: match.start()], message[match.end() :]
    if (
        re.search(r"(?:לא|בלי|כל|בכל)\s+$", before)
        or re.match(r"\s+(?:וחצי|ורבע|ושליש|\u05d5-?\d)", after)
        or re.search(
            r"(?<!\w)(?:היום|מחר|מחרתיים)(?!\w)|"
            r"(?<!\d)(?:\d{1,2}:\d{2}|\d{1,4}[/.-]\d{1,2})(?!\d)",
            before + " " + after,
        )
        or _WEEKDAY_REFERENCE.search(before + " " + after)
    ):
        return None
    if now.utcoffset() is None:
        raise ValueError("The injected clock must return an aware datetime")
    target = (now.astimezone(UTC) + timedelta(hours=1)).astimezone(timezone)
    return before + target.strftime("%d/%m/%Y %H:%M") + after


def _resolve_weekday(message: str, now: datetime, timezone: ZoneInfo) -> str | None:
    matches = list(_WEEKDAY_REFERENCE.finditer(message))
    if not matches:
        return message
    if len(matches) != 1:
        return None
    match = matches[0]
    if (
        re.search(r"(?:לא|בלי|כל|בכל)\s+$", message[: match.start()])
        or re.match(
            r"\s+(?:הבא|הבאה|הקרוב|הקרובה|שעבר|הקודם|הזה|הנוכחי)(?!\w)", message[match.end() :]
        )
        or re.search(r"שבוע(?:יים)?\s+(?:הבא|הבאה|הזה|שעבר|הקודם)(?!\w)", message)
    ):
        return None
    if now.utcoffset() is None:
        raise ValueError("The injected clock must return an aware datetime")
    local_date = now.astimezone(timezone).date()
    days = (_WEEKDAY_NUMBERS[match.group("day")] - local_date.weekday()) % 7
    if days == 0:
        return None
    resolved = (local_date + timedelta(days=days)).strftime("%d/%m/%Y")
    return message[: match.start()] + match.group("prefix") + resolved + message[match.end() :]


def _update_patch(proposal: Proposal, due_at: datetime | None) -> TaskPatch:
    changes: dict[str, object] = {}
    if proposal.title is not None:
        changes["title"] = proposal.title
    if proposal.notes is not None:
        changes["notes"] = proposal.notes
    if proposal.priority is not None:
        changes["priority"] = TaskPriority(proposal.priority)
    if proposal.status is not None:
        changes["status"] = TaskStatus(proposal.status)
    if proposal.due_date is not None or proposal.clear_due:
        changes["due_at"] = due_at
    return TaskPatch.model_validate(changes)


def _describe_fields(proposal: Proposal) -> str:
    fields = []
    if proposal.title is not None:
        fields.append(f"שם: {proposal.title}")
    if proposal.notes is not None:
        fields.append(f"הערות: {proposal.notes or 'ללא הערות'}")
    if proposal.priority is not None:
        fields.append(f"עדיפות: {_PRIORITY_LABELS[proposal.priority]}")
    if proposal.status is not None:
        fields.append(f"מצב: {_STATUS_LABELS[proposal.status]}")
    return "; ".join(fields)


def _reference(message: str, identifier: int, *, reminder: bool) -> re.Match[str] | None:
    label = r"תזכורת" if reminder else r"(?:משימה|משימת|מספר)"
    return re.search(rf"{label}(?:\s+מספר)?\s*#?\s*{identifier}(?!\d)", message)


def _due_date_matches_message(
    due_date: date, message: str, now: datetime, timezone: ZoneInfo
) -> bool:
    if now.utcoffset() is None:
        raise ValueError("The injected clock must return an aware datetime")
    if re.search(
        r"(?:לא|בלי)\s+(?:(?:ל)?(?:היום|מחרתיים|מחר)(?!\w)|(?:ב-?|ל-?)?\d)",
        message,
    ):
        return False
    expected: list[date] = []
    for relative in re.findall(r"(?<!\w)(?:ל|ב|מ)?(מחרתיים|מחר|היום)(?!\w)", message):
        days = {"היום": 0, "מחר": 1, "מחרתיים": 2}[relative]
        expected.append(now.astimezone(timezone).date() + timedelta(days=days))
    for literal in re.findall(
        r"(?<!\d)(\d{4}-\d{2}-\d{2}|\d{1,2}[/.-]\d{1,2}[/.-]\d{4})(?!\d)",
        message,
    ):
        try:
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", literal):
                expected.append(date.fromisoformat(literal))
            else:
                day, month, year = (int(value) for value in re.split(r"[/.-]", literal))
                expected.append(date(year, month, day))
        except ValueError:
            return False
    for day, month, year in _NAMED_DATE.findall(message):
        try:
            expected.append(date(int(year), _HEBREW_MONTHS[month], int(day)))
        except ValueError:
            return False
    return bool(expected) and all(value == due_date for value in expected)


def _due_time_matches_message(due_time: str, message: str) -> bool:
    hour, minute = due_time.split(":")
    hour_pattern = f"0?{int(hour)}" if int(hour) < 10 else hour
    return re.search(rf"(?<!\d){hour_pattern}:{minute}(?!\d)", message) is not None


@dataclass(frozen=True)
class Pending:
    proposal: Proposal
    code: str
    expires_at: float
    task_version: int | None
    due_at: datetime | None = None
    include_reminder: bool = False
    snooze_minutes: int | None = None
    reminder_at: datetime | None = None


@dataclass(frozen=True)
class DueDraft:
    proposal: Proposal
    task_version: int | None
    description: str
    stage: Literal["date", "time", "reminder", "reminder_date", "reminder_time"]
    expires_at: float
    due_date: date | None = None
    due_at: datetime | None = None
    confirm_required: bool = True


@dataclass(frozen=True)
class SnoozeDraft:
    proposal: Proposal
    description: str
    scheduled_at: datetime
    expires_at: float


class AIHandler:
    def __init__(
        self,
        provider: Provider | None,
        usage: UsageTracker | None,
        tasks: TaskService,
        clock: Callable[[], datetime],
        reminders: ReminderService | None = None,
        timezone: str = "Asia/Jerusalem",
    ) -> None:
        self._provider = provider
        self._usage = usage
        self._tasks = tasks
        self._clock = clock
        self._reminders = reminders
        self._timezone = ZoneInfo(timezone)
        self._lock = threading.Lock()
        self._pending: Pending | None = None
        self._due_draft: DueDraft | None = None
        self._snooze_draft: SnoozeDraft | None = None
        self._last_task_id: int | None = None

    def note_discussed_task(self, task_id: int | None) -> None:
        with self._lock:
            self._last_task_id = task_id

    def _create_task(
        self,
        proposal: Proposal,
        due_at: datetime | None,
        include_reminder: bool,
        reminder_at: datetime | None,
    ) -> Task:
        if proposal.title is None:
            raise RuntimeError("Validated create proposal has no title")
        draft = TaskDraft(
            title=proposal.title,
            notes=proposal.notes if proposal.notes is not None else "",
            priority=TaskPriority(proposal.priority or "normal"),
            due_at=due_at,
        )
        if include_reminder:
            if self._reminders is None:
                raise RuntimeError("Reminder service was not initialized")
            task, _ = self._reminders.create_task_with_reminder(draft, reminder_at)
            return task
        return self._tasks.create(draft)

    def _task_result(self, task: Task) -> CommandResult:
        self._last_task_id = task.id
        due = (
            task.due_at.astimezone(self._timezone).strftime("%d/%m/%Y %H:%M")
            if task.due_at is not None
            else "ללא מועד"
        )
        return CommandResult(
            text=f"הפעולה בוצעה עבור משימה {task.id}: {task.title} ({due}).", mutated=True
        )

    def start_deterministic_creation(self, title: str) -> CommandResult:
        with self._lock:
            explicit_due = _CREATION_WITH_DUE.fullmatch(" ".join(title.split()))
            due_date: date | None = None
            due_time: local_time | None = None
            if explicit_due is not None:
                relative = explicit_due.group("relative")
                now = self._clock() if relative is not None else None
                try:
                    due_date, due_time = _parse_explicit_due(explicit_due, now, self._timezone)
                except (ValueError, OverflowError):
                    return CommandResult(
                        text="התאריך או השעה אינם תקינים. נא לציין מועד מדויק.", mutated=False
                    )
                title = explicit_due.group("title")
            if (
                _WEEKDAY_REFERENCE.search(title)
                or _NAMED_MONTH_DAY.search(title)
                or (
                    explicit_due is not None
                    and re.search(r"(?<!\w)(?:לא|בלי|מלבד|במקום)\s*$", title)
                )
                or re.search(
                    r"(?<!\w)(?:ל?מחר|היום|מחרתיים|בשבוע|בתאריך)(?!\w)|"
                    r"(?<!\d)(?:\d{1,4}[/.-]\d{1,2}|\d{1,2}:\d{2})(?!\d)",
                    title,
                )
            ):
                return CommandResult(
                    text="נא לכתוב רק את שם המשימה אחרי צור משימה, ולציין את המועד בשלב הבא.",
                    mutated=False,
                )
            proposal = Proposal(action="create", title=title, task_id=None, confidence=1.0)
            self._pending = None
            self._snooze_draft = None
            draft = DueDraft(
                proposal=proposal,
                task_version=None,
                description=f"ליצור משימה: {_describe_fields(proposal)}; עדיפות: רגילה",
                stage="date",
                expires_at=time.monotonic() + 300,
                confirm_required=False,
            )
            self._due_draft = draft
            if due_date is not None and due_time is not None:
                return self._resolve_due(draft, due_date, due_time)
            return CommandResult(text="מתי לבצע? כתוב למשל מחר 14:00 או ללא מועד.", mutated=False)

    def _preview(
        self,
        proposal: Proposal,
        version: int | None,
        description: str,
        due_at: datetime | None = None,
        include_reminder: bool = False,
        snooze_minutes: int | None = None,
        reminder_at: datetime | None = None,
        confirm_required: bool = True,
    ) -> CommandResult:
        if not confirm_required:
            if proposal.action != "create":
                raise RuntimeError("Only deterministic creation can skip confirmation")
            task = self._create_task(proposal, due_at, include_reminder, reminder_at)
            self._due_draft = None
            return self._task_result(task)
        if proposal.action == "create" or proposal.due_date is not None or proposal.clear_due:
            local_due = (
                due_at.astimezone(self._timezone).strftime("%d/%m/%Y %H:%M")
                if due_at is not None
                else "ללא מועד"
            )
            description += f"; מועד: {local_due}"
        if proposal.action == "create" and due_at is not None:
            if include_reminder:
                chosen_reminder = reminder_at if reminder_at is not None else due_at
                display = chosen_reminder.astimezone(self._timezone).strftime("%d/%m/%Y %H:%M")
                description += f"; תזכורת: {display}"
            else:
                description += "; ללא תזכורת"
        code = secrets.token_hex(3)
        self._due_draft = None
        self._snooze_draft = None
        self._pending = Pending(
            proposal,
            code,
            time.monotonic() + 300,
            version,
            due_at,
            include_reminder,
            snooze_minutes,
            reminder_at,
        )
        return CommandResult(
            text=f"האם {description}? לאישור כתוב: אשר {code}. לביטול כתוב: ביטול",
            mutated=False,
        )

    def _resolve_due(
        self, draft: DueDraft, date_value: date, time_value: local_time
    ) -> CommandResult:
        try:
            due_at = local_datetime_to_utc(
                datetime.combine(date_value, time_value), self._timezone.key
            )
        except ValueError as error:
            stage: Literal["time", "reminder_time"] = (
                "reminder_time" if draft.stage in {"reminder_date", "reminder_time"} else "time"
            )
            self._due_draft = replace(draft, stage=stage, due_date=date_value)
            if isinstance(error, NonexistentLocalTime):
                message = "השעה אינה קיימת. נא לבחור שעה אחרת בפורמט HH:MM."
            elif isinstance(error, AmbiguousLocalTime):
                message = "השעה אינה חד־משמעית. נא לבחור שעה אחרת בפורמט HH:MM."
            else:
                message = "השעה אינה תקינה. נא לבחור שעה אחרת בפורמט HH:MM."
            return CommandResult(text=message, mutated=False)
        if draft.stage in {"reminder_date", "reminder_time"}:
            return self._preview(
                draft.proposal,
                draft.task_version,
                draft.description,
                draft.due_at,
                include_reminder=True,
                reminder_at=due_at,
                confirm_required=draft.confirm_required,
            )
        if draft.proposal.action == "create":
            self._due_draft = replace(draft, stage="reminder", due_date=date_value, due_at=due_at)
            display = due_at.astimezone(self._timezone).strftime("%d/%m/%Y %H:%M")
            return CommandResult(
                text=f"המועד הוא {display}. תזכורת לאותו מועד? כתוב כן, לא או מועד אחר.",
                mutated=False,
            )
        return self._preview(
            draft.proposal,
            draft.task_version,
            draft.description,
            due_at,
            confirm_required=draft.confirm_required,
        )

    def _handle_due_draft(self, message: str, draft: DueDraft) -> CommandResult:
        if time.monotonic() > draft.expires_at:
            self._due_draft = None
            return CommandResult(text="הבקשה פגה. נא לבקש שוב.", mutated=False)
        text = " ".join(message.strip().split())
        if draft.proposal.action == "create" and draft.stage in {"date", "time"}:
            priority_match = re.fullmatch(r"(.+?)\s+בעדיפות\s+(גבוהה|רגילה|נמוכה)", text)
            if priority_match is not None:
                text = priority_match.group(1)
                proposal_data = draft.proposal.model_dump()
                proposal_data["priority"] = _PRIORITY_VALUES[priority_match.group(2)]
                updated_proposal = Proposal.model_validate(proposal_data)
                draft = replace(
                    draft,
                    proposal=updated_proposal,
                    description=f"ליצור משימה: {_describe_fields(updated_proposal)}",
                )
                self._due_draft = draft
        if draft.stage == "reminder":
            if text == "מועד אחר":
                if self._reminders is None:
                    return CommandResult(text="לא ניתן ליצור תזכורת כרגע.", mutated=False)
                self._due_draft = replace(draft, stage="reminder_date", due_date=None)
                return CommandResult(
                    text="מתי להזכיר? כתוב למשל מחר 14:00 או 25/12/2026 14:00.",
                    mutated=False,
                )
            if text not in {"כן", "לא"}:
                return CommandResult(
                    text="להוסיף תזכורת באותו מועד? כתוב כן, לא או מועד אחר.", mutated=False
                )
            if text == "כן" and self._reminders is None:
                return CommandResult(text="לא ניתן ליצור תזכורת כרגע.", mutated=False)
            return self._preview(
                draft.proposal,
                draft.task_version,
                draft.description,
                draft.due_at,
                text == "כן",
                confirm_required=draft.confirm_required,
            )

        if draft.stage == "date" and text in {"ללא מועד", "ללא תאריך"}:
            return self._preview(
                draft.proposal,
                draft.task_version,
                draft.description,
                confirm_required=draft.confirm_required,
            )

        date_value = draft.due_date
        time_text: str | None = text
        if draft.stage in {"date", "reminder_date"}:
            match = re.fullmatch(
                r"(היום|מחר|מחרתיים|\d{2}/\d{2}/\d{4}|\d{4}-\d{2}-\d{2})"
                r"(?:\s+ב?(\d{1,2}:\d{2}))?",
                text,
            )
            if match is None:
                return CommandResult(
                    text="נא לציין מועד אחד בלבד, למשל מחר 14:00, או לכתוב ללא מועד.",
                    mutated=False,
                )
            date_text, time_text = match.groups()
            now = self._clock()
            if now.utcoffset() is None:
                raise ValueError("The injected clock must return an aware datetime")
            if date_text in {"היום", "מחר", "מחרתיים"}:
                days = {"היום": 0, "מחר": 1, "מחרתיים": 2}[date_text]
                date_value = now.astimezone(self._timezone).date() + timedelta(days=days)
            else:
                try:
                    date_value = (
                        datetime.strptime(date_text, "%d/%m/%Y").date()
                        if "/" in date_text
                        else date.fromisoformat(date_text)
                    )
                except ValueError:
                    return CommandResult(
                        text="התאריך אינו תקין. נא לציין תאריך מחדש.", mutated=False
                    )
            if time_text is None:
                next_stage: Literal["time", "reminder_time"] = (
                    "reminder_time" if draft.stage == "reminder_date" else "time"
                )
                self._due_draft = replace(draft, stage=next_stage, due_date=date_value)
                return CommandResult(text="באיזו שעה? נא לכתוב למשל 14:00.", mutated=False)

        if time_text is None:
            return CommandResult(text="נא לציין שעה בפורמט 14:00.", mutated=False)
        match = re.fullmatch(r"(?:בשעה\s+|ב)?(\d{1,2}):(\d{2})", time_text)
        if match is None or date_value is None:
            return CommandResult(text="נא לציין שעה בפורמט 14:00.", mutated=False)
        try:
            time_value = local_time(int(match.group(1)), int(match.group(2)))
        except ValueError:
            return CommandResult(text="השעה אינה תקינה. נא לכתוב למשל 14:00.", mutated=False)
        return self._resolve_due(draft, date_value, time_value)

    def confirmation(self, message: str) -> CommandResult | None:
        needs_code = message in {"אשר", "אישור", "מאשר", "מאשרת"} or message.startswith(
            ("מאשר ", "מאשרת ")
        )
        if not (message.startswith("אשר ") or message == "ביטול" or needs_code):
            return None
        with self._lock:
            pending = self._pending
            if message == "ביטול":
                self._pending = None
                due_draft = self._due_draft
                self._due_draft = None
                snooze_draft = self._snooze_draft
                self._snooze_draft = None
                pending_valid = pending is not None and time.monotonic() <= pending.expires_at
                draft_valid = due_draft is not None and time.monotonic() <= due_draft.expires_at
                snooze_valid = (
                    snooze_draft is not None and time.monotonic() <= snooze_draft.expires_at
                )
                if not pending_valid and not draft_valid and not snooze_valid:
                    return CommandResult(text="אין פעולה שממתינה לביטול.", mutated=False)
                return CommandResult(text="הפעולה בוטלה.", mutated=False)
            if pending is None or time.monotonic() > pending.expires_at:
                self._pending = None
                return CommandResult(text="אין פעולה שממתינה לאישור.", mutated=False)
            if needs_code:
                return CommandResult(
                    text=f"כדי לאשר את הפעולה כתוב בדיוק: אשר {pending.code}",
                    mutated=False,
                )
            if message != f"אשר {pending.code}":
                return CommandResult(text="קוד האישור אינו נכון.", mutated=False)
            self._pending = None
            proposal = pending.proposal
            try:
                if proposal.action == "create":
                    task = self._create_task(
                        proposal, pending.due_at, pending.include_reminder, pending.reminder_at
                    )
                elif proposal.action == "update":
                    if proposal.task_id is None:
                        raise RuntimeError("Validated update proposal has no ID")
                    task = self._tasks.update(
                        proposal.task_id,
                        _update_patch(proposal, pending.due_at),
                        expected_version=pending.task_version,
                    )
                    if task.version == pending.task_version:
                        return CommandResult(text="המשימה כבר מעודכנת כפי שביקשת.", mutated=False)
                elif proposal.action == "create_reminder":
                    if (
                        self._reminders is None
                        or proposal.task_id is None
                        or pending.due_at is None
                    ):
                        raise RuntimeError("Validated reminder proposal is incomplete")
                    reminder = self._reminders.create_for_task(
                        proposal.task_id, pending.due_at, pending.task_version
                    )
                    display = reminder.scheduled_at.astimezone(self._timezone).strftime(
                        "%d/%m/%Y %H:%M"
                    )
                    return CommandResult(
                        text=f"נוספה תזכורת {reminder.id} למשימה {reminder.task_id}: {display}.",
                        mutated=True,
                    )
                elif proposal.action == "snooze_reminder":
                    if (
                        self._reminders is None
                        or proposal.reminder_id is None
                        or pending.due_at is None
                        or pending.snooze_minutes is None
                    ):
                        raise RuntimeError("Validated snooze proposal is incomplete")
                    reminder = self._reminders.snooze(
                        proposal.reminder_id, pending.snooze_minutes, pending.due_at
                    )
                    display = reminder.scheduled_at.astimezone(self._timezone).strftime(
                        "%d/%m/%Y %H:%M"
                    )
                    return CommandResult(
                        text=f"תזכורת {reminder.id} נדחתה ל־{display}.", mutated=True
                    )
                elif proposal.action in {"delete", "restore"}:
                    if proposal.task_id is None:
                        raise RuntimeError("Validated task proposal has no ID")
                    task = self._tasks.set_deleted(
                        proposal.task_id,
                        deleted=proposal.action == "delete",
                        expected_version=pending.task_version,
                    )
                else:
                    if proposal.task_id is None:
                        raise RuntimeError("Validated task proposal has no ID")
                    target = TaskStatus.DONE if proposal.action == "complete" else TaskStatus.TODO
                    task = self._tasks.update(
                        proposal.task_id,
                        TaskPatch(status=target),
                        expected_version=pending.task_version,
                    )
            except (LookupError, TaskConflictError, ReminderConflictError):
                return CommandResult(
                    text="המשימה השתנתה או אינה קיימת. יש לבקש את הפעולה מחדש.",
                    mutated=False,
                )
            return self._task_result(task)

    def handle(self, message: str) -> CommandResult | None:
        with self._lock:
            command = parse_reminder_command(message)
            if isinstance(command, CommandResult):
                return command
            proposal = (
                Proposal(
                    action=command.action,
                    title=None,
                    task_id=command.task_id,
                    reminder_id=command.reminder_id,
                    confidence=1.0,
                )
                if command is not None
                else None
            )
            now = self._clock()
            date_message = _resolve_next_hour(message, now, self._timezone)
            if date_message is None:
                self._pending = None
                return CommandResult(text="נא לציין מועד אחד מדויק.", mutated=False)
            date_message = _resolve_weekday(date_message, now, self._timezone)
            if date_message is None:
                self._pending = None
                return CommandResult(
                    text="היום בשבוע אינו חד־משמעי. נא לציין תאריך מלא, למשל 25/12/2026.",
                    mutated=False,
                )
            if proposal is None and self._due_draft is not None:
                return self._handle_due_draft(date_message, self._due_draft)
            if proposal is None and self._snooze_draft is not None:
                snooze_draft = self._snooze_draft
                if time.monotonic() > snooze_draft.expires_at:
                    self._snooze_draft = None
                    return CommandResult(text="הבקשה פגה. נא לבקש שוב.", mutated=False)
                minutes = parse_snooze_minutes(message)
                if minutes is None:
                    return CommandResult(
                        text="לכמה זמן לדחות? כתוב למשל 10 דקות או 2 שעות.", mutated=False
                    )
                return self._preview(
                    snooze_draft.proposal,
                    None,
                    f"{snooze_draft.description} למשך {minutes} דקות",
                    snooze_draft.scheduled_at,
                    snooze_minutes=minutes,
                )
            self._pending = None
            resolved_message = date_message
            normalized_message = " ".join(date_message.split())
            if proposal is None and _PERMANENT_DELETE.fullmatch(normalized_message):
                return CommandResult(
                    text="לא ניתן לבצע פעולה זו. הפעולה אינה נתמכת.", mutated=False
                )
            priority_match = _IMPLICIT_PRIORITY.fullmatch(" ".join(date_message.split()))
            if proposal is None and priority_match is not None:
                if self._last_task_id is None:
                    return CommandResult(
                        text="לא ברור לאיזו משימה הכוונה. נא לציין מספר משימה.",
                        mutated=False,
                    )
                resolved_message = f"משימה {self._last_task_id}"
                proposal = Proposal(
                    action="update",
                    title=None,
                    task_id=self._last_task_id,
                    priority=_PRIORITY_VALUES[priority_match.group(1)],
                    confidence=1.0,
                )
            if proposal is None and _CONTEXT_ACTION.match(date_message):
                references = list(_CONTEXT_REFERENCE.finditer(date_message))
                if len(references) == 1 and not _EXPLICIT_TASK_REFERENCE.search(date_message):
                    if self._last_task_id is None:
                        return CommandResult(
                            text="לא ברור לאיזו משימה הכוונה. נא לציין מספר משימה.",
                            mutated=False,
                        )
                    resolved_message = _CONTEXT_REFERENCE.sub(
                        f"משימה {self._last_task_id}", date_message, count=1
                    )
                    task_ref = rf"משימה\s+{self._last_task_id}"
                    if re.fullmatch(
                        rf"(?:תמחק|מחק|מחקי)\s+(?:את\s+)?{task_ref}",
                        resolved_message,
                    ):
                        proposal = Proposal(
                            action="delete",
                            title=None,
                            task_id=self._last_task_id,
                            confidence=1.0,
                        )
                    elif re.fullmatch(
                        rf"(?:תעביר|תעבירי|העבר|העבירי)\s+(?:את\s+)?{task_ref}\s+לדחוף",
                        resolved_message,
                    ):
                        proposal = Proposal(
                            action="update",
                            title=None,
                            task_id=self._last_task_id,
                            priority="high",
                            confidence=1.0,
                        )
            if (
                proposal is None
                and resolved_message == date_message
                and _CONTEXT_ACTION.match(date_message)
                and re.search(r"(?<!\w)ה?משימ(?:ה|ת)(?!\w)", date_message)
                and not _EXPLICIT_TASK_REFERENCE.search(date_message)
            ):
                return CommandResult(
                    text="לא ברור לאיזו משימה הכוונה. נא לציין מספר משימה.", mutated=False
                )
            explicit_due = _CREATION_WITH_DUE.fullmatch(normalized_message)
            if (
                proposal is None
                and explicit_due is not None
                and _TASK_DUE_PREFIX.fullmatch(explicit_due.group("title"))
            ):
                try:
                    due_date, due_time = _parse_explicit_due(explicit_due, now, self._timezone)
                    local_datetime_to_utc(datetime.combine(due_date, due_time), self._timezone.key)
                except NonexistentLocalTime:
                    return CommandResult(
                        text="השעה אינה קיימת. נא לבחור שעה אחרת בפורמט HH:MM.", mutated=False
                    )
                except AmbiguousLocalTime:
                    return CommandResult(
                        text="השעה אינה חד־משמעית. נא לבחור שעה אחרת בפורמט HH:MM.",
                        mutated=False,
                    )
                except (ValueError, OverflowError):
                    return CommandResult(
                        text="התאריך או השעה אינם תקינים. נא לציין מועד מדויק.", mutated=False
                    )
            if proposal is None:
                if self._provider is None or self._usage is None:
                    return None
                if len(message) > 1000 or len(message.encode("utf-8")) > 2000:
                    return CommandResult(text="ההודעה ארוכה מדי לעיבוד AI.", mutated=False)
                try:
                    attempt_id = self._usage.start(self._clock())
                except DailyLimitReached:
                    return CommandResult(text="הגעת למגבלת בקשות ה־AI היומית.", mutated=False)
                except sqlite3.Error:
                    logger.error("AI usage tracking unavailable")
                    return CommandResult(text="לא ניתן לבדוק את מגבלת ה־AI כרגע.", mutated=False)
                try:
                    result = self._provider.propose(resolved_message)
                except ProviderError as error:
                    try:
                        self._usage.finish(attempt_id, "failed", None, None)
                    except sqlite3.Error:
                        logger.error("AI usage result could not be recorded")
                    logger.warning("AI provider request failed: %s", error.category.value)
                    return CommandResult(text="לא הצלחתי לעבד את ההודעה באמצעות AI.", mutated=False)
                try:
                    self._usage.finish(
                        attempt_id, "completed", result.input_tokens, result.output_tokens
                    )
                except sqlite3.Error:
                    logger.error("AI usage result could not be recorded")
                    return CommandResult(text="לא ניתן לרשום את השימוש ב־AI כרגע.", mutated=False)
                proposal = result.proposal
            if proposal.confidence < 0.9 or proposal.action == "clarify":
                return CommandResult(text="לא הבנתי בביטחון. אפשר לנסח מחדש?", mutated=False)
            if proposal.action == "reject":
                return CommandResult(
                    text="לא ניתן לבצע פעולה זו. הפעולה אינה נתמכת.", mutated=False
                )
            if proposal.action == "list_reminders":
                self._last_task_id = None
                if self._reminders is None:
                    return CommandResult(text="לא ניתן להציג תזכורות כרגע.", mutated=False)
                reminders = self._reminders.list()
                lines = []
                for reminder in reminders[:100]:
                    task = self._tasks.get(reminder.task_id)
                    if task is None:
                        continue
                    display = reminder.scheduled_at.astimezone(self._timezone).strftime(
                        "%d/%m/%Y %H:%M"
                    )
                    lines.append(
                        f"תזכורת {reminder.id}: משימה {task.id} - {task.title} ({display})"
                    )
                if not lines:
                    return CommandResult(text="אין תזכורות להצגה.", mutated=False)
                if len(reminders) > 100:
                    lines.append("מוצגות 100 התזכורות הראשונות.")
                return CommandResult(text="\n".join(lines), mutated=False)
            if proposal.action == "snooze_reminder":
                if self._reminders is None:
                    return CommandResult(text="לא ניתן לדחות תזכורת כרגע.", mutated=False)
                reminder_id = proposal.reminder_id
                reference = (
                    _reference(message, reminder_id, reminder=True)
                    if reminder_id is not None
                    else None
                )
                if reminder_id is None or reference is None:
                    return CommandResult(text="נא לציין מספר תזכורת, למשל תזכורת 1.", mutated=False)
                selected_reminder = self._reminders.get(reminder_id)
                if selected_reminder is None:
                    return CommandResult(text="לא נמצאה תזכורת במספר הזה.", mutated=False)
                description = (
                    f"לדחות את תזכורת {selected_reminder.id} למשימה {selected_reminder.task_id}"
                )
                minutes = parse_snooze_minutes(message, reference)
                if minutes is None:
                    self._snooze_draft = SnoozeDraft(
                        proposal,
                        description,
                        selected_reminder.scheduled_at,
                        time.monotonic() + 300,
                    )
                    return CommandResult(
                        text="לכמה זמן לדחות? כתוב למשל 10 דקות או 2 שעות.", mutated=False
                    )
                return self._preview(
                    proposal,
                    None,
                    f"{description} למשך {minutes} דקות",
                    selected_reminder.scheduled_at,
                    snooze_minutes=minutes,
                )
            if proposal.action == "list":
                status = TaskStatus(proposal.status) if proposal.status is not None else None
                priority = TaskPriority(proposal.priority) if proposal.priority else None
                tasks, total = self._tasks.list_tasks(
                    proposal.search, status, 20, 0, priority=priority
                )
                self._last_task_id = tasks[0].id if total == 1 and len(tasks) == 1 else None
                if not tasks:
                    return CommandResult(text="אין משימות להצגה.", mutated=False)
                lines = [task_list_line(task) for task in tasks]
                if proposal.priority is not None:
                    lines.insert(0, f"עדיפות: {_PRIORITY_LABELS[proposal.priority]}")
                if proposal.search is not None:
                    lines.insert(0, f"חיפוש: {proposal.search}")
                if proposal.status is not None:
                    lines.insert(0, f"מצב: {_STATUS_LABELS[proposal.status]}")
                return CommandResult(
                    text="\n".join(lines) + f"\n({len(tasks)}/{total})", mutated=False
                )

            if proposal.action == "get":
                task_id = proposal.task_id
                if task_id is None or _reference(resolved_message, task_id, reminder=False) is None:
                    return CommandResult(text="נא לציין מספר משימה, למשל משימה 1.", mutated=False)
                task = self._tasks.get(task_id)
                if task is None:
                    return CommandResult(text="לא נמצאה משימה במספר הזה.", mutated=False)
                self._last_task_id = task.id
                due = (
                    task.due_at.astimezone(self._timezone).strftime("%d/%m/%Y %H:%M")
                    if task.due_at is not None
                    else "ללא מועד"
                )
                lines = [
                    f"משימה {task.id}: {task.title}",
                    f"מצב: {_STATUS_LABELS[task.status.value]}",
                    f"עדיפות: {_PRIORITY_LABELS[task.priority.value]}",
                    f"מועד: {due}",
                ]
                if task.notes:
                    lines.append(f"הערות: {task.notes}")
                return CommandResult(text="\n".join(lines), mutated=False)

            version = None
            if proposal.action in {
                "update",
                "complete",
                "reopen",
                "delete",
                "restore",
                "create_reminder",
            }:
                task_id = proposal.task_id
                if task_id is None or _reference(resolved_message, task_id, reminder=False) is None:
                    return CommandResult(text="נא לציין מספר משימה, למשל משימה 1.", mutated=False)
                task = (
                    self._tasks.get_deleted(task_id)
                    if proposal.action == "restore"
                    else self._tasks.get(task_id)
                )
                if task is None:
                    return CommandResult(text="לא נמצאה משימה במספר הזה.", mutated=False)
                self._last_task_id = task.id
                if proposal.action in {"complete", "reopen"}:
                    target = TaskStatus.DONE if proposal.action == "complete" else TaskStatus.TODO
                    if task.status is target:
                        return CommandResult(text="המשימה כבר נמצאת במצב המבוקש.", mutated=False)
                version = task.version
                description = f"משימה {task.id}: {task.title}"
                if proposal.action == "create_reminder":
                    if self._reminders is None:
                        return CommandResult(text="לא ניתן ליצור תזכורת כרגע.", mutated=False)
                    if task.due_at is None:
                        return CommandResult(
                            text="למשימה אין מועד. יש לקבוע לה מועד לפני יצירת התזכורת.",
                            mutated=False,
                        )
                    display = task.due_at.astimezone(self._timezone).strftime("%d/%m/%Y %H:%M")
                    return self._preview(
                        proposal,
                        version,
                        f"ליצור תזכורת עבור {description} במועד {display}",
                        task.due_at,
                    )
                if proposal.action == "update":
                    description = (
                        f"לעדכן את {description}? הפרטים החדשים: {_describe_fields(proposal)}"
                    )
                    if proposal.due_date is not None or proposal.clear_due:
                        description += "; תזכורות קיימות לא ישתנו"
                else:
                    operation = {
                        "complete": "לסמן כהושלמה",
                        "reopen": "לפתוח מחדש",
                        "delete": "להעביר לפח (ניתן לשחזור)",
                        "restore": "לשחזר",
                    }[proposal.action]
                    description = f"{operation} את {description}"
            else:
                description = f"ליצור משימה: {_describe_fields(proposal)}"
                if proposal.priority is None:
                    description += "; עדיפות: רגילה"

            if proposal.due_date is not None and not _due_date_matches_message(
                date.fromisoformat(proposal.due_date),
                resolved_message,
                self._clock(),
                self._timezone,
            ):
                return CommandResult(
                    text="לא זיהיתי תאריך מדויק. נא לציין למשל מחר או 25/12/2026.",
                    mutated=False,
                )
            if proposal.action == "create" or proposal.due_date is not None:
                date_draft = DueDraft(
                    proposal=proposal,
                    task_version=version,
                    description=description,
                    stage="date" if proposal.due_date is None else "time",
                    expires_at=time.monotonic() + 300,
                    due_date=date.fromisoformat(proposal.due_date)
                    if proposal.due_date is not None
                    else None,
                )
                self._due_draft = date_draft
                if date_draft.due_date is None:
                    return CommandResult(
                        text="מתי לבצע? כתוב למשל מחר 14:00 או ללא מועד.", mutated=False
                    )
                if proposal.due_time is not None and _due_time_matches_message(
                    proposal.due_time, resolved_message
                ):
                    return self._resolve_due(
                        date_draft,
                        date_draft.due_date,
                        local_time.fromisoformat(proposal.due_time),
                    )
                return CommandResult(
                    text=(
                        f"באיזו שעה בתאריך {date_draft.due_date.strftime('%d/%m/%Y')}? למשל 14:00."
                    ),
                    mutated=False,
                )
            return self._preview(proposal, version, description)
