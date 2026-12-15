from collections import defaultdict, deque
from collections.abc import Callable
from threading import Lock

Clock = Callable[[], float]


class SenderRateLimiter:
    def __init__(self, limit: int, window_seconds: float, clock: Clock) -> None:
        if limit < 1 or window_seconds <= 0:
            raise ValueError("Rate limit and window must be positive")
        self._limit = limit
        self._window_seconds = window_seconds
        self._clock = clock
        self._requests: dict[str, deque[float]] = defaultdict(deque)
        self._lock = Lock()

    def allow(self, sender: str) -> bool:
        now = self._clock()
        cutoff = now - self._window_seconds
        with self._lock:
            request_times = self._requests[sender]
            while request_times and request_times[0] <= cutoff:
                request_times.popleft()
            if len(request_times) >= self._limit:
                return False
            request_times.append(now)
            return True
