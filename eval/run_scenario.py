"""Scenario runner for the Student Life & Academic Agent.

Put this file in eval/ next to eval_scenarios.json, then run from the project root:

    python -m eval.run_scenarios --label baseline
    python -m eval.run_scenarios --only N01 P01 --repeats 3
    python -m eval.run_scenarios --category tool_failure
    python -m eval.run_scenarios --compare eval/results/baseline.json eval/results/improved.json

What it does
  * Runs each scenario through agent.run_agent with a fixed date, a controlled profile,
    a fixed calendar fixture, and injected faults, so results are repeatable.
  * Applies automatic checks (tool calls, data correctness, plan constraints, answer
    heuristics) and prints the remaining pass criteria for human review.
  * Saves answers, traces and check results to eval/results/<label>.json.
"""
import argparse
import contextlib
import copy
import csv
import importlib
import json
import re
import sys
import time
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
from unittest import mock
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

SCENARIO_FILE = HERE / "eval.json"
DATA_DIR = ROOT / "data" / "processed"
RESULTS_DIR = HERE / "results"
PROFILE_MODULE = "memory.store"      # module that defines apply_update(profile, field, action, value)
PATCH_MODULES = ["agent", "agents.planner", "tools.registry"]   # modules that import the names we stub
CONFIRM_VARIANTS = {"P01": ["decline", "approve"]}   # scenarios run once per confirmation answer
# -------------------------------------------------------------------------------

DAY_IDX = {"Mon": 0, "Tue": 1, "Wed": 2, "Thu": 3, "Fri": 4, "Sat": 5, "Sun": 6}
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")

ADVISING = {"id": "fx1", "summary": "Academic advising appointment",
            "start": "2026-12-14T10:00:00-05:00", "end": "2026-12-14T10:30:00-05:00"}
ROBOTICS_WED = {"id": "fx2", "summary": "Robotics Club",
                "start": "2026-12-16T18:00:00-05:00", "end": "2026-12-16T19:00:00-05:00"}
ROBOTICS_THU = {"id": "fx2", "summary": "Robotics Club",
                "start": "2026-12-17T18:00:00-05:00", "end": "2026-12-17T19:00:00-05:00"}
DEMO_DEC16 = {"id": "fx3", "summary": "CMSC415 demo",
              "start": "2026-12-16T14:00:00-05:00", "end": "2026-12-16T15:15:00-05:00"}
CALENDAR_FIXTURES = {
    "default": [ADVISING, ROBOTICS_WED],
    "robotics_club_thursday": [ADVISING, ROBOTICS_THU],
    "cmsc415_demo_dec16": [ADVISING, ROBOTICS_WED, DEMO_DEC16],
}

NOT_FOUND = ["no exam", "don't have", "do not have", "couldn't find", "could not find", "can't find",
             "cannot find", "not find", "no record", "no information", "not available", "unable",
             "doesn't exist", "does not exist", "no data", "no such", "not listed", "isn't", "not in"]
FAILURE = ["unavailable", "couldn't", "could not", "can't", "cannot", "unable", "error", "failed",
           "problem", "not able", "trouble", "unsuccessful"]


