"""Turns a request into a proposal: the exact changes and the messages, shown before anything is saved.

Staff look at the proposal and apply or discard it. Applying checks that the matches it touches
have not changed in the meantime, then saves everything in one transaction.
"""
import json
from datetime import date, datetime, timedelta

from . import db, formats, messages, schedule
from .schedule import parse, stamp

FORMATS = ("round_robin", "knockout", "ladder")
NOTICE_HOURS = 2                    # a moved match starts at least this long from now


class PlanError(ValueError):
    pass


def _moment(day, clock):
    """A day and a time typed by a person, or a clear message saying what is wrong."""
    try:
        return parse(f"{str(day).strip()}T{str(clock).strip()}")
    except ValueError:
        raise PlanError(f"'{day} {clock}' is not a day and time such as 2026-12-24 14:00.") from None


def _day(text):
    try:
        return date.fromisoformat(str(text).strip())
    except ValueError:
        raise PlanError(f"'{text}' is not a day such as 2026-12-24.") from None


def now():
    return datetime.now().replace(second=0, microsecond=0)


def event_settings(event):
    s = json.loads(event["settings"]) if isinstance(event["settings"], str) else event["settings"]
    return dict(length=int(s.get("match_minutes", 90)), rest=int(s.get("rest_minutes", 60)),
                per_day=int(s.get("per_day", 1)))


def names(c):
    return {p["id"]: p["name"] for p in db.rows(c, "SELECT id, name FROM players")}


def court_names(c):
    return {r["id"]: r["name"] for r in db.rows(c, "SELECT id, name FROM courts")}


def _blocks(c):
    return db.rows(c, "SELECT * FROM blocks")


def _place(c, event, todo, extra_blocks=(), moving=(), at=None, extra_fixed=()):
    """Find court and time for the matches in ``todo``. Other planned matches stay where they are.

    ``moving`` lists match ids that may move even though they already have a time.
    """
    at = at or now()
    club = db.settings(c)
    rules = event_settings(event)
    blocks = _blocks(c) + list(extra_blocks)
    ids = {m["id"] for m in todo} | set(moving)
    fixed = [dict(id=m["id"], a=m["a"], b=m["b"], start=m["start"], court=m["court_id"], feed_a=m["feed_a"], feed_b=m["feed_b"])
             for m in db.rows(c, "SELECT * FROM matches WHERE start IS NOT NULL AND status = 'scheduled'")
             if m["id"] not in ids] + list(extra_fixed)
    first, last = schedule.window(event)
    first = max(first, at.date())
    courts = db.rows(c, "SELECT * FROM courts WHERE active = 1")
    earliest = at + timedelta(hours=NOTICE_HOURS)
    slots = [s for s in schedule.make_slots(courts, first, last, club["open"], club["close"], rules["length"], blocks)
             if s.start >= earliest]
    people = {p["id"]: schedule.availability(p, blocks) for p in db.players(c, active_only=False)}
    people[None] = lambda *_: True
    problem = schedule.Problem(matches=todo, slots=slots, fixed=fixed, available=people, **rules)
    return schedule.solve(problem)


def _event(c, event_id):
    event = db.one(c, "SELECT * FROM events WHERE id = ?", event_id)
    if not event:
        raise PlanError(f"There is no event number {event_id}.")
    return event


def _todo(m):
    return dict(id=m["id"], a=m["a"], b=m["b"], round=m["round"], feed_a=m["feed_a"], feed_b=m["feed_b"],
                old=(m["court_id"], m["start"]) if m["start"] else None)


def _message_pair(c, m, kind, event_name, start=None, court=None, reason="manual"):
    out = []
    for me, them in ((m["a"], m["b"]), (m["b"], m["a"])):
        if me:
            person = db.player(c, me)
            other = db.player(c, them) if them else None
            out.append(dict(messages.write(kind, person, other["name"] if other else None, event_name, start, court, reason),
                            match_id=m["id"]))
    return out


