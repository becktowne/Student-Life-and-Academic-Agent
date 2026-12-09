import json, os, sys
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from google.auth.transport.requests import Request 
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from mcp.server import MCPServer

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TOKEN_PATH = os.path.join(BASE_DIR, "token.json")
CREDS_PATH = os.path.join(BASE_DIR, "credentials.json")
SNAPSHOT_PATH = os.path.join(BASE_DIR, "../data/snapshots/calendar_snapshot.json")
SCOPES = ["https://www.googleapis.com/auth/calendar.readonly"]
TZ = ZoneInfo("America/New_York")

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
#List calendar events in date range
def list_events(start_date: str, end_date: str) -> dict:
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
            signleEvents=True,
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

#Runs authenticate using python calendar_server.py --auth
#Otherwise redirect to mcp message stream
if __name__ == "__main__":
    if "--auth" in sys.argv:
        authenticate()
    else: mcp.run(transport="stdio")
