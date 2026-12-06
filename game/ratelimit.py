"""Простые ограничители частоты для WebSocket (без внешних зависимостей, в памяти процесса)."""
import time
from collections import defaultdict, deque


class TokenBucket:
    """Ограничитель на одно соединение: короткий всплеск разрешён, дальше — не чаще `rate` в секунду."""

    def __init__(self, capacity, rate, clock=time.monotonic):
        self.capacity = float(capacity)
        self.rate = float(rate)
        self._clock = clock
        self._tokens = float(capacity)
        self._updated = clock()

    def allow(self):
        now = self._clock()
        self._tokens = min(self.capacity, self._tokens + (now - self._updated) * self.rate)
        self._updated = now
        if self._tokens >= 1:
            self._tokens -= 1
            return True
        return False


class WindowCounter:
    """Считает события по ключу (например, IP) за скользящее окно."""

    PRUNE_THRESHOLD = 5000

    def __init__(self, limit, window, clock=time.monotonic):
        self.limit = limit
        self.window = window
        self._clock = clock
        self._events = defaultdict(deque)

    def hit(self, key):
        """Регистрирует событие. Возвращает True, если лимит превышен."""
        now = self._clock()
        events = self._events[key]
        while events and now - events[0] > self.window:
            events.popleft()
        events.append(now)
        if len(self._events) > self.PRUNE_THRESHOLD:
            self._prune(now)
        return len(events) > self.limit

    def over_limit(self, key):
        """Превышен ли лимит прямо сейчас (событие не регистрируется)."""
        now = self._clock()
        events = self._events.get(key)
        if not events:
            return False
        while events and now - events[0] > self.window:
            events.popleft()
        return len(events) > self.limit

    def _prune(self, now):
        for key in [k for k, ev in self._events.items() if not ev or now - ev[-1] > self.window]:
            del self._events[key]
