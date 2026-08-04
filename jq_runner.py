"""Run jq subprocess, capture output."""
import subprocess

from config import JQ_TIMEOUT_SECONDS


class JqError(Exception):
    pass


def run_jq(json_input: str, filter_: str) -> str:
    try:
        result = subprocess.run(
            ["jq", filter_],
            input=json_input,
            capture_output=True,
            text=True,
            timeout=JQ_TIMEOUT_SECONDS,
        )
    except FileNotFoundError:
        raise JqError("jq not found on PATH. Install jq to continue.")
    except subprocess.TimeoutExpired:
        raise JqError(f"jq timed out after {JQ_TIMEOUT_SECONDS}s")

    if result.returncode != 0:
        raise JqError(result.stderr.strip() or "jq failed")

    return result.stdout
