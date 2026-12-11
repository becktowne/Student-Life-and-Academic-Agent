"""Simple persistent profile used for demo. Never store secrets or real private data in Git."""
import json
from pathlib import Path
import copy
import re

PROFILE_PATH = Path(__file__).resolve().parent.parent / "data" / "profile.json"

MAX_TEXT = 100
MAX_ITEMS = 20
YEARS = {"Freshman", "Sophomore", "Junior", "Senior"}
SCALAR_FIELDS = {"major", "year"}
LIST_FIELDS = {"interests", "study_goals", "commitments"}
_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")

def _time(v: str) -> str:
    if not _TIME.match(v):
        raise ValueError("Time must be HH:MM in 24-hour format, for example 06:00.")
    return v

def _int_between(lo: int, hi: int):
    def check(v: str) -> int:
        try:
            n = int(v)
        except ValueError:
            raise ValueError("Value must be a whole number")
        if not lo <= n <= hi:
            raise ValueError(f"Value must be between {lo} and {hi}")
        return n
    return check

PREF_VALIDATORS = {
    "study_hours_start": _time,
    "study_hours_end": _time,
    "max_daily_study_hours": _int_between(1, 12),
    "session_minutes": _int_between(15, 240),
}

def apply_update(profile: dict, field: str, action: str, value) -> dict:
    """Return an updated copy of the profile, or raise ValueError with a clear message."""
    if not isinstance(field, str) or not isinstance(action, str):
        raise ValueError("field and action must be strings.")
    value = str(value).strip()
    if not value:
        raise ValueError("value is required.")
    if len(value) > MAX_TEXT:
        raise ValueError(f"value is too long (max {MAX_TEXT} characters).")

    updated = copy.deepcopy(profile)

    if field in SCALAR_FIELDS:
        if action != "set":
            raise ValueError(f"{field} only supports action 'set'.")
        if field == "year" and value not in YEARS:
            raise ValueError(f"year must be one of {sorted(YEARS)}.")
        updated[field] = value

    elif field in LIST_FIELDS:
        items = list(updated.get(field, []))
        if action == "add":
            if value.lower() not in (i.lower() for i in items):
                if len(items) >= MAX_ITEMS:
                    raise ValueError(f"{field} is full (max {MAX_ITEMS} items).")
                items.append(value)
        elif action == "remove":
            kept = [i for i in items if i.lower() != value.lower()]
            if len(kept) == len(items):
                raise ValueError(f"'{value}' is not in {field}.")
            items = kept
        else:
            raise ValueError(f"{field} supports actions 'add' and 'remove'.")
        updated[field] = items

    elif field.startswith("preferences."):
        key = field.split(".", 1)[1]
        if key not in PREF_VALIDATORS:
            raise ValueError(f"Unknown preference. Allowed: {sorted(PREF_VALIDATORS)}.")
        if action != "set":
            raise ValueError("Preferences only support action 'set'.")
        prefs = dict(updated.get("preferences", {}))
        prefs[key] = PREF_VALIDATORS[key](value)
        updated["preferences"] = prefs

    else:
        allowed = sorted(SCALAR_FIELDS | LIST_FIELDS) + [f"preferences.{k}" for k in PREF_VALIDATORS]
        raise ValueError(f"Unknown field '{field}'. Allowed fields: {allowed}.")

    return updated

def update_profile_tool(field: str, action: str, value: str, path=PROFILE_PATH) -> dict:
    try:
        profile = load_profile(path)
        updated = apply_update(profile, field, action, value)
        save_profile(path, updated)
        return {"ok": True, "field": field, "action": action, "profile": updated}
    except (ValueError, OSError) as e:        # JSON decode errors are ValueErrors too
        return {"ok": False, "error": str(e)}

def load_profile(path: str | Path) -> dict:
    file = Path(path)
    if not file.exists():
        return dict(PROFILE_PATH)
    data = json.loads(file.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Profile must be a JSON object")
    return data

def save_profile(path: str | Path, profile: dict) -> None:
    file = Path(path)
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps(profile, indent=2), encoding="utf-8")

def retrieve_relevant_profile(profile: dict, task: str) -> dict:
    # Starter baseline: inject all stored profile fields (NOT selective retrieval).
    # TODO (students): Implement a second memory strategy: keyword, embedding,
    # summary, or other selective retrieval. Compare against this baseline.
    return profile
