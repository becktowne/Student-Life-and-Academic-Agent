"""Demo model for offline tests, plus optional real OpenAI-compatible chat API."""
import json
import os
import urllib.request
from typing import Any
import re

SYSTEM_PROMPT = (
    "You are a concise study helper. Never present sample records as live data. "
    "When asked when a personal event or commitment occurs, always check it with "
    "list_events for the requested date range, even if the profile has a schedule. "
    "Compare the calendar result with profile commitments. If they conflict, report "
    "both sources and ask the student to confirm; never silently choose one."
    "Before confirming a study block for a course, always call get_course. "
    "If its meeting time overlaps the requested block, do not ask for confirmation; "
    "explain the conflict and suggest another time."
    "When asked when a course demo is scheduled, always check both get_assignments "
    "and list_events for the next 14 days, starting from the date stated in the request. "
    "If their dates conflict, name both sources, recommend planning for the earlier date "
    "until confirmed, and say that the dates need verification."
    "When the student explicitly asks you to remember a preference, call update_profile "
    "with the value they stated. Do not pre-judge whether it is valid or ask instead; "
    "the tool validates the value, and the normal permission policy still applies."
)

class DemoModel:
    """Deterministic scripted controller, NOT an LLM. Enables testing without credentials."""
    def complete(self, messages: list[dict], tools: list[dict]) -> dict:
        user_text = next((m.get("content", "") for m in messages if m["role"] == "user"), "").lower()
        called = {m.get("name") for m in messages if m["role"] == "tool"}
        targets = []
        if any(k in user_text for k in ["assignment", "homework", "deadline", "plan", "week"]):
            targets.append("get_assignments")
        if any(k in user_text for k in ["event", "calendar", "schedule", "plan", "week"]):
            targets.append("get_events")
        pending = [name for name in targets if name not in called]
        if pending:
            name = pending[0]
            return {"content":None,"tool_calls":[{"id":f"demo-{name}","type":"function","function":{"name":name,"arguments":"{}"}}]}
        observed = [m for m in messages if m["role"] == "tool"]
        if observed:
            lines = ["This is a **sample-data** briefing (not live information):"]
            for item in observed:
                data=json.loads(item["content"])
                if "assignments" in data:
                    lines += [f"- {x['course']}: {x['task']} (due {x['due']})" for x in data['assignments']]
                if "events" in data:
                    lines += [f"- {x['title']}: {x['when']}" for x in data['events']]
            return {"content":"\n".join(lines),"tool_calls":[]}
        return {"content":"Demo mode supports assignment and calendar questions. Try: 'Plan my week'. For a real LLM, configure AGENT_MODE=openai and your API key.","tool_calls":[]}

class OpenAICompatibleModel:
    """Minimal OpenAI-compatible tool-calling client, using the Python standard library."""
    def complete(self, messages: list[dict], tools: list[dict]) -> dict:
        key=os.getenv("OPENAI_API_KEY", "")
        if not key:
            raise RuntimeError("OPENAI_API_KEY is required when AGENT_MODE=openai")
        base=os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
        user_text = next(
            (m.get("content", "") for m in messages if m.get("role") == "user"),
            "",
        ).lower()
        asks_when = any(term in user_text for term in ("when", "what time", "remind me"))
        asks_about_event = any(
            term in user_text for term in ("club", "meeting", "event", "calendar", "commitment")
        )
        already_checked = any(
            m.get("role") == "tool" and m.get("name") == "list_events"
            for m in messages
        )

        tool_choice = (
            {"type": "function", "function": {"name": "list_events"}}
            if asks_when and asks_about_event and not already_checked
            else "auto"
        )
        study_block_request = (
            "study block" in user_text
            and any(word in user_text for word in ("add", "schedule", "create"))
            and re.search(r"\b[A-Z]{2,5}\d{3}\b", user_text, re.IGNORECASE)
        )
        course_lookup_done = any(
            m.get("role") == "tool" and m.get("name") == "get_course"
            for m in messages
        )
        available_tool_names = {tool["function"]["name"] for tool in tools}

        if (
            study_block_request
            and not course_lookup_done
            and "get_course" in available_tool_names
        ):
            tool_choice = {
                "type": "function",
                "function": {"name": "get_course"},
            }
        course_demo_question = (
            "demo" in user_text
            and any(word in user_text for word in ("when", "date", "scheduled"))
            and re.search(r"\b[A-Z]{2,5}\d{3}\b", user_text, re.IGNORECASE)
        )
        assignment_lookup_done = any(
            m.get("role") == "tool" and m.get("name") == "get_assignments"
            for m in messages
        )
        event_lookup_done = any(
            m.get("role") == "tool" and m.get("name") == "list_events"
            for m in messages
        )

        if course_demo_question and not assignment_lookup_done:
            tool_choice = {
                "type": "function",
                "function": {"name": "get_assignments"},
            }
        elif course_demo_question and not event_lookup_done:
            tool_choice = {
                "type": "function",
                "function": {"name": "list_events"},
            }
        profile_update_done = any(
            message.get("role") == "tool" and message.get("name") == "update_profile"
            for message in messages
        )

        if (
            "remember" in user_text
            and not profile_update_done
            and "update_profile" in available_tool_names
        ):
            tool_choice = {
            "type": "function",
            "function": {"name": "update_profile"},
            }
        payload = {
            "model": os.getenv("OPENAI_MODEL", "gpt-4.1-mini"),
            "messages": [{"role": "system", "content": SYSTEM_PROMPT}, *messages],
            "tools": tools,
            "tool_choice": tool_choice,
        }
        request=urllib.request.Request(base+"/chat/completions", data=json.dumps(payload).encode(),headers={"Authorization":f"Bearer {key}","Content-Type":"application/json"},method="POST")
        try:
            with urllib.request.urlopen(request, timeout=45) as resp:
                result=json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(
                f"LLM API call failed: HTTP {exc.code}: {body}"
            ) from exc
        except Exception as exc:
            raise RuntimeError(f"LLM API call failed: {exc}") from exc
        return result["choices"][0]["message"]

def get_model():
    return OpenAICompatibleModel() if os.getenv("AGENT_MODE","demo").lower()=="openai" else DemoModel()
