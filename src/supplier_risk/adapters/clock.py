"""The system clock: the Clock port. Only adapters and interfaces read the real time."""

import time
from datetime import UTC, date, datetime


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)

    def today(self) -> date:
        return date.today()

    def monotonic(self) -> float:
        return time.monotonic()