def _moves(c, affected, problem, reason):
    """Updates and messages for matches that were placed again, or could not be."""
    courts, updates, notes, missing = court_names(c), [], [], []
    events = {}
    for m in affected:
        event = events.setdefault(m["event_id"], _event(c, m["event_id"]))
        slot = problem.result.get(m["id"])
        if slot:
            start, court = stamp(slot.start), slot.court
            if (court, start) == (m["court_id"], m["start"]):
                continue
            updates.append(dict(id=m["id"], version=m["version"], court_id=court, start=start))
            notes += _message_pair(c, m, "moved", event["name"], start, courts[court], reason)
        else:
            updates.append(dict(id=m["id"], version=m["version"], court_id=None, start=None))
            missing.append(dict(match_id=m["id"], label=m["label"], reason=problem.reasons.get(m["id"], "")))
            notes += _message_pair(c, m, "pending", event["name"], reason=reason)
    return updates, notes, missing


def _store(c, summary, plan, source):
    plan["solver"] = plan.get("solver", "")
    cursor = c.execute("INSERT INTO proposals (summary, plan, source) VALUES (?, ?, ?)",
                       (summary, json.dumps(plan, ensure_ascii=False), source))
    return proposal(c, cursor.lastrowid)


def proposal(c, proposal_id):
    found = db.one(c, "SELECT * FROM proposals WHERE id = ?", proposal_id)
    if not found:
        raise PlanError(f"There is no proposal number {proposal_id}.")
    found["plan"] = json.loads(found["plan"])
    who, courts = names(c), court_names(c)
    labels = {m["id"]: m for m in db.rows(c, "SELECT id, label, a, b, start, court_id FROM matches")}
    for u in found["plan"].get("updates", []):
        old = labels.get(u["id"], {})
        u["label"] = old.get("label", "")
        u["players"] = " v ".join(who.get(x, "to be decided") for x in (old.get("a"), old.get("b")))
        u["old_start"], u["old_court"] = old.get("start"), courts.get(old.get("court_id"))
        if "court_id" in u:
            u["new_court"] = courts.get(u["court_id"])
    for m in found["plan"].get("messages", []):
        m["player"] = who.get(m["player_id"], "")
    return found


# ------------------------------------------------------------------------------------ proposals

def propose_event(c, name, kind, player_ids, start_date, end_date, groups=1, match_minutes=90, rest_minutes=60,
                  per_day=1, source="staff", at=None):
    if kind not in FORMATS:
        raise PlanError(f"The format must be one of {', '.join(FORMATS)}.")
    first, last = _day(start_date), _day(end_date)
    if last < first:
        raise PlanError("The last day is before the first day.")
    chosen = [p for p in db.players(c) if p["id"] in set(player_ids)]
    if len(chosen) < 2:
        raise PlanError("Choose at least two active players.")
    if kind == "round_robin":
        entries, draft = formats.round_robin(chosen, int(groups))
    elif kind == "knockout":
        entries, draft = formats.knockout(chosen)
    else:
        entries, draft = formats.ladder(chosen)
    settings = dict(match_minutes=int(match_minutes), rest_minutes=int(rest_minutes), per_day=int(per_day), groups=int(groups))
    event = dict(id=0, name=" ".join(name.split())[:80] or "New event", format=kind, start_date=start_date,
                 end_date=end_date, settings=settings)
    for i, m in enumerate(draft):
        m["id"] = -(i + 1)                       # temporary ids until the proposal is applied
    keys = {m["key"]: m["id"] for m in draft if "key" in m}
    todo = [dict(id=m["id"], a=m["a"], b=m["b"], round=m["round"], feed_a=keys.get(m.get("feed_a")),
                 feed_b=keys.get(m.get("feed_b")), old=None) for m in draft if m.get("status") != "bye"]
    problem = _place(c, event, todo, at=at)
    courts, out, notes, missing = court_names(c), [], [], []
    first_match = {}
    for m in draft:
        slot = problem.result.get(m["id"])
        item = dict(temp=m["id"], round=m["round"], label=m["label"], a=m["a"], b=m["b"],
                    feed_a=keys.get(m.get("feed_a")), feed_b=keys.get(m.get("feed_b")),
                    status=m.get("status", "scheduled"), winner=m.get("winner"),
                    court_id=slot.court if slot else None, start=stamp(slot.start) if slot else None)
        out.append(item)
        if m.get("status") != "bye" and not slot:
            missing.append(dict(match_id=m["id"], label=m["label"], reason=problem.reasons.get(m["id"], "")))
        for who in (m["a"], m["b"]):
            if who and slot and (who not in first_match or slot.start < parse(first_match[who]["start"])):
                first_match[who] = item
    for who, item in first_match.items():
        other = item["b"] if item["a"] == who else item["a"]
        notes.append(dict(messages.write("first", db.player(c, who), names(c).get(other), event["name"], item["start"],
                                         courts[item["court_id"]], "new"), match_id=item["temp"]))
    placed = sum(1 for m in out if m["start"])
    real = sum(1 for m in out if m["status"] != "bye")
    summary = (f"Create {event['name']}: {kind.replace('_', ' ')} for {len(chosen)} players, "
               f"{placed} of {real} matches placed")
    plan = dict(kind="new_event", event=event, entries=entries, matches=out, messages=notes, unscheduled=missing,
                solver=problem.solver)
    return _store(c, summary, plan, source)


