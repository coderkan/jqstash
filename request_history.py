"""Load/save recent HTTP request configs (method, url, headers, body)."""
import json
import uuid
from dataclasses import dataclass, asdict
from datetime import datetime, timezone

from config import REQUEST_HISTORY_FILE, REQUEST_HISTORY_MAX


@dataclass
class RequestHistoryEntry:
    id: str
    method: str
    url: str
    headers: str
    body: str
    created_at: str


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class RequestHistoryStore:
    def __init__(self, path=REQUEST_HISTORY_FILE, max_items: int = REQUEST_HISTORY_MAX):
        self.path = path
        self.max_items = max_items
        self.entries: list[RequestHistoryEntry] = []
        self.load()

    def load(self) -> None:
        if not self.path.exists():
            self.entries = []
            return
        data = json.loads(self.path.read_text())
        self.entries = [RequestHistoryEntry(**e) for e in data.get("entries", [])]

    def save(self) -> None:
        data = {"entries": [asdict(e) for e in self.entries]}
        self.path.write_text(json.dumps(data, indent=2, ensure_ascii=False))

    def add(self, method: str, url: str, headers: str, body: str) -> None:
        method = (method or "GET").strip().upper()
        url = url.strip()
        if not url:
            return
        headers = headers.strip()
        body = body.strip()
        self.entries = [
            e for e in self.entries
            if (e.method, e.url, e.headers, e.body) != (method, url, headers, body)
        ]
        self.entries.insert(0, RequestHistoryEntry(
            id=f"r_{uuid.uuid4().hex[:8]}",
            method=method,
            url=url,
            headers=headers,
            body=body,
            created_at=_now(),
        ))
        self.entries = self.entries[: self.max_items]
        self.save()
