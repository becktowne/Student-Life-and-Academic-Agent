import json, os, sys
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from google.auth.transport.requests import Request 
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from mcp.server import MCPServer
import sys
import faulthandler, traceback, functools

DEBUG_LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "server_debug.log")
_dbg = open(DEBUG_LOG, "a", buffering=1)
faulthandler.enable(file=_dbg)        # records hard crashes that Python can't catch

def logged(fn):
    """Write any exception from a tool to server_debug.log, then re-raise it."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        _dbg.write(f"called {fn.__name__} {args} {kwargs}\n")
        try:
            return fn(*args, **kwargs)
        except BaseException:
            _dbg.write(traceback.format_exc())
            raise
    return wrapper

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TOKEN_PATH = os.path.join(BASE_DIR, "token.json")
CREDS_PATH = os.path.join(BASE_DIR, "credentials.json")
SNAPSHOT_PATH = os.path.join(BASE_DIR, "../data/snapshots/calendar_snapshot.json")
SCOPES = ["https://www.googleapis.com/auth/calendar.events"]
TZ = ZoneInfo("America/New_York")
LOG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mcp_server_stderr.log")

mcp = MCPServer("Calendar", version="0.1.0")

#Run this once
def authenticate():
    flow = InstalledAppFlow.from_client_secrets_file(CREDS_PATH, SCOPES)
    creds = flow.run_local_server(port=0)
    with open(TOKEN_PATH, "w") as f:
        f.write(creds.to_json())

def get_service(): 
    creds = Credentials.from_authorized_user_file(TOKEN_PATH, SCOPES)
    if not creds.valid and creds.refresh_token:
        creds.refresh(Request())
    return build("calendar", "v3", credentials=creds)

@mcp.tool()
@logged
#List calendar events in date range
def list_events(start_date: str, end_date: str) -> dict:
    """List calendar events from start_date to end_date inclusive (YYYY-MM-DD, New York time).
    The range can be at most 14 days. Returns each event's id, title, start and end."""
    #Format start and end dates, make sure timezone is ny time
    try: 
        start= datetime.strptime(start_date, "%Y-%m-%d").replace(tzinfo=TZ)
        end= datetime.strptime(end_date, "%Y-%m-%d").replace(tzinfo=TZ)
    except (ValueError, TypeError):
        return {"ok": False, "error": "Dates must be real dates in YYYY-MM-DD format"}

    if start > end:
        return {"ok": False, "error": "start_date must be on or before end_date"}
    if (end - start).days > 14:
        return {"ok": False, "error": "Date range must be 14 days or less"}

    try: 
        result = get_service().events().list(
            calendarId="primary",
            timeMin=start.isoformat(),
            timeMax=(end + timedelta(days=1)).isoformat(),
            singleEvents=True,
            orderBy="startTime"
        ).execute()
        events = [
            {
                "id": e["id"],
                "summary": e.get("summary", "(no title)"),
                "start": e["start"].get("dateTime", e["start"].get("date")),
                "end": e["end"].get("dateTime", e["end"].get("date")),
            }
            for e in result.get("items", [])
        ]
        return {"ok": True, "source": "live", "count": len(events), "events": events}
    except Exception as e:
        #If failure, use labeled snapshot
        try:
            with open(SNAPSHOT_PATH) as f:
                snap = json.load(f)
            events = [ev for ev in snap
                      if start_date <= ev["start"][:10] <= end_date]
            return {"ok": True, "source": "snapshot",
                    "warning": f"Live claendar unavailable ({type(e).__name__}); using saved snapshot.",
                    "count": len(events), "events": events}
        except Exception:
            return {"ok": False, "error": "Calendar unavailable and no snapshot found."}

@mcp.tool()
@logged
def create_event(
    summary: str,
    start: str,
    end: str,
    location: str = "",
    description: str = "",
) -> dict:
    """Create a calendar event. start and end are America/New_York local times
    in YYYY-MM-DDTHH:MM format (for example 2026-12-14T15:00). The event must
    not overlap existing events. The agent asks the student to confirm first."""
    # Explicit input validation
    if not isinstance(summary, str) or not summary.strip():
        return {"ok": False, "error": "summary is required."}
    summary = summary.strip()
    if len(summary) > 200 or len(location) > 200 or len(description) > 1000:
        return {"ok": False, "error": "summary, location, or description is too long."}

    try:
        s = datetime.strptime(start, "%Y-%m-%dT%H:%M").replace(tzinfo=TZ)
        e = datetime.strptime(end, "%Y-%m-%dT%H:%M").replace(tzinfo=TZ)
    except (ValueError, TypeError):
        return {"ok": False, "error": "start and end must be real times in YYYY-MM-DDTHH:MM format."}
    if e <= s:
        return {"ok": False, "error": "end must be after start."}
    if e - s > timedelta(hours=12):
        return {"ok": False, "error": "Events longer than 12 hours are not allowed."}

    try:
        service = get_service()

        # Conflict check: refuse to double-book
        overlapping = service.events().list(
            calendarId="primary",
            timeMin=s.isoformat(),
            timeMax=e.isoformat(),
            singleEvents=True,
        ).execute().get("items", [])
        if overlapping:
            return {
                "ok": False,
                "error": "This time overlaps existing events.",
                "conflicts": [
                    {"summary": ev.get("summary", "(no title)"),
                     "start": ev["start"].get("dateTime", ev["start"].get("date"))}
                    for ev in overlapping
                ],
            }

        body = {
            "summary": summary,
            "location": location,
            "description": description,
            "start": {"dateTime": s.isoformat(), "timeZone": "America/New_York"},
            "end": {"dateTime": e.isoformat(), "timeZone": "America/New_York"},
        }
        created = service.events().insert(calendarId="primary", body=body).execute()
        return {"ok": True, "id": created["id"], "link": created.get("htmlLink"),
                "summary": summary, "start": start, "end": end}
    except HttpError as err:
        return {"ok": False, "error": f"Google Calendar rejected the request: {err.status_code}"}
    except Exception as err:
        return {"ok": False, "error": f"Could not create event: {type(err).__name__}"}

#Runs authenticate using python calendar_server.py --auth
#Otherwise redirect to mcp message stream
if __name__ == "__main__":
    if "--auth" in sys.argv:
        authenticate()
    else: 
        mcp.run(transport="stdio")