def _disruption(c, affected, blocks, reason, summary, source, at, extra=None):
    if not affected:
        raise PlanError("No planned match is affected, so nothing needs to change.")
    by_event, updates, notes, missing, solvers = {}, [], [], [], set()
    for m in affected:
        by_event.setdefault(m["event_id"], []).append(m)
    moving, placed = [m["id"] for m in affected], []
    for event_id, group in by_event.items():
        problem = _place(c, _event(c, event_id), [_todo(m) for m in group], blocks, moving, at, placed)
        solvers.add(problem.solver)
        for m in group:                      # later events must not use the same court and time
            slot = problem.result.get(m["id"])
            if slot:
                placed.append(dict(a=m["a"], b=m["b"], start=stamp(slot.start), court=slot.court))
        u, n, miss = _moves(c, group, problem, reason)
        updates, notes, missing = updates + u, notes + n, missing + miss
    plan = dict(kind="change", blocks=list(blocks), updates=updates, messages=notes, unscheduled=missing,
                solver=", ".join(sorted(solvers)), **(extra or {}))
    moved = sum(1 for u in updates if u.get("start"))
    return _store(c, f"{summary}: {moved} moved, {len(missing)} waiting for a new time", plan, source)


def _upcoming(c, at):
    return db.rows(c, "SELECT * FROM matches WHERE status = 'scheduled' AND start IS NOT NULL AND start >= ?",
                   stamp(at))


def propose_rain(c, day, start="00:00", end="23:59", courts=None, source="staff", at=None):
    """Outdoor courts, or the listed ones, cannot be used during the rain. Their matches move."""
    at = at or now()
    outdoor = [r["id"] for r in db.rows(c, "SELECT id FROM courts WHERE indoor = 0 AND active = 1")]
    chosen = [int(x) for x in courts] if courts else outdoor
    if not chosen:
        raise PlanError("There are no outdoor courts, so rain changes nothing.")
    s, e = _moment(day, start), _moment(day, end)
    if e <= s:
        raise PlanError("The rain must end after it starts.")
    blocks = [dict(court_id=ct, player_id=None, start=stamp(s), end=stamp(e), reason="rain") for ct in chosen]
    affected = [m for m in _upcoming(c, at) if m["court_id"] in chosen
                and parse(m["start"]) < e and parse(m["start"]) + timedelta(minutes=_length(c, m)) > s]
    return _disruption(c, affected, blocks, "rain", f"Rain on {day} from {start} to {end}", source, at)


def propose_court_closed(c, court_id, day, start, end, source="staff", at=None):
    at = at or now()
    court = db.one(c, "SELECT * FROM courts WHERE id = ?", court_id)
    if not court:
        raise PlanError(f"There is no court number {court_id}.")
    s, e = _moment(day, start), _moment(day, end)
    if e <= s:
        raise PlanError("The closure must end after it starts.")
    blocks = [dict(court_id=court_id, player_id=None, start=stamp(s), end=stamp(e), reason="court closed")]
    affected = [m for m in _upcoming(c, at) if m["court_id"] == court_id
                and parse(m["start"]) < e and parse(m["start"]) + timedelta(minutes=_length(c, m)) > s]
    return _disruption(c, affected, blocks, "court", f"{court['name']} closed on {day} from {start} to {end}", source, at)


