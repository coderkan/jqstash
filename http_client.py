"""Send HTTP requests via `requests`, return the response body for jq filtering."""
import json
from dataclasses import dataclass

import requests

from config import REQUEST_TIMEOUT_SECONDS


class RequestError(Exception):
    pass


@dataclass
class RequestResult:
    status_code: int
    body: str


def _parse_headers(raw: str) -> dict[str, str]:
    headers = {}
    for pair in raw.split(","):
        pair = pair.strip()
        if not pair or ":" not in pair:
            continue
        key, _, value = pair.partition(":")
        headers[key.strip()] = value.strip()
    return headers


def send_request(method: str, url: str, headers_raw: str = "", body_raw: str = "") -> RequestResult:
    method = (method or "GET").strip().upper()
    url = url.strip()
    if not url:
        raise RequestError("URL is required")

    headers = _parse_headers(headers_raw)
    body_raw = body_raw.strip()

    kwargs = {"headers": headers, "timeout": REQUEST_TIMEOUT_SECONDS}
    if body_raw:
        try:
            kwargs["json"] = json.loads(body_raw)
        except json.JSONDecodeError:
            kwargs["data"] = body_raw

    try:
        response = requests.request(method, url, **kwargs)
    except requests.RequestException as exc:
        raise RequestError(str(exc)) from exc

    try:
        body = json.dumps(response.json(), indent=2, ensure_ascii=False)
    except ValueError:
        body = response.text

    return RequestResult(status_code=response.status_code, body=body)
