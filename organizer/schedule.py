"""Places matches on courts and times.

The main solver is OR-Tools CP-SAT. It respects court bookings, player availability, blocks for rain,
closures and absences, one match at a time per player, a daily limit, rest between matches and the
order of knockout rounds. When moving matches after a disruption it prefers times close to the old ones.
If OR-Tools cannot be loaded, a simpler greedy scheduler with the same rules is used instead.
"""
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
FORMAT = "%Y-%m-%dT%H:%M"


def parse(text):
    return datetime.strptime(text[:16], FORMAT)


def stamp(moment):
    return moment.strftime(FORMAT)


def minutes(text):
    hours, _, mins = text.partition(":")
    return int(hours) * 60 + int(mins or 0)


@dataclass(frozen=True)
class Slot:
    court: int
    start: datetime

    @property
    def key(self):
        return (self.court, stamp(self.start))


@dataclass
class Problem:
    matches: list                    # dicts with id, a, b, round, feed_a, feed_b, old (court, start) or None
    slots: list                      # Slot objects that are free of blocks and of fixed matches' courts
    fixed: list                      # matches that stay where they are: dicts with a, b, start, court
    available: dict                  # player id -> function(start, end) -> bool
    length: int = 90                 # minutes of one match
    rest: int = 60                   # minutes a player rests between two matches
    per_day: int = 1                 # matches a player may play on one day
    result: dict = field(default_factory=dict)
    reasons: dict = field(default_factory=dict)
    solver: str = ""


def make_slots(courts, first, last, opening, closing, length, blocks):
    """Every start time on every court between the two dates, minus blocked times."""
    out = []
    day = first
    while day <= last:
        t = minutes(opening)
        while t + length <= minutes(closing):
            start = datetime(day.year, day.month, day.day) + timedelta(minutes=t)
            end = start + timedelta(minutes=length)
            for court in courts:
                if not any(_hits(b, court["id"], start, end) for b in blocks if b.get("player_id") is None):
                    out.append(Slot(court["id"], start))
            t += length
        day += timedelta(days=1)
    return out


def _hits(block, court, start, end):
    covers = block.get("court_id") in (None, court)
    return covers and parse(block["start"]) < end and parse(block["end"]) > start


def availability(player, blocks):
    """A function that says whether the player can play between two moments."""
    windows = player.get("availability") or {}
    own = [b for b in blocks if b.get("player_id") == player["id"]]

    def free(start, end):
        if any(parse(b["start"]) < end and parse(b["end"]) > start for b in own):
            return False
        if not windows:
            return True
        day = windows.get(DAYS[start.weekday()], [])
        s, e = start.hour * 60 + start.minute, end.hour * 60 + end.minute
        return any(minutes(a) <= s and e <= minutes(b) for a, b in day)
    return free


def _options(p):
    """Slots each match can use when it is considered alone."""
    taken = {(f["court"], f["start"]) for f in p.fixed}
    fixed_by_player = defaultdict(list)
    for f in p.fixed:
        for who in (f["a"], f["b"]):
            if who:
                fixed_by_player[who].append(parse(f["start"]))
    options, why = {}, {}
    gap = timedelta(minutes=p.length + p.rest)
    for m in p.matches:
        people = [x for x in (m["a"], m["b"]) if x]
        # A knockout match comes after the matches that feed it and before the one it feeds
        after = [parse(f["start"]) + gap for f in p.fixed if f.get("id") and f["id"] in (m.get("feed_a"), m.get("feed_b"))]
        before = [parse(f["start"]) - gap for f in p.fixed if m["id"] in (f.get("feed_a"), f.get("feed_b"))]
        earliest, latest = max(after, default=None), min(before, default=None)
        good, common = [], 0
        for s in p.slots:
            if s.key in taken or (earliest and s.start < earliest) or (latest and s.start > latest):
                continue
            end = s.start + timedelta(minutes=p.length)
            if not all(p.available[x](s.start, end) for x in people):
                continue
            common += 1
            clash = False
            for x in people:
                times = fixed_by_player[x]
                if any(abs(t - s.start) < gap for t in times):
                    clash = True
                if sum(t.date() == s.start.date() for t in times) >= p.per_day:
                    clash = True
            if not clash:
                good.append(s)
        options[m["id"]] = good
        if not common:
            why[m["id"]] = "the two players have no free time in common inside the event dates"
        elif not good:
            why[m["id"]] = "the players already have other matches at every time they are both free"
    return options, why