def propose_absence(c, player_id, first_day, last_day, source="staff", at=None):
    at = at or now()
    person = db.player(c, player_id)
    if not person:
        raise PlanError(f"There is no player number {player_id}.")
    s, e = _moment(first_day, "00:00"), _moment(last_day, "23:59")
    if e <= s:
        raise PlanError("The last day is before the first day.")
    blocks = [dict(court_id=None, player_id=player_id, start=stamp(s), end=stamp(e), reason="unavailable")]
    affected = [m for m in _upcoming(c, at) if player_id in (m["a"], m["b"]) and s <= parse(m["start"]) <= e]
    return _disruption(c, affected, blocks, "absence",
                       f"{person['name']} unavailable from {first_day} to {last_day}", source, at)


def propose_no_show(c, match_id, absent_player, policy="walkover", source="staff", at=None):
    at = at or now()
    m = db.one(c, "SELECT * FROM matches WHERE id = ?", match_id)
    if not m or absent_player not in (m["a"], m["b"]):
        raise PlanError("That player is not in that match.")
    if m["status"] != "scheduled":
        raise PlanError("That match is already finished.")
    if not m["a"] or not m["b"]:
        raise PlanError("The opponent of that match is not known yet.")
    event, who = _event(c, m["event_id"]), names(c)
    present = m["b"] if absent_player == m["a"] else m["a"]
    if policy == "reschedule":
        old = []
        if m["start"]:                         # the missed time cannot be offered again
            gone = parse(m["start"])
            old = [dict(court_id=None, player_id=who_, start=stamp(gone), end=stamp(gone + timedelta(minutes=_length(c, m))),
                        reason="missed") for who_ in (m["a"], m["b"])]
        problem = _place(c, event, [dict(_todo(m), old=None)], old, at=at)
        updates, notes, missing = _moves(c, [m], problem, "no_show")
        plan = dict(kind="change", blocks=[], updates=updates, messages=notes, unscheduled=missing, solver=problem.solver)
        return _store(c, f"{who[absent_player]} missed {m['label']}: new time found" if not missing
                      else f"{who[absent_player]} missed {m['label']}: no new time yet", plan, source)
    update = dict(id=m["id"], version=m["version"], status="walkover", score="W/O", winner=present)
    notes = [dict(messages.write("walkover_win", db.player(c, present), who[absent_player], event["name"]), match_id=m["id"]),
             dict(messages.write("walkover_loss", db.player(c, absent_player), who[present], event["name"]), match_id=m["id"])]
    plan = dict(kind="change", blocks=[], updates=[update], messages=notes, unscheduled=[], solver="")
    return _store(c, f"Walkover to {who[present]} in {m['label']}", plan, source)


def propose_place_waiting(c, event_id, source="staff", at=None):
    """Find times for matches of an event that have none yet."""
    at = at or now()
    event = _event(c, event_id)
    waiting = db.rows(c, "SELECT * FROM matches WHERE event_id = ? AND status = 'scheduled' AND start IS NULL", event_id)
    if not waiting:
        raise PlanError("Every match of this event already has a time.")
    problem = _place(c, event, [dict(_todo(m), old=None) for m in waiting], at=at)
    updates, notes, missing = _moves(c, waiting, problem, "manual")
    plan = dict(kind="change", blocks=[], updates=updates, messages=notes, unscheduled=missing, solver=problem.solver)
    return _store(c, f"Place waiting matches of {event['name']}: {len(waiting) - len(missing)} of {len(waiting)} placed",
                  plan, source)


