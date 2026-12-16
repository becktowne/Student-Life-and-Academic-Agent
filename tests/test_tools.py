"""Basic tests for every tool: one normal case and one bad-input case each.

Run from the project root:  python -m unittest tests.test_tools -v
If a tool's import below fails, its tests are skipped and the reason is printed.
Edit the import lines to match where each function lives in your project.
"""
import unittest

ENROLLED = ["CMSC305", "CMSC340", "CMSC415", "MATH345", "ENG110"]


def _try(import_fn):
    try:
        return import_fn(), None
    except ImportError as e:
        return None, str(e)


# ---- Edit these imports if your modules are named differently ----
get_assignments, why_assignments = _try(lambda: __import__("tools.registry", fromlist=["get_assignments"]).get_assignments)
get_course, why_course = _try(lambda: __import__("tools.registry", fromlist=["get_course"]).get_course)
lookup_academic_calendar, why_calendar = _try(lambda: __import__("tools.registry", fromlist=["lookup_academic_calendar"]).lookup_academic_calendar)
search_syllabi, why_syllabi = _try(lambda: __import__("tools.registry", fromlist=["search_syllabi"]).search_syllabi)
apply_update, why_profile = _try(lambda: __import__("memory.store", fromlist=["apply_update"]).apply_update)
list_events, why_events = _try(lambda: __import__("mcp_integration.calendar_server", fromlist=["list_events"]).list_events)
create_event, why_create = _try(lambda: __import__("mcp_integration.calendar_server", fromlist=["create_event"]).create_event)


@unittest.skipIf(get_assignments is None, f"get_assignments not importable: {why_assignments}")
class TestGetAssignments(unittest.TestCase):
    def test_due_dec_15(self):
        r = get_assignments("2026-12-15", "2026-12-15", enrolled_courses=ENROLLED)
        self.assertTrue(r["ok"], r)
        self.assertEqual(sorted(a["assignment_id"] for a in r["assignments"]), ["A013", "A035"])

    def test_only_enrolled_courses(self):
        r = get_assignments("2026-12-14", "2026-12-18", enrolled_courses=["CMSC340"])
        self.assertEqual({a["course_id"] for a in r["assignments"]}, {"CMSC340"})

    def test_start_after_end(self):
        self.assertFalse(get_assignments("2026-12-18", "2026-12-14")["ok"])


@unittest.skipIf(get_course is None, f"get_course not importable: {why_course}")
class TestGetCourse(unittest.TestCase):
    def test_known_course(self):
        r = get_course("CMSC415", "01")
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["course"]["professor_name"], "Prof. Daniel Okafor")

    def test_unknown_course(self):
        self.assertFalse(get_course("CMSC999", "01")["ok"])

    def test_missing_section(self):
        r = get_course("CMSC340", "01")          # only section 03 exists
        self.assertFalse(r["ok"])
        self.assertIn("03", r["error"])


@unittest.skipIf(lookup_academic_calendar is None, f"calendar tool not importable: {why_calendar}")
class TestAcademicCalendar(unittest.TestCase):
    def test_finals_week(self):
        r = lookup_academic_calendar("2026-12-14", "2026-12-18")
        self.assertTrue(r["ok"], r)
        self.assertIn("exam_period", [e["category"] for e in r["events"]])

    def test_bad_date(self):
        self.assertFalse(lookup_academic_calendar("2026-02-30", "2026-03-01")["ok"])

    def test_bad_category(self):
        self.assertFalse(lookup_academic_calendar("2026-12-14", "2026-12-18", category="parties")["ok"])


@unittest.skipIf(search_syllabi is None, f"search_syllabi not importable: {why_syllabi}")
class TestSearchSyllabi(unittest.TestCase):
    def test_late_policy(self):
        r = search_syllabi("late policy", course_id="CMSC305")
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["results"][0]["citation"]["course_id"], "CMSC305")
        self.assertIn("10% per calendar day", r["results"][0]["text"])

    def test_unknown_course_finds_nothing(self):
        r = search_syllabi("exam policy for CMSC999")
        self.assertEqual(r["count"], 0)

    def test_empty_query(self):
        self.assertFalse(search_syllabi("")["ok"])


@unittest.skipIf(apply_update is None, f"apply_update not importable: {why_profile}")
class TestProfileUpdate(unittest.TestCase):
    def setUp(self):
        self.profile = {"major": "Computer Science", "interests": ["AI"],
                        "preferences": {"max_daily_study_hours": 6}}

    def test_set_preference_without_changing_original(self):
        new = apply_update(self.profile, "preferences.study_hours_start", "set", "08:00")
        self.assertEqual(new["preferences"]["study_hours_start"], "08:00")
        self.assertNotIn("study_hours_start", self.profile["preferences"])

    def test_add_interest(self):
        new = apply_update(self.profile, field="interests", action="add", value="robotics")
        self.assertIn("robotics", new["interests"])

    def test_rejects_bad_value(self):
        with self.assertRaises(ValueError):
            apply_update(self.profile, "preferences.max_daily_study_hours", "set", "25")

    def test_rejects_unknown_field(self):
        with self.assertRaises(ValueError):
            apply_update(self.profile, "password", "set", "hunter2")


@unittest.skipIf(list_events is None, f"calendar server not importable: {why_events}")
class TestCalendarServerValidation(unittest.TestCase):
    """These only test input validation, which happens before any call to Google."""

    def test_list_events_bad_date(self):
        self.assertFalse(list_events("12/14/2026", "2026-12-18")["ok"])

    def test_list_events_reversed_range(self):
        self.assertFalse(list_events("2026-12-18", "2026-12-14")["ok"])

    def test_create_event_needs_title(self):
        self.assertFalse(create_event("", "2026-12-17T15:00", "2026-12-17T17:00")["ok"])

    def test_create_event_end_before_start(self):
        self.assertFalse(create_event("Study", "2026-12-17T17:00", "2026-12-17T15:00")["ok"])


if __name__ == "__main__":
    unittest.main()