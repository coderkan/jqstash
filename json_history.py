"""Load/save recent JSON paste history."""
import json
import uuid
from dataclasses import dataclass, asdict
from datetime import datetime, timezone

from config import JSON_HISTORY_FILE, JSON_HISTORY_MAX


@dataclass
class JsonHistoryEntry:
    id: str
    text: str
    created_at: str


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class JsonHistoryStore:
    def __init__(self, path=JSON_HISTORY_FILE, max_items: int = JSON_HISTORY_MAX):
        self.path = path
        self.max_items = max_items
        self.entries: list[JsonHistoryEntry] = []
        self.load()

    def load(self) -> None:
        if not self.path.exists():
            self.entries = []
            return
        data = json.loads(self.path.read_text())
        self.entries = [JsonHistoryEntry(**e) for e in data.get("entries", [])]

    def save(self) -> None:
        data = {"entries": [asdict(e) for e in self.entries]}
        self.path.write_text(json.dumps(data, indent=2, ensure_ascii=False))

    def add(self, text: str) -> None:
        text = text.strip()
        if not text:
            return
        self.entries = [e for e in self.entries if e.text != text]
        self.entries.insert(0, JsonHistoryEntry(id=f"h_{uuid.uuid4().hex[:8]}", text=text, created_at=_now()))
        self.entries = self.entries[: self.max_items]
        self.save()
