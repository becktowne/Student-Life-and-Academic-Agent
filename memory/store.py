"""Simple persistent profile used for demo. Never store secrets or real private data in Git."""
import json
from pathlib import Path
import copy
import re
import pandas as pd

PROFILE_PATH = Path(__file__).resolve().parent.parent / "data" / "profile.json"
COURSES_PATH = Path(__file__).resolve().parent.parent / "data" / "processed" / "courses.csv"

MAX_TEXT = 100
MAX_ITEMS = 20
YEARS = {"Freshman", "Sophomore", "Junior", "Senior"}
SCALAR_FIELDS = {"major", "year"}
LIST_FIELDS = {"interests", "study_goals", "commitments", "enrolled_courses"}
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
        elif field == "enrolled_courses" and action == "add":
            value = value.upper()
            known = set(pd.read_csv(COURSES_PATH, dtype=str)["course_id"].str.upper())
            if value not in known:
                raise ValueError(f"'{value}' is not a known course id.")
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

_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "have", "from", "are", "was", "but", "not",
    "you", "your", "can", "will", "what", "when", "how", "should", "help", "about", "into",
    "has", "get", "need", "want", "please", "any", "some", "next", "due",
}

def _stem(word: str) -> str:
    """Very light stemming so 'exams' matches 'exam' and 'clubs' matches 'club'."""
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word

def _tokens(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", text.lower())
    return {_stem(w) for w in words if len(w) > 2 and w not in _STOPWORDS}

_TOPIC_TRIGGERS = {
    "commitments": _tokens("schedule plan week today tomorrow calendar free conflict meeting "
                           "busy available club organize prioritize workload"),
    "study_goals": _tokens("plan study goal prioritize exam grade prepare focus improve"),
    "interests": _tokens("club internship career opportunity event workshop recommend "
                         "job research activity activities"),
    "preferences": _tokens("plan schedule study time hours when today tomorrow week break "
                           "morning evening night session"),
}

_ALWAYS_INCLUDE = ("major", "year")
_SKIP = {"is_synthetic", "name"}


def retrieve_with_decisions(profile: dict, task: str) -> tuple[dict, list[dict]]:
    """Return (selected_profile, decisions). One decision per profile field.

    Decisions record field names, reasons, and matched words, never the stored values,
    so the log stays safe to share.
    """
    if not isinstance(profile, dict) or not profile:
        return {}, []

    selected, decisions = {}, []

    def decide(field, included, reason, matched=None):
        d = {"field": field, "included": included, "reason": reason}
        if matched:
            d["matched"] = sorted(matched)
        decisions.append(d)

    if not isinstance(task, str) or not task.strip():
        for key, value in profile.items():
            if key in _SKIP:
                decide(key, False, "never sent to the model")
            else:
                selected[key] = value
                decide(key, True, "empty request: keep everything")
        return selected, decisions

    task_tokens = _tokens(task)

    for key, value in profile.items():
        if key in _SKIP:
            decide(key, False, "never sent to the model")
            continue
        if key in _ALWAYS_INCLUDE:
            selected[key] = value
            decide(key, True, "core field")
            continue

        trigger_hits = task_tokens & _TOPIC_TRIGGERS.get(key, set())

        if isinstance(value, list):
            if trigger_hits:
                selected[key] = value
                decide(key, True, "topic trigger", trigger_hits)
            else:
                matches, hits = [], set()
                for item in value:
                    if isinstance(item, str):
                        overlap = task_tokens & _tokens(item)
                        if overlap:
                            matches.append(item)
                            hits |= overlap
                if matches:
                    selected[key] = matches
                    decide(key, True, f"item match ({len(matches)} of {len(value)} items)", hits)
                else:
                    decide(key, False, "no trigger word or item match")
        elif isinstance(value, dict):
            hits = trigger_hits | (task_tokens & _tokens(key))
            if hits:
                selected[key] = value
                decide(key, True, "topic trigger", hits)
            else:
                decide(key, False, "no trigger word")
        else:
            hits = task_tokens & (_tokens(key) | _tokens(str(value)))
            if hits:
                selected[key] = value
                decide(key, True, "value match", hits)
            else:
                decide(key, False, "no match")

    return selected, decisions


def retrieve_all_with_decisions(profile: dict, task: str) -> tuple[dict, list[dict]]:
    """Baseline strategy: inject every field."""
    decisions = [{"field": k, "included": True, "reason": "baseline: inject everything"}
                 for k in profile]
    return profile, decisions


STRATEGIES = {"selective": retrieve_with_decisions, "all": retrieve_all_with_decisions}

def retrieve_relevant_profile(profile: dict, task: str) -> dict:
    """Backward-compatible wrapper: just the selected profile."""
    return retrieve_with_decisions(profile, task)[0]

def retrieval_record(strategy: str, selected: dict, decisions: list[dict], profile: dict) -> dict:
    return {
        "event": "profile_retrieval",
        "strategy": strategy,
        "included": [d["field"] for d in decisions if d["included"]],
        "excluded": [d["field"] for d in decisions if not d["included"]],
        "decisions": decisions,
        "chars_full_profile": len(json.dumps(profile)),
        "chars_sent": len(json.dumps(selected)),
    }