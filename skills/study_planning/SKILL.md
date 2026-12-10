# Study Planning Skill

## When to use
The student asks for a daily or weekly study plan, or what to prioritize.

## Steps
1. Get the assignments and calendar events for the date range.
2. Schedule study blocks only in time that is free of classes and events.
3. Finish every block before its assignment's due date.

## Prioritization rules
- Rank by due date, then weight_percent, then estimated_hours.
- Start any assignment estimated over 8 hours at least 3 days before it's due.
- Never schedule more than 6 study hours in one day.

## Scheduling rules
- Leave a 15-minute break between blocks.
- No blocks before 08:00 or after 22:00, unless the student's preferences say otherwise.
- If the work doesn't fit, say so under "warnings". Never invent free time.

## Output format
Reply with ONLY a JSON object:
{"days":[{"date":"YYYY-MM-DD","blocks":[{"start":"HH:MM","end":"HH:MM","assignment_id":"...","task":"..."}]}],
 "priorities":["..."],"warnings":["..."]}