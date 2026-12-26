"""The club assistant. It understands requests in plain words and prepares proposals through tools.

The assistant never changes the schedule itself: every change becomes a proposal that staff apply.
Without an AI key, a small offline reader understands the most common requests.
"""
import json
import re
from datetime import date, timedelta

from . import db, llm, planner, weather
from .schedule import parse

TOOLS = [
    ("list_events", "Events with their ids, formats, dates and match counts.", {}),
    ("list_courts", "Courts with ids and whether they are indoor.", {}),
    ("find_players", "Players whose name contains the text, with ids and ratings.", {"name": ("string", "part of a name")}),
    ("list_matches", "Planned matches with ids, players, court and start time. All filters are optional.",
     {"event_id": ("integer", "event id"), "day": ("string", "YYYY-MM-DD"), "player_id": ("integer", "player id"),
      "include_finished": ("boolean", "also show finished matches")}),
    ("check_weather", "Rain forecast for the next days and how many outdoor matches fall in rainy hours.", {}),
    ("propose_rain", "Prepare moving matches away from rain. Outdoor courts by default.",
     {"day": ("string", "YYYY-MM-DD"), "start": ("string", "HH:MM, default 00:00"), "end": ("string", "HH:MM, default 23:59"),
      "courts": ("array", "court ids, only when the user names courts")}),
    ("propose_court_closed", "Prepare moving matches away from a closed court.",
     {"court_id": ("integer", "court id"), "day": ("string", "YYYY-MM-DD"), "start": ("string", "HH:MM"), "end": ("string", "HH:MM")}),
    ("propose_absence", "Prepare moving the matches of a player who cannot play between two days.",
     {"player_id": ("integer", "player id"), "first_day": ("string", "YYYY-MM-DD"), "last_day": ("string", "YYYY-MM-DD")}),
    ("propose_no_show", "A player did not come to a match. Policy walkover gives the match to the opponent, "
                        "reschedule looks for a new time.",
     {"match_id": ("integer", "match id"), "absent_player_id": ("integer", "player id"),
      "policy": ("string", "walkover or reschedule")}),
    ("propose_place_waiting", "Find times for matches of an event that have no time yet.", {"event_id": ("integer", "event id")}),
    ("propose_ladder_round", "Prepare the next round of a ladder.", {"event_id": ("integer", "event id")}),
    ("propose_new_event", "Prepare a new event with a draw and a schedule. Give player ids, or a rating range.",
     {"name": ("string", "event name"), "format": ("string", "round_robin, knockout or ladder"),
      "start_date": ("string", "YYYY-MM-DD"), "end_date": ("string", "YYYY-MM-DD"),
      "player_ids": ("array", "player ids"), "min_rating": ("integer", "lowest rating"), "max_rating": ("integer", "highest rating"),
      "groups": ("integer", "round robin groups, default 1")}),
]
REQUIRED = {"find_players": ["name"], "propose_rain": ["day"], "propose_court_closed": ["court_id", "day", "start", "end"],
            "propose_absence": ["player_id", "first_day", "last_day"], "propose_no_show": ["match_id", "absent_player_id"],
            "propose_place_waiting": ["event_id"], "propose_ladder_round": ["event_id"],
            "propose_new_event": ["name", "format", "start_date", "end_date"]}


def schemas():
    out = []
    for name, text, params in TOOLS:
        props = {}
        for key, (kind, note) in params.items():
            props[key] = {"type": kind, "description": note}
            if kind == "array":
                props[key]["items"] = {"type": "integer"}
        out.append({"type": "function", "function": {"name": name, "description": text, "parameters": {
            "type": "object", "properties": props, "required": REQUIRED.get(name, [])}}})
    return out


