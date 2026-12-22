from datetime import UTC, datetime
from zoneinfo import ZoneInfo


class NonexistentLocalTime(ValueError):
    pass


class AmbiguousLocalTime(ValueError):
    pass


def local_datetime_to_utc(local_value: datetime, timezone: str) -> datetime:
    if local_value.tzinfo is not None:
        raise ValueError("Expected a naive local datetime")

    zone = ZoneInfo(timezone)
    candidates: set[datetime] = set()
    for fold in (0, 1):
        try:
            candidate = local_value.replace(tzinfo=zone, fold=fold).astimezone(UTC)
            round_trip = candidate.astimezone(zone).replace(tzinfo=None)
        except OverflowError as error:
            raise ValueError("Local time is outside the supported range") from error
        if round_trip == local_value:
            candidates.add(candidate)

    if not candidates:
        raise NonexistentLocalTime(f"Local time does not exist in {timezone}: {local_value}")
    if len(candidates) > 1:
        raise AmbiguousLocalTime(f"Local time is ambiguous in {timezone}: {local_value}")
    return candidates.pop()
