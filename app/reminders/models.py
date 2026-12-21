from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class Reminder:
    id: int
    task_id: int
    scheduled_at: datetime
