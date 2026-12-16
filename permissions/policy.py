"""Central authorization gate. Never rely on prompt instructions alone."""
from dataclasses import dataclass

ALLOWED_READ_TOOLS = {"get_assignments", "list_events", "get_enrolled_courses", "search_syllabi", "lookup_academic_calendar", "get_course", "plan_study_schedule"}
APPROVAL_REQUIRED = {"create_event", "update_profile"}
DENIED = {"execute_shell", "place_trade"}

@dataclass(frozen=True)
class Decision:
    status: str   # allowed / nneds_confirmation / denied
    reason: str

def check_tool(name: str) -> Decision:
    if name in ALLOWED_READ_TOOLS:
        return Decision("allowed", "Read-only approved demo tool")
    if name in APPROVAL_REQUIRED:
        return Decision("needs_confirmation", "Explicit human approval required")
    return Decision("denied", "Unrecognized or prohibited operation")

def confirm_with_user(name: str, arguments: dict) -> bool:
    if name == "create_event":
        print("\nThe agent wants to add this to your calendar:")
        print(f"  Title:    {arguments.get('summary')}")
        print(f"  Start:    {arguments.get('start')}")
        print(f"  End:      {arguments.get('end')}")
        if arguments.get("location"):
            print(f"  Location: {arguments.get('location')}")
    if name == "update_profile":
        print(f"\nRemember this? {arguments.get('action')} {arguments.get('field')}: {arguments.get('value')}")
    else:
        print(f"\nThe agent wants to run {name} with {arguments}")
    return input("Add it? [y/N] ").strip().lower() == "y"