def run_tool(c, name, args, at=None):
    """Runs one tool and returns plain data for the model. Proposals are stored, never applied."""
    who = planner.names(c)
    if name == "list_events":
        return [dict(e, matches=db.one(c, "SELECT COUNT(*) AS n FROM matches WHERE event_id = ?", e["id"])["n"])
                for e in db.rows(c, "SELECT id, name, format, start_date, end_date, status FROM events")]
    if name == "list_courts":
        return db.rows(c, "SELECT id, name, indoor FROM courts WHERE active = 1")
    if name == "find_players":
        text = f"%{args.get('name', '').strip()}%"
        return db.rows(c, "SELECT id, name, rating FROM players WHERE name LIKE ? AND active = 1", text)[:10]
    if name == "list_matches":
        sql, values = "SELECT m.*, e.name AS event FROM matches m JOIN events e ON e.id = m.event_id WHERE 1 = 1", []
        if not args.get("include_finished"):
            sql += " AND m.status = 'scheduled'"
        for key, column in (("event_id", "m.event_id"), ("player_id", None), ("day", None)):
            if args.get(key) is None:
                continue
            if key == "player_id":
                sql += " AND (m.a = ? OR m.b = ?)"
                values += [args[key], args[key]]
            elif key == "day":
                sql += " AND substr(m.start, 1, 10) = ?"
                values.append(args[key])
            else:
                sql += f" AND {column} = ?"
                values.append(args[key])
        courts = planner.court_names(c)
        return [dict(id=m["id"], event=m["event"], label=m["label"], a=m["a"], a_name=who.get(m["a"], "to be decided"),
                     b=m["b"], b_name=who.get(m["b"], "to be decided"), court=courts.get(m["court_id"]), start=m["start"],
                     status=m["status"], score=m["score"])
                for m in db.rows(c, sql + " ORDER BY m.start LIMIT 40", *values)]
    if name == "check_weather":
        club = db.settings(c)
        return weather.at_risk(c, weather.forecast(club["latitude"], club["longitude"]), at)
    if name == "propose_rain":
        p = planner.propose_rain(c, args["day"], args.get("start") or "00:00", args.get("end") or "23:59",
                                 args.get("courts"), "assistant", at)
    elif name == "propose_court_closed":
        p = planner.propose_court_closed(c, int(args["court_id"]), args["day"], args["start"], args["end"], "assistant", at)
    elif name == "propose_absence":
        p = planner.propose_absence(c, int(args["player_id"]), args["first_day"], args["last_day"], "assistant", at)
    elif name == "propose_no_show":
        p = planner.propose_no_show(c, int(args["match_id"]), int(args["absent_player_id"]),
                                    args.get("policy") or "walkover", "assistant", at)
    elif name == "propose_place_waiting":
        p = planner.propose_place_waiting(c, int(args["event_id"]), "assistant", at)
    elif name == "propose_ladder_round":
        p = planner.propose_ladder_round(c, int(args["event_id"]), "assistant", at)
    elif name == "propose_new_event":
        ids = args.get("player_ids") or [p["id"] for p in db.players(c)
                                         if args.get("min_rating", 0) <= p["rating"] <= args.get("max_rating", 10 ** 6)]
        p = planner.propose_event(c, args["name"], args["format"], ids, args["start_date"], args["end_date"],
                                  args.get("groups") or 1, source="assistant", at=at)
    else:
        raise planner.PlanError(f"There is no tool called {name}.")
    return dict(proposal_id=p["id"], summary=p["summary"], unscheduled=p["plan"].get("unscheduled", []))


def system_prompt(c, today):
    club = db.settings(c)
    courts = ", ".join(f"{r['name']} (id {r['id']}, {'indoor' if r['indoor'] else 'outdoor'})"
                       for r in db.rows(c, "SELECT * FROM courts WHERE active = 1"))
    return (f"You help the staff of {club['club_name']} run tournaments and leagues. Today is "
            f"{today:%A %Y-%m-%d}. Courts: {courts}. Opening hours {club['open']} to {club['close']}.\n"
            "Use the tools to look up ids before you prepare anything. Never invent ids, names or times. "
            "Tools that start with propose_ only prepare a proposal: tell the staff member to check it and select Apply. "
            "When a request is unclear, ask one short question. Reply briefly, in the language and script the staff "
            "member used (English, Urdu or Roman Urdu).")


def ask(c, history, service=None, at=None, chat=None, max_steps=8):
    """Answer the latest message. ``history`` holds earlier user and assistant texts."""
    service = service or llm.default_service()
    if not service:
        return offline(c, history[-1]["content"], at)
    chat = chat or llm.Chat(service)
    today = (at or planner.now()).date()
    messages = [{"role": "system", "content": system_prompt(c, today)}] + [
        {"role": h["role"], "content": h["content"]} for h in history[-12:] if h["role"] in ("user", "assistant")]
    proposals, steps = [], []
    for _ in range(max_steps):
        reply = chat.complete(messages, schemas())
        calls = reply.get("tool_calls") or []
        messages.append({"role": "assistant", "content": reply.get("content") or "", **({"tool_calls": calls} if calls else {})})
        if not calls:
            return dict(reply=_clean(reply.get("content")), proposals=proposals, steps=steps, service=service,
                        model=chat.model)
        for call in calls:
            name, args = call["function"]["name"], {}
            try:
                args = json.loads(call["function"].get("arguments") or "{}")
                result = run_tool(c, name, args, at)
                if isinstance(result, dict) and result.get("proposal_id"):
                    proposals.append(result["proposal_id"])
            except (planner.PlanError, weather.WeatherError, ValueError, KeyError, TypeError) as error:
                result = {"error": str(error)}
            steps.append(dict(tool=name, args=args, ok=not (isinstance(result, dict) and "error" in result)))
            messages.append({"role": "tool", "tool_call_id": call.get("id", name), "name": name,
                             "content": json.dumps(result, ensure_ascii=False, default=str)[:12000]})
    return dict(reply="I needed too many steps for this. Please ask in a simpler way.", proposals=proposals,
                steps=steps, service=service, model=chat.model)


