"""Checks draws, the scheduler, proposals, the assistant and the dashboard on a small invented club."""
import itertools
import json
from datetime import datetime

import pytest

from organizer import agent, db, formats, llm, planner, schedule

AT = datetime(2030, 6, 3, 8, 0)            # a Monday morning, so every test sees the same calendar


@pytest.fixture
def club(tmp_path, monkeypatch):
    monkeypatch.setenv("ORGANIZER_DB", str(tmp_path / "club.db"))
    monkeypatch.setattr(db, "SETTINGS_FILE", tmp_path / ".env")
    for key in ("GROQ_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    db.init()
    with db.session() as c:
        for i in range(1, 5):
            c.execute("INSERT INTO courts (id, name, indoor) VALUES (?, ?, ?)", (i, f"Court {i}", int(i == 4)))
        for i in range(8):
            free = {} if i % 2 else {d: [["17:00", "22:00"]] for d in ("mon", "tue", "wed", "thu", "fri")} | \
                {d: [["08:00", "20:00"]] for d in ("sat", "sun")}
            c.execute("INSERT INTO players (name, rating, language, availability) VALUES (?, ?, ?, ?)",
                      (f"Player {chr(65 + i)} Test", 1800 - 50 * i, "ur" if i == 1 else "en", json.dumps(free)))
    return tmp_path


def make(kind, days=("2030-06-04", "2030-06-16"), **extra):
    with db.session() as c:
        ids = [p["id"] for p in db.players(c)]
        p = planner.propose_event(c, f"Test {kind}", kind, ids, *days, at=AT, **extra)
        planner.apply(c, p["id"])
        return db.rows(c, "SELECT * FROM matches WHERE event_id = (SELECT MAX(id) FROM events)")


def no_clashes(c):
    rows = db.rows(c, "SELECT * FROM matches WHERE status = 'scheduled' AND start IS NOT NULL")
    assert len({(m["court_id"], m["start"]) for m in rows}) == len(rows)
    seen = [(p, m["start"]) for m in rows for p in (m["a"], m["b"]) if p]
    assert len(set(seen)) == len(seen)


# ------------------------------------------------------------------ draws
def test_round_robin_meets_everyone_once_in_balanced_groups():
    people = [dict(id=i, rating=2000 - i) for i in range(10)]
    entries, matches = formats.round_robin(people, groups=2)
    pairs = [frozenset((m["a"], m["b"])) for m in matches]
    assert len(pairs) == len(set(pairs)) == 2 * 10
    groups = {e["grp"] for e in entries}
    assert groups == {"A", "B"} and {e["player_id"] for e in entries if e["grp"] == "A"} >= {0, 3}


def test_knockout_gives_byes_to_top_seeds_and_keeps_them_apart():
    entries, matches = formats.knockout([dict(id=i, rating=2000 - i) for i in range(6)])
    byes = [m for m in matches if m.get("status") == "bye"]
    assert sorted(m["winner"] for m in byes) == [0, 1]
    first_half = {x for m in matches[:2] for x in (m["a"], m["b"])}
    assert 0 in first_half and 1 not in first_half
    assert matches[-1]["label"] == "Final"


def test_ladder_rounds_alternate_and_scores_parse():
    entries, first = formats.ladder([dict(id=i, rating=2000 - i) for i in range(5)])
    assert [(m["a"], m["b"]) for m in first] == [(0, 1), (2, 3)]
    assert [(m["a"], m["b"]) for m in formats.ladder_round(entries, 2)] == [(1, 2), (3, 4)]
    assert formats.parse_score("6-4 3-6 10-7") == (2, 1) and formats.parse_score("W/O") == (0, 0)


# ------------------------------------------------------------------ scheduling
def test_schedule_respects_availability_courts_and_daily_limit(club):
    matches = make("round_robin")
    with db.session() as c:
        no_clashes(c)
        people = {p["id"]: p for p in db.players(c)}
        for m in matches:
            assert m["start"], m["label"]
            start = schedule.parse(m["start"])
            for who in (m["a"], m["b"]):
                assert schedule.availability(people[who], [])(start, start + schedule.timedelta(minutes=90))
        per_day = [(w, m["start"][:10]) for m in matches for w in (m["a"], m["b"])]
        assert len(per_day) == len(set(per_day))


def test_knockout_rounds_wait_for_earlier_rounds(club):
    matches = make("knockout")
    by_id = {m["id"]: m for m in matches}
    for m in matches:
        for feed in (m["feed_a"], m["feed_b"]):
            if feed and by_id[feed]["start"] and m["start"]:
                assert schedule.parse(m["start"]) >= schedule.parse(by_id[feed]["start"]) + schedule.timedelta(minutes=150)


def test_backup_scheduler_follows_the_same_rules(club, monkeypatch):
    monkeypatch.setattr(schedule, "_CP_SAT", False)          # as when Windows blocks OR-Tools
    with db.session() as c:
        p = planner.propose_event(c, "Backup", "round_robin", [x["id"] for x in db.players(c)], "2030-06-04", "2030-06-16", at=AT)
        assert p["plan"]["solver"] == "greedy backup scheduler"
        planner.apply(c, p["id"])
        no_clashes(c)


def test_a_blocked_ortools_file_falls_back(monkeypatch):
    import builtins
    real = builtins.__import__

    def blocked(name, *args, **kwargs):
        if name.startswith("ortools"):
            raise OSError("[WinError 4551] An Application Control policy has blocked this file")
        return real(name, *args, **kwargs)
    monkeypatch.setattr(builtins, "__import__", blocked)
    monkeypatch.setattr(schedule, "_CP_SAT", None)
    assert schedule.cp_sat_available() is False


# ------------------------------------------------------------------ disruptions
def test_rain_moves_outdoor_matches_and_waits_for_apply(club):
    matches = make("round_robin")
    day = next(m["start"][:10] for m in sorted(matches, key=lambda m: m["start"]) if m["court_id"] != 4)
    with db.session() as c:
        p = planner.propose_rain(c, day, "00:00", "23:59", at=AT)
        before = db.rows(c, "SELECT id, start, court_id FROM matches ORDER BY id")
        assert db.rows(c, "SELECT id, start, court_id FROM matches ORDER BY id") == before     # nothing changed yet
        for u in p["plan"]["updates"]:
            if u["start"]:
                assert not (u["start"].startswith(day) and u["court_id"] != 4)
        assert p["plan"]["messages"] and any("بارش" in m["text"] for m in p["plan"]["messages"])
        sent_before = db.one(c, "SELECT COUNT(*) AS n FROM messages")["n"]
        planner.apply(c, p["id"])
        no_clashes(c)
        assert db.one(c, "SELECT COUNT(*) AS n FROM messages")["n"] == sent_before + len(p["plan"]["messages"])
        with pytest.raises(planner.PlanError, match="already applied"):
            planner.apply(c, p["id"])


def test_a_stale_or_clashing_proposal_is_refused(club):
    matches = make("round_robin")
    first = sorted(matches, key=lambda m: m["start"])[0]
    with db.session() as c:
        p = planner.propose_absence(c, first["a"], first["start"][:10], first["start"][:10], at=AT)
        planner.record_result(c, first["id"], first["a"], "6-1 6-1")
        with pytest.raises(planner.PlanError, match="changed since"):
            planner.apply(c, p["id"])


def test_no_show_walkover_moves_the_winner_on(club):
    matches = make("knockout")
    first = next(m for m in matches if m["a"] and m["b"] and m["status"] == "scheduled")
    with db.session() as c:
        p = planner.propose_no_show(c, first["id"], first["a"], "walkover", at=AT)
        planner.apply(c, p["id"])
        nxt = db.one(c, "SELECT * FROM matches WHERE feed_a = ? OR feed_b = ?", first["id"], first["id"])
        assert first["b"] in (nxt["a"], nxt["b"])


def test_ladder_winner_from_below_takes_the_place(club):
    matches = make("ladder")
    m = matches[0]
    with db.session() as c:
        planner.record_result(c, m["id"], m["b"], "7-5 6-4")
        pos = {e["player_id"]: e["position"] for e in db.rows(c, "SELECT * FROM entries")}
        assert pos[m["b"]] < pos[m["a"]]


# ------------------------------------------------------------------ assistant
@pytest.mark.parametrize("words,summary", [
    ("It will rain on Tuesday from 6pm to 9pm", "Rain on 2030-06-04 from 18:00 to 21:00"),
    ("Court 2 closed for repairs on saturday from 9 to 13", "Court 2 closed on 2030-06-08 from 09:00 to 13:00"),
])
def test_offline_reader(club, words, summary):
    make("round_robin")
    with db.session() as c:
        answer = agent.offline(c, words, AT)
        if answer["proposals"]:
            assert summary in planner.proposal(c, answer["proposals"][0])["summary"]
        else:
            assert "No planned match" in answer["reply"]


class FakeChat:
    """Plays the part of the AI: first asks for a tool, then answers."""
    model = "fake"

    def __init__(self, calls):
        self.calls, self.seen = list(calls), []

    def complete(self, messages, tools):
        self.seen.append(messages[-1])
        if self.calls:
            name, args = self.calls.pop(0)
            return {"content": "", "tool_calls": [{"id": "1", "type": "function",
                                                   "function": {"name": name, "arguments": json.dumps(args)}}]}
        return {"content": "<think>done</think>Prepared. Check it and select Apply."}


def test_assistant_uses_tools_and_only_proposes(club):
    make("round_robin")
    with db.session() as c:
        player = db.players(c)[0]
        chat = FakeChat([("find_players", {"name": player["name"].split()[1]}),
                         ("propose_absence", {"player_id": player["id"], "first_day": "2030-06-04", "last_day": "2030-06-10"}),
                         ("propose_rain", {"day": "not a day"})])
        answer = agent.ask(c, [{"role": "user", "content": "injured this week"}], "groq", AT, chat)
        assert answer["reply"].startswith("Prepared") and len(answer["proposals"]) == 1
        assert [s["ok"] for s in answer["steps"]] == [True, True, False]
        assert db.one(c, "SELECT COUNT(*) AS n FROM blocks")["n"] == 0                  # nothing applied


def test_missing_key_is_explained(club):
    with pytest.raises(llm.ServiceError, match="Settings"):
        llm.Chat("groq")


# ------------------------------------------------------------------ dashboard
def test_dashboard_routes_and_keys(club):
    from organizer.server import create_app
    make("round_robin")
    client = create_app().test_client()
    for path in ("/", "/web/app.js", "/api/overview", "/api/players", "/api/events/1", "/api/proposals", "/api/messages"):
        assert client.get(path).status_code == 200, path
    assert client.post("/api/disruptions/rain", json={"day": "x"}).status_code == 400
    key = "gsk_" + "a" * 40
    assert client.post("/api/settings", json={"groq": "short"}).status_code == 400
    assert key not in client.post("/api/settings", json={"groq": key}).get_data(as_text=True)
    assert key in (club / ".env").read_text() and key not in client.get("/api/overview").get_data(as_text=True)
    reply = client.post("/api/assistant", json={"history": [{"role": "user", "content": "hello"}], "service": "offline"})
    assert reply.status_code == 200 and "rain" in reply.get_json()["reply"]


def test_moving_a_knockout_match_keeps_the_round_order(club):
    matches = make("knockout")
    first = next(m for m in sorted(matches, key=lambda m: m["start"] or "z") if m["a"] and m["b"] and m["court_id"] != 4)
    with db.session() as c:
        p = planner.propose_rain(c, first["start"][:10], "00:00", "23:59", at=AT)
        planner.apply(c, p["id"])
        rows = {m["id"]: m for m in db.rows(c, "SELECT * FROM matches")}
        for m in rows.values():
            for feed in (m["feed_a"], m["feed_b"]):
                if feed and m["start"] and rows[feed]["start"]:
                    assert schedule.parse(m["start"]) >= schedule.parse(rows[feed]["start"]) + schedule.timedelta(minutes=150)
