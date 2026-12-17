"""In-memory sessions. Credentials live only here and are dropped after the idle timeout."""
import secrets
import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field

from . import config


class RateLimiter:
    def __init__(self, limit: int, window: float = 60.0):
        self.limit, self.window = limit, window
        self._hits: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = time.time()
        with self._lock:
            q = self._hits[key]
            while q and now - q[0] > self.window:
                q.popleft()
            if len(q) >= self.limit:
                return False
            q.append(now)
            return True


@dataclass
class Session:
    id: str
    engine: object
    database: str
    host: str
    schema: object
    collection: str
    job: object
    notes: str = ""
    history: list = field(default_factory=list)
    last_used: float = field(default_factory=time.time)
    demo: bool = False


class SessionStore:
    def __init__(self):
        self._items: dict[str, Session] = {}
        self._lock = threading.Lock()

    def create(self, **kwargs) -> Session:
        s = Session(id=secrets.token_urlsafe(24), **kwargs)
        with self._lock:
            self._reap()
            self._items[s.id] = s
        return s

    def get(self, sid: str | None) -> Session | None:
        if not sid:
            return None
        with self._lock:
            self._reap()
            s = self._items.get(sid)
            if s:
                s.last_used = time.time()
            return s

    def delete(self, sid: str) -> None:
        with self._lock:
            s = self._items.pop(sid, None)
        if s:
            s.engine.dispose()

    def _reap(self) -> None:
        cutoff = time.time() - config.SESSION_TTL_MIN * 60
        for sid in [k for k, v in self._items.items() if v.last_used < cutoff]:
            self._items.pop(sid).engine.dispose()


store = SessionStore()
query_limiter = RateLimiter(config.QUERIES_PER_MIN)
connect_limiter = RateLimiter(config.CONNECTS_PER_MIN)