def propose_ladder_round(c, event_id, source="staff", at=None):
    at = at or now()
    event = _event(c, event_id)
    if event["format"] != "ladder":
        raise PlanError("Only a ladder has new rounds.")
    if db.one(c, "SELECT id FROM matches WHERE event_id = ? AND status = 'scheduled'", event_id):
        raise PlanError("Finish or record every match of the current round first.")
    entries = db.rows(c, "SELECT * FROM entries WHERE event_id = ?", event_id)
    last = db.one(c, "SELECT MAX(round) AS r FROM matches WHERE event_id = ?", event_id)["r"] or 0
    draft = formats.ladder_round(entries, last + 1)
    for i, m in enumerate(draft):
        m["id"] = -(i + 1)
    problem = _place(c, event, [dict(id=m["id"], a=m["a"], b=m["b"], round=m["round"], old=None) for m in draft], at=at)
    courts, out, notes = court_names(c), [], []
    for m in draft:
        slot = problem.result.get(m["id"])
        out.append(dict(temp=m["id"], round=m["round"], label=m["label"], a=m["a"], b=m["b"], feed_a=None, feed_b=None,
                        status="scheduled", winner=None, court_id=slot.court if slot else None,
                        start=stamp(slot.start) if slot else None))
        if slot:
            notes += [dict(messages.write("next", db.player(c, me), names(c)[them], event["name"], stamp(slot.start),
                                          courts[slot.court], "new"), match_id=m["id"])
                      for me, them in ((m["a"], m["b"]), (m["b"], m["a"]))]
    plan = dict(kind="ladder_round", event_id=event_id, matches=out, messages=notes, solver=problem.solver,
                unscheduled=[dict(match_id=m["id"], label=m["label"], reason=problem.reasons.get(m["id"], ""))
                             for m in draft if m["id"] not in problem.result])
    return _store(c, f"New ladder round {last + 1} for {event['name']}", plan, source)


def _length(c, m):
    return event_settings(_event(c, m["event_id"]))["length"]


# ------------------------------------------------------------------------------------ results

def record_result(c, match_id, winner, score, actor="staff"):
    """Saved at once, because a result only adds information. Knockout winners move to the next round."""
    m = db.one(c, "SELECT * FROM matches WHERE id = ?", match_id)
    if not m:
        raise PlanError(f"There is no match number {match_id}.")
    if winner not in (m["a"], m["b"]) or not m["a"] or not m["b"]:
        raise PlanError("The winner must be one of the two players of this match.")
    c.execute("UPDATE matches SET status = 'played', score = ?, winner = ?, version = version + 1 WHERE id = ?",
              (" ".join(score.split())[:40], winner, match_id))
    _advance(c, m["event_id"])
    event = _event(c, m["event_id"])
    if event["format"] == "ladder":
        loser = m["b"] if winner == m["a"] else m["a"]
        pos = {e["player_id"]: e["position"] for e in db.rows(c, "SELECT * FROM entries WHERE event_id = ?", m["event_id"])}
        if pos[winner] > pos[loser]:
            c.execute("UPDATE entries SET position = ? WHERE event_id = ? AND player_id = ?", (pos[loser], m["event_id"], winner))
            c.execute("UPDATE entries SET position = ? WHERE event_id = ? AND player_id = ?", (pos[winner], m["event_id"], loser))
    db.log(c, actor, f"Result {m['label']}: {names(c).get(winner)} won {score}")


def _advance(c, event_id):
    """Put winners of finished knockout matches into the matches they feed."""
    finished = {m["id"]: m["winner"] for m in db.rows(c, "SELECT id, winner FROM matches WHERE event_id = ? AND winner IS NOT NULL", event_id)}
    for m in db.rows(c, "SELECT * FROM matches WHERE event_id = ? AND (feed_a IS NOT NULL OR feed_b IS NOT NULL)", event_id):
        a = finished.get(m["feed_a"], m["a"]) if m["feed_a"] else m["a"]
        b = finished.get(m["feed_b"], m["b"]) if m["feed_b"] else m["b"]
        if (a, b) != (m["a"], m["b"]) and m["status"] == "scheduled":
            c.execute("UPDATE matches SET a = ?, b = ?, version = version + 1 WHERE id = ?", (a, b, m["id"]))


# ------------------------------------------------------------------------------------ apply