def _cost(m, s, origin):
    """Lower is better: early in the event, or close to the old time when a match is moved."""
    if m.get("old"):
        court, start = m["old"]
        hours = abs((s.start - parse(start)).total_seconds()) / 3600
        return int(4 * hours) + (0 if s.court == court else 1)
    return int((s.start - origin).total_seconds() // 3600)


_CP_SAT = None


def cp_sat_available():
    """Whether OR-Tools can be loaded. Windows security rules can block its files, so any failure counts."""
    global _CP_SAT
    if _CP_SAT is None:
        try:
            from ortools.sat.python import cp_model     # noqa: F401
            _CP_SAT = True
        except Exception:
            _CP_SAT = False
    return _CP_SAT


def solve(p, seconds=15):
    options, p.reasons = _options(p)
    origin = min((s.start for s in p.slots), default=datetime.now())
    if cp_sat_available():
        try:
            _cp_sat(p, options, origin, seconds)
            p.solver = "OR-Tools CP-SAT"
        except OSError:                                  # a file blocked while solving
            p.result.clear()
    if not p.solver:
        _greedy(p, options, origin)
        p.solver = "greedy backup scheduler"
    for m in p.matches:
        if m["id"] not in p.result and m["id"] not in p.reasons:
            p.reasons[m["id"]] = "every possible court and time is already taken"
    return p


def _cp_sat(p, options, origin, seconds):
    from ortools.sat.python import cp_model
    model = cp_model.CpModel()
    x, by_slot, by_player_time, by_player_day = {}, defaultdict(list), defaultdict(list), defaultdict(list)
    scheduled, start_of = {}, {}
    for m in p.matches:
        chosen = []
        for s in options[m["id"]]:
            v = model.NewBoolVar(f"m{m['id']}_{s.court}_{s.start:%m%d%H%M}")
            x[m["id"], s] = v
            chosen.append(v)
            by_slot[s.key].append(v)
            for who in (m["a"], m["b"]):
                if who:
                    by_player_time[who].append((s.start, v))
                    by_player_day[who, s.start.date()].append(v)
        scheduled[m["id"]] = model.NewBoolVar(f"placed{m['id']}")
        model.Add(sum(chosen) == scheduled[m["id"]])
        start_of[m["id"]] = sum(int((s.start - origin).total_seconds() // 60) * x[m["id"], s] for s in options[m["id"]])
    for vs in by_slot.values():
        model.Add(sum(vs) <= 1)
    fixed_days = defaultdict(int)
    for f in p.fixed:
        for who in (f["a"], f["b"]):
            if who:
                fixed_days[who, parse(f["start"]).date()] += 1
    for (who, day), vs in by_player_day.items():
        model.Add(sum(vs) <= p.per_day - fixed_days[who, day])
    gap = timedelta(minutes=p.length + p.rest)
    for who, items in by_player_time.items():
        times = sorted({t for t, _ in items})
        for t in times:
            near = [v for u, v in items if t <= u < t + gap]
            if len(near) > 1:
                model.Add(sum(near) <= 1)
    ids = {m["id"] for m in p.matches}
    big = 10 ** 7
    for m in p.matches:
        for feed in (m.get("feed_a"), m.get("feed_b")):
            if feed in ids:
                model.Add(scheduled[m["id"]] <= scheduled[feed])
                model.Add(start_of[m["id"]] >= start_of[feed] + p.length + p.rest - big * (1 - scheduled[m["id"]]))
    model.Maximize(sum(10_000 * v for v in scheduled.values())
                   - sum(_cost(m, s, origin) * x[m["id"], s] for m in p.matches for s in options[m["id"]]))
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = seconds
    solver.parameters.num_workers = 4
    if solver.Solve(model) in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        for (mid, s), v in x.items():
            if solver.Value(v):
                p.result[mid] = s


def _greedy(p, options, origin):
    gap = timedelta(minutes=p.length + p.rest)
    used, busy, days = set(), defaultdict(list), defaultdict(int)
    for f in p.fixed:
        for who in (f["a"], f["b"]):
            if who:
                days[who, parse(f["start"]).date()] += 1
    placed_at = {}
    for m in sorted(p.matches, key=lambda m: (m["round"], len(options[m["id"]]))):
        people = [w for w in (m["a"], m["b"]) if w]
        earliest = max([placed_at[f] + gap for f in (m.get("feed_a"), m.get("feed_b")) if f in placed_at],
                       default=None)
        if any(f in {x["id"] for x in p.matches} and f not in placed_at for f in (m.get("feed_a"), m.get("feed_b")) if f):
            continue
        for s in sorted(options[m["id"]], key=lambda s: _cost(m, s, origin)):
            if s.key in used or (earliest and s.start < earliest):
                continue
            if any(abs(t - s.start) < gap for w in people for t in busy[w]):
                continue
            if any(days[w, s.start.date()] >= p.per_day for w in people):
                continue
            used.add(s.key)
            for w in people:
                busy[w].append(s.start)
                days[w, s.start.date()] += 1
            p.result[m["id"]] = s
            placed_at[m["id"]] = s.start
            break


def window(event):
    return date.fromisoformat(event["start_date"]), date.fromisoformat(event["end_date"])
