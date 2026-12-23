import re
from datetime import UTC, date, datetime, timedelta
from datetime import time as local_time
from zoneinfo import ZoneInfo

WEEKDAY_REFERENCE = re.compile(
    r"(?<!\w)(?P<prefix>[בל]?)יום\s+"
    r"(?P<day>ראשון|שני|שלישי|רביעי|חמישי|שישי|שבת)(?!\w)"
)
WEEKDAY_NUMBERS = {
    "ראשון": 6,
    "שני": 0,
    "שלישי": 1,
    "רביעי": 2,
    "חמישי": 3,
    "שישי": 4,
    "שבת": 5,
}
NEXT_HOUR_REFERENCE = re.compile(r"(?<!\w)(?:לשעה הבאה|בעוד שעה)(?!\w)")
HEBREW_MONTHS = {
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
NAMED_DATE = re.compile(r"(?<!\d)(\d{1,2})\s+ב(" + "|".join(HEBREW_MONTHS) + r")\s+(\d{4})(?!\d)")
NAMED_MONTH_DAY = re.compile(r"(?<!\d)\d{1,2}\s+ב(?:" + "|".join(HEBREW_MONTHS) + r")(?!\w)")
CREATION_WITH_DUE = re.compile(
    r"(?P<title>.+?)\s+"
    r"(?:(?:ב-?|ל-?|בתאריך\s+)?"
    r"(?:(?P<day>\d{1,2})\s+ב(?P<month>"
    + "|".join(HEBREW_MONTHS)
    + r")\s+(?P<year>\d{4})|(?P<numeric>\d{1,2}/\d{1,2}/\d{4}|\d{4}-\d{2}-\d{2}))"
    r"|(?P<relative>היום|מחר|מחרתיים))\s+"
    r"(?:(?:בשעה\s+|ב-?))?(?P<hour>\d{1,2}):(?P<minute>\d{2})"
)


def parse_explicit_due(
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
            HEBREW_MONTHS[match.group("month")],
            int(match.group("day")),
        )
    return date_value, time_value


def resolve_next_hour(message: str, now: datetime, timezone: ZoneInfo) -> str | None:
    matches = list(NEXT_HOUR_REFERENCE.finditer(message))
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
        or WEEKDAY_REFERENCE.search(before + " " + after)
    ):
        return None
    if now.utcoffset() is None:
        raise ValueError("The injected clock must return an aware datetime")
    target = (now.astimezone(UTC) + timedelta(hours=1)).astimezone(timezone)
    return before + target.strftime("%d/%m/%Y %H:%M") + after


def resolve_weekday(message: str, now: datetime, timezone: ZoneInfo) -> str | None:
    matches = list(WEEKDAY_REFERENCE.finditer(message))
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
    days = (WEEKDAY_NUMBERS[match.group("day")] - local_date.weekday()) % 7
    if days == 0:
        return None
    resolved = (local_date + timedelta(days=days)).strftime("%d/%m/%Y")
    return message[: match.start()] + match.group("prefix") + resolved + message[match.end() :]


def due_date_matches_message(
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
    for day, month, year in NAMED_DATE.findall(message):
        try:
            expected.append(date(int(year), HEBREW_MONTHS[month], int(day)))
        except ValueError:
            return False
    return bool(expected) and all(value == due_date for value in expected)


def due_time_matches_message(due_time: str, message: str) -> bool:
    hour, minute = due_time.split(":")
    hour_pattern = f"0?{int(hour)}" if int(hour) < 10 else hour
    return re.search(rf"(?<!\d){hour_pattern}:{minute}(?!\d)", message) is not None
