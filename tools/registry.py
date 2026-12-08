"""Two safe local demo tools; replace or extend for your project."""
from datetime import datetime
from typing import Any
import pandas as pd
import os
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

def get_assignments(start_date, end_date, path=os.path.join(BASE_DIR, "../data/processed/assignments.csv")):
    # Return assignments due from start_date to end_date
    #TODO: Make this function return only assignments the user is enrolled in
    df = pd.read_csv(path, parse_dates=["due_date"])
    start = pd.to_datetime(start_date)
    end = pd.to_datetime(end_date)
    if start > end:
        raise ValueError("start_date must be on or before end_date")
    mask = df["due_date"].between(start, end)
    return df[mask].sort_values(["due_date", "course_id"])

def get_course(courseid: str, section:str, path=os.path.join(BASE_DIR, "../data/processed/courses.csv")):
    # Return courses that match a course id and section
    #TODO: check if relevant course exists
    df = pd.read_csv(path)
    relevant_course = df.loc[((df['course_id']==courseid) & (df['course_section'] == section))]
    return relevant_course


def execute_tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
    # TODO (students): Replace sample data with a real, authorized source.
    # TODO (students): Add at least one additional meaningful tool and update its schema.
    if name == "get_assignments":
        return {"source":"assignments.csv", "assignments": get_assignments()}
    if name == "get_course":
        return {"source":"courses.csv", "events":get_course}
    raise ValueError(f"Unknown tool: {name}")