def apply(c, proposal_id, actor="staff"):
    found = proposal(c, proposal_id)
    if found["status"] != "pending":
        raise PlanError(f"This proposal is already {found['status']}.")
    plan = found["plan"]
    temp = {}
    if plan["kind"] == "new_event":
        e = plan["event"]
        cursor = c.execute("INSERT INTO events (name, format, start_date, end_date, settings) VALUES (?, ?, ?, ?, ?)",
                           (e["name"], e["format"], e["start_date"], e["end_date"], json.dumps(e["settings"])))
        event_id = cursor.lastrowid
        for en in plan["entries"]:
            c.execute("INSERT INTO entries (event_id, player_id, seed, position, grp) VALUES (?, ?, ?, ?, ?)",
                      (event_id, en["player_id"], en.get("seed"), en.get("position"), en.get("grp")))
    elif plan["kind"] == "ladder_round":
        event_id = plan["event_id"]
    if plan["kind"] in ("new_event", "ladder_round"):
        for m in plan["matches"]:
            cursor = c.execute(
                "INSERT INTO matches (event_id, round, label, a, b, court_id, start, status, winner) VALUES (?,?,?,?,?,?,?,?,?)",
                (event_id, m["round"], m["label"], m["a"], m["b"], m["court_id"], m["start"], m["status"], m["winner"]))
            temp[m["temp"]] = cursor.lastrowid
        for m in plan["matches"]:
            if m["feed_a"] or m["feed_b"]:
                c.execute("UPDATE matches SET feed_a = ?, feed_b = ? WHERE id = ?",
                          (temp.get(m["feed_a"]), temp.get(m["feed_b"]), temp[m["temp"]]))
        _advance(c, event_id)
    for b in plan.get("blocks", []):
        c.execute("INSERT INTO blocks (court_id, player_id, start, end, reason) VALUES (?, ?, ?, ?, ?)",
                  (b["court_id"], b["player_id"], b["start"], b["end"], b["reason"]))
    for u in plan.get("updates", []):
        current = db.one(c, "SELECT version FROM matches WHERE id = ?", u["id"])
        if not current or current["version"] != u["version"]:
            raise PlanError("A match in this proposal has changed since it was made. Discard it and ask again.")
        fields = {k: u[k] for k in ("court_id", "start", "status", "score", "winner") if k in u}
        sets = ", ".join(f"{k} = ?" for k in fields)
        c.execute(f"UPDATE matches SET {sets}, version = version + 1 WHERE id = ?", (*fields.values(), u["id"]))
        if u.get("winner"):
            _advance(c, db.one(c, "SELECT event_id FROM matches WHERE id = ?", u["id"])["event_id"])
    for msg in plan.get("messages", []):
        match_id = temp.get(msg.get("match_id"), msg.get("match_id"))
        c.execute("INSERT INTO messages (player_id, match_id, text, language) VALUES (?, ?, ?, ?)",
                  (msg["player_id"], match_id if match_id and match_id > 0 else None, msg["text"], msg["language"]))
    _check_no_double_booking(c)
    c.execute("UPDATE proposals SET status = 'applied' WHERE id = ?", (proposal_id,))
    db.log(c, actor, f"Applied: {found['summary']}")
    return proposal(c, proposal_id)


def _check_no_double_booking(c):
    """Two proposals made at the same time may want the same court. The second one is refused."""
    clash = db.one(c, "SELECT court_id, start FROM matches WHERE status = 'scheduled' AND start IS NOT NULL "
                      "GROUP BY court_id, start HAVING COUNT(*) > 1")
    if clash:
        raise PlanError(f"{court_names(c).get(clash['court_id'])} at {clash['start']} is now taken by another change. "
                        "Discard this proposal and ask again.")
    clash = db.one(c, "SELECT p, start FROM (SELECT a AS p, start FROM matches WHERE status = 'scheduled' AND start IS NOT NULL "
                      "UNION ALL SELECT b, start FROM matches WHERE status = 'scheduled' AND start IS NOT NULL) "
                      "WHERE p IS NOT NULL GROUP BY p, start HAVING COUNT(*) > 1")
    if clash:
        raise PlanError(f"{names(c).get(clash['p'])} would have two matches at {clash['start']}. "
                        "Discard this proposal and ask again.")


def discard(c, proposal_id, actor="staff"):
    found = proposal(c, proposal_id)
    if found["status"] == "pending":
        c.execute("UPDATE proposals SET status = 'discarded' WHERE id = ?", (proposal_id,))
        db.log(c, actor, f"Discarded: {found['summary']}")
    return proposal(c, proposal_id)