def _clean(text):
    return re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip() or "Done."


# ------------------------------------------------------------------ offline reader

WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def find_day(text, today):
    text = text.lower()
    found = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", text)
    if found:
        return date.fromisoformat(found.group(1))
    if "tomorrow" in text or "kal" in text.split():
        return today + timedelta(days=1)
    if "today" in text or "aaj" in text.split():
        return today
    for i, name in enumerate(WEEKDAYS):
        if name in text or name[:3] in re.findall(r"\b[a-z]{3}\b", text):
            return today + timedelta(days=(i - today.weekday()) % 7)
    return None


def find_hours(text):
    found = re.search(r"(?:from\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\s*(?:to|till|until|-)\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm)?",
                      text.lower())
    if not found:
        return None

    def clock(h, m, half):
        h = int(h) % 12 + (12 if half == "pm" else 0) if half else int(h)
        return f"{h:02d}:{int(m or 0):02d}"
    h1, m1, p1, h2, m2, p2 = found.groups()
    return clock(h1, m1, p1 or p2), clock(h2, m2, p2)


def offline(c, text, at=None):
    """Understands rain, closed courts, absences and no shows, written plainly in English."""
    at = at or planner.now()
    today = at.date()
    lower = text.lower()
    day = find_day(text, today)
    hours = find_hours(text) or ("00:00", "23:59")
    result, note = None, ""
    try:
        if "rain" in lower or "barish" in lower:
            if not day:
                return _say("Which day is the rain? For example: rain tomorrow from 14:00 to 18:00.")
            result = run_tool(c, "propose_rain", dict(day=str(day), start=hours[0], end=hours[1]), at)
        elif re.search(r"court\s*(\d+)", lower) and re.search(r"closed|repair|unavailable|band", lower):
            if not day:
                return _say("Which day is the court closed?")
            court = int(re.search(r"court\s*(\d+)", lower).group(1))
            result = run_tool(c, "propose_court_closed", dict(court_id=court, day=str(day), start=hours[0], end=hours[1]), at)
        elif re.search(r"injur|sick|unavailable|away|cannot play|can't play", lower):
            person = _person(c, text)
            if not person:
                return _say("Which player? Please write the full name.")
            last = find_day(text.lower().split("until")[-1].split("till")[-1], today) or day or today
            result = run_tool(c, "propose_absence", dict(player_id=person["id"], first_day=str(today),
                                                         last_day=str(max(last, today))), at)
        elif re.search(r"no[- ]?show|did not (come|show)|didn't (come|show)|absent", lower):
            person = _person(c, text)
            if not person:
                return _say("Which player did not come? Please write the full name.")
            match = db.one(c, "SELECT * FROM matches WHERE status = 'scheduled' AND (a = ? OR b = ?) AND start IS NOT NULL "
                              "AND a IS NOT NULL AND b IS NOT NULL "
                              "ORDER BY abs(julianday(start) - julianday(?)) LIMIT 1", person["id"], person["id"],
                           at.strftime("%Y-%m-%dT%H:%M"))
            if not match:
                return _say(f"{person['name']} has no planned match.")
            policy = "reschedule" if re.search(r"reschedul|new time|move", lower) else "walkover"
            result = run_tool(c, "propose_no_show", dict(match_id=match["id"], absent_player_id=person["id"], policy=policy), at)
            note = f" I used the match {match['label']}."
        else:
            return _say("Without an AI key I understand rain, closed courts, absent players and no shows. "
                        "For example: rain tomorrow from 14:00 to 18:00. Add a free key under Settings for anything else.")
    except planner.PlanError as error:
        return _say(str(error))
    return dict(reply=f"I prepared a proposal: {result['summary']}.{note} Check it and select Apply.",
                proposals=[result["proposal_id"]], steps=[], service="offline", model="")


def _person(c, text):
    lower = text.lower()
    best = None
    for p in db.players(c):
        parts = p["name"].lower().split()
        if p["name"].lower() in lower:
            return p
        if parts and parts[0] in re.findall(r"[a-z]+", lower):
            best = best or p
    return best


def _say(text):
    return dict(reply=text, proposals=[], steps=[], service="offline", model="")
