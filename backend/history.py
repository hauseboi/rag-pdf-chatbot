import json
import os
from config import HISTORY_FILE


def read_history() -> dict:
    """Load session history from disk. Always returns a valid structure."""
    if not os.path.exists(HISTORY_FILE):
        return {"sessions": []}
    try:
        with open(HISTORY_FILE, "r") as f:
            data = json.load(f)
            if "sessions" not in data:
                data["sessions"] = []
            return data
    except Exception:
        return {"sessions": []}


def write_history(data: dict) -> None:
    """Persist session history to disk."""
    with open(HISTORY_FILE, "w") as f:
        json.dump(data, f, indent=2)
