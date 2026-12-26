"""Local web server for the organiser dashboard."""
import json
import re
import socket
from datetime import timedelta
from pathlib import Path

from flask import Flask, jsonify, request, send_from_directory

from . import agent, db, formats, llm, messages, planner, weather

WEB = Path(__file__).resolve().parent / "web"
CLUB_FIELDS = ("club_name", "open", "close", "slot_minutes", "latitude", "longitude", "rain_threshold")


def solver_name():
    from .schedule import cp_sat_available
    return "OR-Tools CP-SAT" if cp_sat_available() else "greedy backup scheduler"


def create_app():
    db.load_env()
    db.init()
    app = Flask(__name__, static_folder=None)
    app.json.sort_keys = False

    def problem(text, code=400):
        return jsonify(error=text), code

    def body():
        return request.get_json(silent=True) or {}

    @app.errorhandler(planner.PlanError)
    @app.errorhandler(formats.FormatError)
    def plan_error(error):
        return problem(str(error))

    @app.errorhandler(llm.ServiceError)
    @app.errorhandler(weather.WeatherError)
    def service_error(error):
        return problem(str(error), 502)

    @app.errorhandler(404)
    def missing(_):
        return problem("This address does not exist.", 404)

    @app.errorhandler(405)
    def wrong_method(_):
        return problem("This address does not accept that kind of request.", 405)

    @app.errorhandler(500)
    def broken(_):
        return problem("The server failed on this request. Its window shows the reason.", 500)

    @app.after_request
    def fresh(response):
        response.headers["Cache-Control"] = "no-cache"
        return response

    @app.get("/")
    def page():
        return send_from_directory(WEB, "index.html")

    @app.get("/web/<path:name>")
    def asset(name):
        return send_from_directory(WEB, name)

    def match_view(c, m, who, courts, events):
        return dict(m, a_name=who.get(m["a"]), b_name=who.get(m["b"]), court=courts.get(m["court_id"]),
                    event=events.get(m["event_id"]))

    @app.get("/api/overview")
    def overview():
        with db.session() as c:
            who, courts = planner.names(c), planner.court_names(c)
            events = {e["id"]: e["name"] for e in db.rows(c, "SELECT id, name FROM events")}
            at = planner.now()
            soon = db.rows(c, "SELECT * FROM matches WHERE status = 'scheduled' AND start >= ? AND start < ? ORDER BY start",
                           at.strftime("%Y-%m-%dT00:00"), (at + timedelta(days=2)).strftime("%Y-%m-%dT00:00"))
            return jsonify(
                club=db.settings(c), today=at.strftime("%Y-%m-%d"), now=at.strftime("%Y-%m-%dT%H:%M"),
                courts=db.rows(c, "SELECT * FROM courts WHERE active = 1 ORDER BY id"),
                matches=[match_view(c, m, who, courts, events) for m in soon],
                waiting=db.one(c, "SELECT COUNT(*) AS n FROM matches WHERE status = 'scheduled' AND start IS NULL AND a IS NOT NULL AND b IS NOT NULL")["n"],
                pending=db.one(c, "SELECT COUNT(*) AS n FROM proposals WHERE status = 'pending'")["n"],
                outbox=db.one(c, "SELECT COUNT(*) AS n FROM messages WHERE status = 'ready'")["n"],
                events=db.rows(c, "SELECT id, name, format, start_date, end_date FROM events ORDER BY start_date"),
                services=[dict(id=k, title=v["title"], ready=llm.ready()[k], link=v["link"]) for k, v in llm.SERVICES.items()],
                solver=solver_name(), email=messages.email_ready(),
                log=db.rows(c, "SELECT * FROM log ORDER BY id DESC LIMIT 12"))

    # ------------------------------------------------------------------ players and courts
    @app.get("/api/players")
    def players():
        with db.session() as c:
            return jsonify(db.players(c, active_only=False))

    @app.post("/api/players")
    def save_player():
        data = body()
        name = " ".join(str(data.get("name", "")).split())[:60]
        if not name:
            return problem("Write the player's name.")
        try:
            rating = int(data.get("rating", 1200))
        except ValueError:
            return problem("The rating must be a whole number.")
        days = {}
        for day, spans in (data.get("availability") or {}).items():
            if day in ("mon", "tue", "wed", "thu", "fri", "sat", "sun"):
                good = [[a, b] for a, b in spans if re.fullmatch(r"\d\d:\d\d", a) and re.fullmatch(r"\d\d:\d\d", b) and a < b]
                if good:
                    days[day] = good
        values = (name, rating, str(data.get("phone", ""))[:30], str(data.get("email", ""))[:80],
                  "ur" if data.get("language") == "ur" else "en", json.dumps(days), int(bool(data.get("active", True))))
        with db.session() as c:
            if data.get("id"):
                c.execute("UPDATE players SET name=?, rating=?, phone=?, email=?, language=?, availability=?, active=? WHERE id=?",
                          (*values, int(data["id"])))
                pid = int(data["id"])
            else:
                pid = c.execute("INSERT INTO players (name, rating, phone, email, language, availability, active) "
                                "VALUES (?, ?, ?, ?, ?, ?, ?)", values).lastrowid
            db.log(c, "staff", f"Saved player {name}")
            return jsonify(db.player(c, pid))

    @app.post("/api/courts")
    def save_courts():
        with db.session() as c:
            for court in body().get("courts", []):
                name = " ".join(str(court.get("name", "")).split())[:30] or "Court"
                if court.get("id"):
                    c.execute("UPDATE courts SET name=?, indoor=?, active=? WHERE id=?",
                              (name, int(bool(court.get("indoor"))), int(bool(court.get("active", True))), int(court["id"])))
                else:
                    c.execute("INSERT INTO courts (name, indoor) VALUES (?, ?)", (name, int(bool(court.get("indoor")))))
            return jsonify(db.rows(c, "SELECT * FROM courts ORDER BY id"))

    # ------------------------------------------------------------------ events
    @app.get("/api/events/<int:event_id>")
    def event(event_id):
        with db.session() as c:
            e = planner._event(c, event_id)
            e["settings"] = json.loads(e["settings"])
            who, courts = planner.names(c), planner.court_names(c)
            entries = db.rows(c, "SELECT * FROM entries WHERE event_id = ?", event_id)
            matches = db.rows(c, "SELECT * FROM matches WHERE event_id = ? ORDER BY round, id", event_id)
            out = dict(event=e, matches=[match_view(c, m, who, courts, {event_id: e["name"]}) for m in matches],
                       entries=[dict(x, name=who.get(x["player_id"])) for x in entries])
            if e["format"] == "round_robin":
                out["standings"] = formats.standings(entries, matches, who)
            elif e["format"] == "ladder":
                out["ladder"] = sorted(out["entries"], key=lambda x: x["position"])
            return jsonify(out)

    @app.post("/api/events")
    def new_event():
        d = body()
        with db.session() as c:
            ids = [int(x) for x in d.get("player_ids", [])]
            return jsonify(planner.propose_event(c, str(d.get("name", "")), d.get("format", ""), ids,
                                                 d.get("start_date", ""), d.get("end_date", ""), int(d.get("groups") or 1),
                                                 int(d.get("match_minutes") or 90), int(d.get("rest_minutes") or 60),
                                                 int(d.get("per_day") or 1)))

    @app.post("/api/events/<int:event_id>/<action>")
    def event_action(event_id, action):
        with db.session() as c:
            if action == "place_waiting":
                return jsonify(planner.propose_place_waiting(c, event_id))
            if action == "ladder_round":
                return jsonify(planner.propose_ladder_round(c, event_id))
            if action == "finish":
                c.execute("UPDATE events SET status = 'finished' WHERE id = ?", (event_id,))
                return jsonify(ok=True)
        return problem("Unknown action.", 404)

    @app.post("/api/matches/<int:match_id>/result")
    def result(match_id):
        d = body()
        with db.session() as c:
            planner.record_result(c, match_id, int(d.get("winner") or 0), str(d.get("score", "")))
            return jsonify(db.one(c, "SELECT * FROM matches WHERE id = ?", match_id))

    @app.post("/api/matches/<int:match_id>/no_show")
    def no_show(match_id):
        d = body()
        with db.session() as c:
            return jsonify(planner.propose_no_show(c, match_id, int(d.get("absent") or 0), d.get("policy", "walkover")))

    # ------------------------------------------------------------------ disruptions and weather
    @app.post("/api/disruptions/<kind>")
    def disruption(kind):
        d = body()
        with db.session() as c:
            if kind == "rain":
                return jsonify(planner.propose_rain(c, d.get("day", ""), d.get("start") or "00:00", d.get("end") or "23:59",
                                                    d.get("courts") or None))
            if kind == "court":
                return jsonify(planner.propose_court_closed(c, int(d.get("court_id") or 0), d.get("day", ""),
                                                            d.get("start") or "00:00", d.get("end") or "23:59"))
            if kind == "absence":
                return jsonify(planner.propose_absence(c, int(d.get("player_id") or 0), d.get("first_day", ""),
                                                       d.get("last_day", "")))
        return problem("Unknown kind of change.", 404)

    @app.get("/api/weather")
    def forecast():
        with db.session() as c:
            club = db.settings(c)
            hours = weather.forecast(club["latitude"], club["longitude"])
            return jsonify(windows=weather.at_risk(c, hours), threshold=float(club["rain_threshold"]))

    # ------------------------------------------------------------------ proposals
    @app.get("/api/proposals")
    def proposals():
        status = request.args.get("status", "pending")
        with db.session() as c:
            ids = [r["id"] for r in db.rows(c, "SELECT id FROM proposals WHERE status = ? ORDER BY id DESC LIMIT 30", status)]
            return jsonify([planner.proposal(c, i) for i in ids])

    @app.post("/api/proposals/<int:proposal_id>/<action>")
    def decide(proposal_id, action):
        with db.session() as c:
            if action == "apply":
                return jsonify(planner.apply(c, proposal_id))
            if action == "discard":
                return jsonify(planner.discard(c, proposal_id))
        return problem("Unknown action.", 404)

    # ------------------------------------------------------------------ assistant
    @app.post("/api/assistant")
    def assistant():
        d = body()
        history = [h for h in d.get("history", []) if h.get("role") in ("user", "assistant") and h.get("content")]
        if not history or history[-1]["role"] != "user":
            return problem("Write a message first.")
        service = d.get("service") or None
        c = db.connect()                       # no long transaction while the AI service thinks
        try:
            answer = agent.offline(c, history[-1]["content"]) if service == "offline" else agent.ask(c, history, service)
        finally:
            c.close()
        with db.session() as c:
            answer["proposals"] = [planner.proposal(c, i) for i in answer["proposals"]]
        return jsonify(answer)

    # ------------------------------------------------------------------ messages
    @app.get("/api/messages")
    def outbox():
        status = request.args.get("status", "ready")
        with db.session() as c:
            club = db.settings(c)["club_name"]
            out = []
            for m in db.rows(c, "SELECT * FROM messages WHERE status = ? ORDER BY id DESC LIMIT 200", status):
                p = db.player(c, m["player_id"]) or {}
                out.append(dict(m, player=p.get("name"), phone=p.get("phone"), email=p.get("email"),
                                whatsapp=messages.whatsapp_link(p.get("phone"), m["text"]),
                                mailto=messages.email_link(p.get("email"), f"{club}: your match", m["text"])))
            return jsonify(out)

    @app.post("/api/messages/<int:message_id>/<action>")
    def message_action(message_id, action):
        with db.session() as c:
            m = db.one(c, "SELECT * FROM messages WHERE id = ?", message_id)
            if not m:
                return problem("There is no such message.", 404)
            if action == "email":
                p = db.player(c, m["player_id"])
                if not messages.email_ready():
                    return problem("E-mail sending is not set up. Add the mail account under Settings.")
                if not p.get("email"):
                    return problem(f"{p['name']} has no e-mail address.")
                try:
                    messages.send_email(p["email"], f"{db.settings(c)['club_name']}: your match", m["text"])
                except Exception as error:
                    return problem(f"The e-mail could not be sent: {error}", 502)
                action, channel = "sent", "email"
            else:
                channel = body().get("channel", "")
            if action == "sent":
                c.execute("UPDATE messages SET status = 'sent', channel = ?, sent = CURRENT_TIMESTAMP WHERE id = ?",
                          (channel, message_id))
            elif action == "dismiss":
                c.execute("UPDATE messages SET status = 'dismissed' WHERE id = ?", (message_id,))
            else:
                return problem("Unknown action.", 404)
            return jsonify(ok=True)

    # ------------------------------------------------------------------ settings
    @app.post("/api/settings")
    def save_settings():
        d = body()
        with db.session() as c:
            for key in CLUB_FIELDS:
                if key in d:
                    value = str(d[key]).strip()
                    if key in ("open", "close") and not re.fullmatch(r"\d\d:\d\d", value):
                        return problem("Opening hours look like 07:00.")
                    if key in ("latitude", "longitude", "rain_threshold", "slot_minutes"):
                        try:
                            float(value)
                        except ValueError:
                            return problem(f"{key.replace('_', ' ')} must be a number.")
                    c.execute("INSERT OR REPLACE INTO settings VALUES (?, ?)", (key, value))
        for service, info in llm.SERVICES.items():
            if service in d:
                value = str(d[service]).strip()
                if value and not re.fullmatch(r"[\w\-.]{20,200}", value):
                    return problem(f"That does not look like a {info['title']} key.")
                db.save_env(info["key"], value)
        for key in ("SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD", "SMTP_FROM"):
            if key in d:
                db.save_env(key, str(d[key]).strip())
        return overview()

    @app.post("/api/keys/test")
    def test_key():
        service = body().get("service", "")
        chat = llm.Chat(service)
        reply = chat.complete([{"role": "user", "content": "Reply with the single word ready."}], agent.schemas()[:1])
        return jsonify(ok=True, model=chat.model, reply=(reply.get("content") or "")[:40])

    return app


def serve(port):
    from waitress import serve as run
    with socket.socket() as probe:
        if probe.connect_ex(("127.0.0.1", port)) == 0:
            raise SystemExit(f"  Port {port} is already in use. Close the other window, or add --port {port + 1}.")
    app = create_app()
    print(f"\n  Dashboard ready at http://127.0.0.1:{port}\n  Press Ctrl+C to stop it.", flush=True)
    run(app, host="127.0.0.1", port=port, threads=8)
