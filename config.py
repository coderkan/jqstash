"""Paths and constants."""
from pathlib import Path

QUERIES_FILE = Path.home() / ".jq_queries.json"
QUERIES_VERSION = "1.0"
JQ_TIMEOUT_SECONDS = 5

JSON_HISTORY_FILE = Path.home() / ".jq_json_history.json"
JSON_HISTORY_MAX = 10

REQUEST_TIMEOUT_SECONDS = 10

REQUEST_HISTORY_FILE = Path.home() / ".jq_request_history.json"
REQUEST_HISTORY_MAX = 10