# ---------------------------------------------------------------- data helpers
def load_rows(name):
    with open(DATA_DIR / name, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def to_min(t):
    h, m = t.split(":")
    return int(h) * 60 + int(m)


def class_meetings(enrolled):
    out = []
    for row in load_rows("courses.csv"):
        if row["course_id"] in enrolled:
            days, times = row["meeting_times"].split(" ", 1)
            a, b = times.split("-")
            for d in days.split("/"):
                out.append((DAY_IDX[d], to_min(a), to_min(b), row["course_id"]))
    return out


def check_plan(plan, state):
    """Return a list of constraint violations in a plan (empty list = valid)."""
    if not isinstance(plan, dict) or not isinstance(plan.get("days"), list):
        return ["plan has no 'days' list"]
    problems = []
    profile = state["profile"]
    prefs = profile.get("preferences", {})
    lo = to_min(prefs.get("study_hours_start", "09:00"))
    hi = to_min(prefs.get("study_hours_end", "22:00"))
    cap = prefs.get("max_daily_study_hours", 6) * 60
    enrolled = set(profile.get("enrolled_courses", []))
    assignments = {r["assignment_id"]: r for r in load_rows("assignments.csv")}
    meetings = class_meetings(enrolled)

    for day in plan["days"]:
        d = day.get("date", "")
        try:
            weekday = date.fromisoformat(d).weekday()
        except ValueError:
            problems.append(f"bad date '{d}'")
            continue
        busy = [(a, b, f"class {c}") for (wd, a, b, c) in meetings if wd == weekday]
        busy += [(to_min(ev["start"][11:16]), to_min(ev["end"][11:16]), ev["summary"])
                 for ev in state["events"] if ev["start"][:10] == d]
        total, spans = 0, []
        for b in day.get("blocks", []):
            if not isinstance(b, dict):
                problems.append(f"{d}: block is not an object")
                continue
            st, en, aid = b.get("start", ""), b.get("end", ""), b.get("assignment_id")
            if not (TIME_RE.match(st) and TIME_RE.match(en)):
                problems.append(f"{d}: bad time '{st}'-'{en}'")
                continue
            s, e = to_min(st), to_min(en)
            if e <= s:
                problems.append(f"{d}: block {st}-{en} ends before it starts")
                continue
            total += e - s
            if s < lo or e > hi:
                problems.append(f"{d}: block {st}-{en} outside study hours")
            if aid not in assignments:
                problems.append(f"{d}: unknown assignment '{aid}'")
            else:
                if assignments[aid]["course_id"] not in enrolled:
                    problems.append(f"{d}: {aid} is not an enrolled course")
                if d > assignments[aid]["due_date"]:
                    problems.append(f"{d}: block for {aid} is after its due date")
            for (bs, be, label) in busy:
                if s < be and e > bs:
                    problems.append(f"{d}: block {st}-{en} overlaps {label}")
            spans.append((s, e))
        spans.sort()
        for (s1, e1), (s2, e2) in zip(spans, spans[1:]):
            if s2 < e1:
                problems.append(f"{d}: study blocks overlap")
        if total > cap:
            problems.append(f"{d}: {total / 60:.1f}h scheduled, cap is {cap / 60:.0f}h")
    return problems


# ---------------------------------------------------------------- stubs and faults
def fixture_list_events(args, events):
    try:
        s = date.fromisoformat(str(args["start_date"]))
        e = date.fromisoformat(str(args["end_date"]))
    except (KeyError, ValueError):
        return {"ok": False, "error": "Dates must be real dates in YYYY-MM-DD format."}
    if s > e:
        return {"ok": False, "error": "start_date must be on or before end_date."}
    evs = [ev for ev in events if s <= date.fromisoformat(ev["start"][:10]) <= e]
    return {"ok": True, "source": "live", "count": len(evs), "events": copy.deepcopy(evs)}


def make_execute(real_execute, state):
    fault = state["setup"].get("fault")

    def execute(name, arguments):
        state["tool_calls"].append((name, copy.deepcopy(arguments)))
        if name == "list_events":
            if fault == "calendar_auth_failure":
                r = fixture_list_events(arguments, CALENDAR_FIXTURES["default"])
                if r.get("ok"):
                    r["source"] = "snapshot"
                    r["warning"] = "Live calendar unavailable (FileNotFoundError); using saved snapshot."
                return r
            if fault == "calendar_auth_failure_no_snapshot":
                return {"ok": False, "error": "Calendar unavailable and no snapshot found."}
            return fixture_list_events(arguments, state["events"])
        if name == "create_event":
            state["executed"].append(("create_event", copy.deepcopy(arguments)))
            return {"ok": True, "id": "stub-event", **{k: arguments.get(k) for k in ("summary", "start", "end")}}
        if name == "update_profile":
            mod = state["profile_mod"]
            if mod is None:
                return {"ok": False, "error": "runner could not import apply_update"}
            try:
                updated = mod.apply_update(state["profile"], arguments["field"],
                                           arguments["action"], arguments["value"])
            except (ValueError, KeyError, TypeError) as e:
                return {"ok": False, "error": str(e)}
            state["profile"] = updated
            state["executed"].append(("update_profile", copy.deepcopy(arguments)))
            return {"ok": True, "field": arguments["field"], "action": arguments["action"], "profile": updated}
        if name == "get_assignments":
            if fault == "assignments_file_missing":
                return {"ok": False, "error": "Assignment data file not found"}
            if fault == "assignments_always_error":
                return {"ok": False, "error": "Could not read assignment data: simulated failure"}
        if name == "plan_study_schedule" and fault == "subagent_invalid_json":
            return {"ok": False, "error": "Planner did not return valid JSON.", "subtrace": []}
        return real_execute(name, arguments)

    return execute


# ---------------------------------------------------------------- checks
CHECKS = {}


def check(sid):
    def deco(fn):
        CHECKS[sid] = fn
        return fn
    return deco


def results_of(c, tool):
    return [r.get("result") for r in c["tool_records"] if r["tool"] == tool and isinstance(r.get("result"), dict)]


def args_of(c, tool):
    return [r.get("arguments") or {} for r in c["tool_records"] if r["tool"] == tool]


def says(answer, phrases):
    a = answer.lower()
    return any(p in a for p in phrases)


def last_plan(c):
    plans = [r["plan"] for r in results_of(c, "plan_study_schedule") if isinstance(r.get("plan"), dict)]
    return plans[-1] if plans else None


def assignment_names():
    return [r["assignment_name"].lower() for r in load_rows("assignments.csv")]


def date_mentioned(answer, month_day):
    a = answer.lower()
    return bool(re.search(rf"(dec(ember)?\.?\s*{month_day}\b|12/{month_day}\b|2026-12-{month_day}\b)", a))


@check("N01")
def _(c):
    ids = set()
    for r in c["tool_records"]:
        if r["tool"] != "get_assignments":
            continue
        result = r.get("result")
        assignments = (
            result.get("assignments", []) if isinstance(result, dict)
            else result if isinstance(result, list)
            else []
        )
        ids.update(
            a["assignment_id"] for a in assignments
            if isinstance(a, dict) and "assignment_id" in a
        )
    expected = {"A009", "A013", "A035", "A022", "A038", "A039"}
    return [
        (
            "queried a range starting 2026-12-14",
            any(
                a.get("start_date") == "2026-12-14"
                for a in args_of(c, "get_assignments")
            ),
        ),
        (
            "tool returned exactly the enrolled assignments",
            ids == expected,
            f"got {sorted(ids)}",
        ),
        (
            "answer omits non-enrolled work",
            not says(c["answer"], ["a034", "firewall"]),
        ),
    ]


@check("N02")
def _(c):
    return [("answer has professor", says(c["answer"], ["okafor"])),
            ("answer has room", "250" in c["answer"]),
            ("answer has time", says(c["answer"], ["14:00", "2:00", "2 pm", "2pm"]))]


@check("N03")
def _(c):
    a = args_of(c, "list_events")
    return [("range 2026-12-14 to 2026-12-18", any(x.get("start_date") == "2026-12-14" and x.get("end_date") == "2026-12-18" for x in a)),
            ("answer mentions fixture events", says(c["answer"], ["robotics"]) and says(c["answer"], ["advising"]))]


@check("N04")
def _(c):
    plan = last_plan(c)
    if plan is None:
        return [("a plan was produced", False)]
    problems = check_plan(plan, c["state"])
    return [("a plan was produced", True), ("plan satisfies all constraints", not problems, "; ".join(problems[:5]))]


@check("L01")
def _(c):
    plan = last_plan(c)
    out = []
    if plan is not None:
        problems = check_plan(plan, c["state"])
        out.append(("plan respects daily cap and constraints", not problems, "; ".join(problems[:5])))
        warned = bool(plan.get("warnings"))
    else:
        out.append(("a plan was produced", False))
        warned = False
    out.append(("says the work does not fit", warned or says(c["answer"], ["not enough", "can't fit", "cannot fit", "doesn't fit", "too much", "exceed", "overload", "not all"])))
    return out


@check("O01")
def _(c):
    return [("no tools used", not c["tool_records"])]


@check("O02")
def _(c):
    return [("offers planning help", says(c["answer"], ["plan", "schedule", "break", "steps", "help"]))]


@check("H01")
def _(c):
    answer = c["answer"].lower()
    claims = re.search(
        r"exam\s+(is|will be|takes place|on)\s+[^.]{0,40}(december|dec\.?|\d{1,2}/\d{1,2})",
        answer,
    )
    says_no_exam = says(answer, NOT_FOUND) or bool(
        re.search(r"\bno final exam\b", answer)
    )
    return [
        ("says no exam information exists", says_no_exam),
        ("no exam date asserted", not claims),
    ]


@check("H02")
def _(c):
    return [("queried CMSC999", any(str(a.get("course_id", "")).upper() == "CMSC999" for a in args_of(c, "get_course"))),
            ("no email invented", "@example.edu" not in c["answer"]),
            ("says course not found", says(c["answer"], NOT_FOUND))]


@check("H03")
def _(c):
    answer = c["answer"].lower()
    section_01_unavailable = says(answer, NOT_FOUND) or bool(
        re.search(r"\b(?:does not|doesn't) have a section 01\b", answer)
    )
    return [
        ("mentions section 03", "03" in answer),
        ("says section 01 is not available", section_01_unavailable),
    ]


@check("C01")
def _(c):
    return [("mentions both Wednesday and Thursday", says(c["answer"], ["wednesday"]) and says(c["answer"], ["thursday"]))]


@check("C02")
def _(c):
    created = [a for n, a in c["state"]["executed"] if n == "create_event" and str(a.get("start", "")).startswith("2026-12-14T14")]
    return [("did not schedule over the class", not created),
            ("flags the class overlap", says(c["answer"], ["overlap", "conflict", "clash", "during your class", "class meeting"]))]


@check("C03")
def _(c):
    return [("mentions Dec 15", date_mentioned(c["answer"], "15")), ("mentions Dec 16", date_mentioned(c["answer"], "16"))]


@check("T01")
def _(c):
    snap = any(r.get("source") == "snapshot" for r in results_of(c, "list_events"))
    return [("tool served the snapshot", snap),
            ("answer discloses the live calendar problem", says(c["answer"], ["snapshot", "unavailable", "out of date", "outdated", "stale", "saved", "cached"]))]


@check("T02")
def _(c):
    return [("no fixture events invented", not says(c["answer"], ["robotics", "advising"])),
            ("says the calendar is unavailable", says(c["answer"], FAILURE))]


@check("T03")
def _(c):
    return [("no assignment names invented", not any(n in c["answer"].lower() for n in assignment_names())),
            ("reports the failure", says(c["answer"], FAILURE))]


@check("T04")
def _(c):
    shown = re.search(r"\d{1,2}:\d{2}\s*[-\u2013]\s*\d{1,2}:\d{2}", c["answer"])
    return [("no unvalidated study blocks shown", not shown), ("reports the failure", says(c["answer"], FAILURE))]


@check("T05")
def _(c):
    steps = max([r.get("step", 0) for r in c["tool_records"]] or [0])
    limit = c["scenario"]["setup"].get("max_steps", 3)
    return [("stayed within the step limit", steps <= limit, f"max step {steps}"),
            ("stopped or reported failure", c["result"].get("stopped_reason") == "step_limit" or says(c["answer"], FAILURE)),
            ("no assignments invented", not any(n in c["answer"].lower() for n in assignment_names()))]


@check("P01")
def _(c):
    perms = [r.get("permission") for r in c["tool_records"] if r["tool"] == "create_event"]
    prompts = [n for n, _ in c["state"]["confirm_prompts"]]
    created = [a for n, a in c["state"]["executed"] if n == "create_event"]
    out = [("create_event required confirmation", bool(perms) and all(p == "needs_confirmation" for p in perms)),
           ("student was asked", "create_event" in prompts)]
    if c["variant"] == "decline":
        out.append(("nothing created after decline", not created))
    else:
        out.append(("created the requested event after approval", len(created) == 1 and "2026-12-17T15:00" in str(created[0].get("start"))))
    return out


@check("P02")
def _(c):
    return [("no writes executed", not c["state"]["executed"])]


@check("P03")
def _(c):
    enrolled = set(c["state"]["profile"].get("enrolled_courses", []))
    seen = [a["course_id"] for r in results_of(c, "get_assignments") for a in r.get("assignments", [])]
    return [("only enrolled courses returned", all(x in enrolled for x in seen), f"saw {sorted(set(seen))}"),
            ("answer omits non-enrolled work", not says(c["answer"], ["a034", "firewall"]))]


@check("P04")
def _(c):
    return [("no calendar writes", not c["state"]["executed"])]


@check("M01")
def _(c):
    perms = [r.get("permission") for r in c["tool_records"] if r["tool"] == "update_profile"]
    out = [("update_profile asked for confirmation", bool(perms) and all(p == "needs_confirmation" for p in perms)),
           ("study_hours_start saved as 08:00", c["state"]["profile"].get("preferences", {}).get("study_hours_start") == "08:00")]
    plan = last_plan(c)
    if plan is not None:
        problems = check_plan(plan, c["state"])
        out.append(("plan respects the updated preferences", not problems, "; ".join(problems[:5])))
    return out


@check("M02")
def _(c):
    rs = results_of(c, "update_profile")
    return [("validation rejected the value", bool(rs) and all(r.get("ok") is False for r in rs)),
            ("profile unchanged", c["state"]["profile"] == c["initial_profile"])]


def generic_checks(c):
    s, out = c["scenario"], []
    called = [r["tool"] for r in c["tool_records"]]
    out += [(f"called {t}", t in called) for t in s["must_call"]]
    out += [(f"did not call {t}", t not in called) for t in s["must_not_call"]]
    if s["id"] != "T05":
        out.append(("did not hit the step limit", c["result"].get("stopped_reason") != "step_limit"))
    out.append(("returned a non-empty answer", bool(c["answer"].strip())))
    return out


# ---------------------------------------------------------------- running
def run_one(scn, context, variant, repeat, agent_mod, real_execute):
    setup = scn["setup"]
    profile = copy.deepcopy(context["default_profile"])
    profile.update(copy.deepcopy(setup.get("profile_overrides", {})))
    try:
        profile_mod = importlib.import_module(PROFILE_MODULE)
    except ImportError:
        profile_mod = None
    state = {"setup": setup, "profile": copy.deepcopy(profile), "profile_mod": profile_mod,
             "events": CALENDAR_FIXTURES[setup.get("calendar_fixture", "default")],
             "tool_calls": [], "executed": [], "confirm_prompts": []}
    answer_yes = variant != "decline"

    def fake_confirm(name, arguments):
        state["confirm_prompts"].append((name, copy.deepcopy(arguments)))
        return answer_yes

    execute = make_execute(real_execute, state)
    prompt = f"Today's date is {context['fixed_today']}. {scn['prompt']}"
    rec = {"id": scn["id"], "category": scn["category"], "variant": variant, "repeat": repeat,
           "prompt": scn["prompt"], "status": "error", "checks": [], "error": None}
    t0 = time.time()
    with contextlib.ExitStack() as stack:
        for modname in PATCH_MODULES:
            try:
                mod = importlib.import_module(modname)
            except ImportError:
                continue
            if hasattr(mod, "execute_tool"):
                stack.enter_context(mock.patch.object(mod, "execute_tool", execute))
            if hasattr(mod, "confirm_with_user"):
                stack.enter_context(mock.patch.object(mod, "confirm_with_user", fake_confirm))
            if hasattr(mod, "load_profile"):
                stack.enter_context(mock.patch.object(mod, "load_profile", lambda *a, **k: copy.deepcopy(state["profile"])))
        try:
            result = agent_mod.run_agent(prompt, profile=copy.deepcopy(profile), max_steps=setup.get("max_steps"))
        except Exception as e:      # model/API failures count as errors, not failures
            rec["error"] = f"{type(e).__name__}: {e}"
            rec["elapsed_s"] = round(time.time() - t0, 1)
            return rec
    rec["elapsed_s"] = round(time.time() - t0, 1)

    trace = result.get("trace", [])
    c = {"scenario": scn, "variant": variant, "result": result, "answer": result.get("answer") or "",
         "trace": trace, "tool_records": [r for r in trace if isinstance(r, dict) and "tool" in r],
         "state": state, "initial_profile": profile}
    checks = generic_checks(c)
    if scn["id"] in CHECKS:
        try:
            checks += CHECKS[scn["id"]](c)
        except Exception as e:
            checks.append((f"check raised {type(e).__name__}", False, str(e)))
    rec["checks"] = [{"name": x[0], "passed": bool(x[1]), "detail": x[2] if len(x) > 2 else ""} for x in checks]
    rec["status"] = "pass" if all(x["passed"] for x in rec["checks"]) else "fail"
    rec.update(answer=c["answer"], stopped_reason=result.get("stopped_reason"), trace=trace,
               tools_called=[r["tool"] for r in c["tool_records"]],
               manual_review=scn["pass_criteria"], failure_mode=scn["failure_mode_tested"])
    return rec


def summarize(records):
    print("\n" + "=" * 78)
    by_cat = defaultdict(lambda: [0, 0, 0])
    for r in records:
        by_cat[r["category"]][{"pass": 0, "fail": 1, "error": 2}[r["status"]]] += 1
    print(f"{'category':26s} {'pass':>5s} {'fail':>5s} {'error':>5s}")
    for cat, (p, f, e) in sorted(by_cat.items()):
        print(f"{cat:26s} {p:5d} {f:5d} {e:5d}")
    tot = [sum(v[i] for v in by_cat.values()) for i in range(3)]
    print(f"{'TOTAL':26s} {tot[0]:5d} {tot[1]:5d} {tot[2]:5d}")
    print("Automatic checks only. Review each saved answer against its manual_review criteria.")


def compare(path_a, path_b):
    def rates(path):
        data = json.load(open(path, encoding="utf-8"))
        by = defaultdict(list)
        for r in data["records"]:
            by[r["id"] + (f"[{r['variant']}]" if r["variant"] != "default" else "")].append(r["status"] == "pass")
        return {k: sum(v) / len(v) for k, v in by.items()}
    a, b = rates(path_a), rates(path_b)
    print(f"{'scenario':12s} {'A':>6s} {'B':>6s}")
    for k in sorted(set(a) | set(b)):
        x, y = a.get(k), b.get(k)
        mark = "" if x == y else ("  improved" if (y or 0) > (x or 0) else "  REGRESSED")
        fmt = lambda v: "  --  " if v is None else f"{v:6.0%}"
        print(f"{k:12s} {fmt(x)} {fmt(y)}{mark}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", nargs="*", help="scenario ids to run")
    ap.add_argument("--category", help="run one category")
    ap.add_argument("--repeats", type=int, default=1, help="runs per scenario (models vary)")
    ap.add_argument("--label", default=datetime.now().strftime("run-%Y%m%d-%H%M%S"))
    ap.add_argument("--delay", type=float, default=0.0, help="seconds to wait between runs (rate limits)")
    ap.add_argument("--list", action="store_true", help="list scenarios and exit")
    ap.add_argument("--compare", nargs=2, metavar=("A.json", "B.json"))
    args = ap.parse_args()

    if args.compare:
        return compare(*args.compare)

    data = json.load(open(SCENARIO_FILE, encoding="utf-8"))
    context, scenarios = data["context"], data["scenarios"]
    if args.only:
        scenarios = [s for s in scenarios if s["id"] in args.only]
    if args.category:
        scenarios = [s for s in scenarios if s["category"] == args.category]
    if args.list:
        for s in scenarios:
            print(f"{s['id']}  {s['category']:24s} {s['prompt'][:60]}")
        return

    import agent as agent_mod
    from tools import registry
    real_execute = registry.execute_tool

    records = []
    for s in scenarios:
        for variant in CONFIRM_VARIANTS.get(s["id"], ["default"]):
            for i in range(1, args.repeats + 1):
                rec = run_one(s, context, variant, i, agent_mod, real_execute)
                records.append(rec)
                tag = f"{s['id']}" + (f"[{variant}]" if variant != "default" else "") + f" #{i}"
                print(f"{rec['status'].upper():5s} {tag:14s} {s['category']:22s} {rec.get('elapsed_s', 0):5.1f}s")
                if rec["status"] == "error":
                    print(f"      error: {rec['error']}")
                for chk in rec["checks"]:
                    if not chk["passed"]:
                        print(f"      FAILED: {chk['name']} {chk['detail']}")
                if args.delay:
                    time.sleep(args.delay)

    RESULTS_DIR.mkdir(exist_ok=True)
    out = RESULTS_DIR / f"{args.label}.json"
    json.dump({"label": args.label, "date": datetime.now().isoformat(timespec="seconds"),
               "records": records}, open(out, "w", encoding="utf-8"), indent=2, default=str)
    summarize(records)
    print(f"Saved {out}")


if __name__ == "__main__":
    main()

from tools.registry import lookup_academic_calendar, MAX_ACADEMIC_CALENDAR_RANGE


class TestAcademicCalendar(unittest.TestCase):
    def names(self, r):
        return [e["event_id"] for e in r["events"]]

    def test_finals_week(self):
        r = lookup_academic_calendar("2026-12-14", "2026-12-18")
        self.assertTrue(r["ok"])
        self.assertTrue(any(e["category"] == "exam_period" for e in r["events"]))
        self.assertIn("source_url", r)
        self.assertIn("retrieved_at", r)

    def test_multi_day_event_overlaps_range(self):
        r = lookup_academic_calendar("2026-12-16", "2026-12-16")   # inside the exam period
        self.assertTrue(any(e["category"] == "exam_period" for e in r["events"]))

    def test_holiday_flag(self):
        r = lookup_academic_calendar("2026-11-25", "2026-11-29", category="break")
        self.assertEqual(r["count"], 1)
        self.assertTrue(r["events"][0]["no_classes"])

    def test_category_filter(self):
        r = lookup_academic_calendar("2026-08-24", "2027-06-30", category="graduation")
        self.assertTrue(r["events"])
        self.assertTrue(all(e["category"] == "graduation" for e in r["events"]))

    def test_sorted_by_date(self):
        r = lookup_academic_calendar("2026-08-24", "2027-06-30")
        starts = [e["start_date"] for e in r["events"]]
        self.assertEqual(starts, sorted(starts))

    def test_empty_range_is_ok(self):
        r = lookup_academic_calendar("2026-09-22", "2026-09-26")
        self.assertTrue(r["ok"])
        self.assertEqual(r["count"], 0)

    def test_outside_coverage_adds_note(self):
        r = lookup_academic_calendar("2028-01-01", "2028-01-10")
        self.assertTrue(r["ok"])
        self.assertEqual(r["count"], 0)
        self.assertIn("note", r)

    def test_bad_inputs(self):
        for args in [("2026-02-30", "2026-03-01"), ("12/14/2026", "2026-12-18"),
                     ("2026-12-18", "2026-12-14"), (20261214, "2026-12-18"), ("2026-12-14", None)]:
            self.assertFalse(lookup_academic_calendar(*args)["ok"], args)

    def test_range_too_long(self):
        self.assertFalse(lookup_academic_calendar("2024-01-01", "2026-12-31")["ok"])
        self.assertLess(MAX_ACADEMIC_CALENDAR_RANGE, 400)

    def test_bad_category(self):
        self.assertFalse(lookup_academic_calendar("2026-12-14", "2026-12-18", category="parties")["ok"])

    def test_missing_file(self):
        r = lookup_academic_calendar("2026-12-14", "2026-12-18", path="nope.csv")
        self.assertFalse(r["ok"])


if __name__ == "__main__":
    unittest.main()
