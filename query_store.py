"""Load/save saved queries from ~/.jq_queries.json."""
import json
import uuid
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone

from config import QUERIES_FILE, QUERIES_VERSION


@dataclass
class Query:
    id: str
    name: str
    filter: str
    description: str = ""
    tags: list[str] = field(default_factory=list)
    created_at: str = ""
    last_used: str | None = None
    usage_count: int = 0


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class QueryStore:
    def __init__(self, path=QUERIES_FILE):
        self.path = path
        self.queries: list[Query] = []
        self.load()

    def load(self) -> None:
        if not self.path.exists():
            self.queries = []
            return
        data = json.loads(self.path.read_text())
        self.queries = [Query(**q) for q in data.get("queries", [])]

    def save(self) -> None:
        data = {
            "version": QUERIES_VERSION,
            "queries": [asdict(q) for q in self.queries],
        }
        self.path.write_text(json.dumps(data, indent=2, ensure_ascii=False))

    def add(self, name: str, filter_: str, description: str = "", tags: list[str] | None = None) -> Query:
        q = Query(
            id=f"q_{uuid.uuid4().hex[:8]}",
            name=name,
            filter=filter_,
            description=description,
            tags=tags or [],
            created_at=_now(),
        )
        self.queries.append(q)
        self.save()
        return q

    def delete(self, query_id: str) -> None:
        self.queries = [q for q in self.queries if q.id != query_id]
        self.save()

    def mark_used(self, query_id: str) -> None:
        for q in self.queries:
            if q.id == query_id:
                q.usage_count += 1
                q.last_used = _now()
                break
        self.save()

    def search(self, term: str) -> list[Query]:
        term = term.lower()
        if not term:
            return list(self.queries)
        return [
            q for q in self.queries
            if term in q.name.lower()
            or term in q.filter.lower()
            or term in q.description.lower()
            or any(term in t.lower() for t in q.tags)
        ]
