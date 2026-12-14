"""A synthetic, single-day meeting room for the offline demo."""

from threading import Lock


class Room:
    def __init__(self):
        self._slots: set[tuple[int, int]] = set()
        self._lock = Lock()

    def book(self, start: int, end: int) -> bool:
        if not 0 <= start < end <= 24:
            return False
        with self._lock:
            if any(start < right and left < end for left, right in self._slots):
                return False
            self._slots.add((start, end))
            return True

    def cancel(self, start: int, end: int) -> bool:
        with self._lock:
            if (start, end) not in self._slots:
                return False
            self._slots.remove((start, end))
            return True
