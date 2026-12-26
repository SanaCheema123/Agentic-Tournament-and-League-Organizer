"""Checks a running dashboard from the outside and prints GREEN or RED for each part.

Every proposal it makes is discarded at the end, so the club stays as it was.
"""
import json
import os
import time
import urllib.error
import urllib.request


def check(port, wait=60):
    base = f"http://127.0.0.1:{port}"
    color = "NO_COLOR" not in os.environ
    made = []

    def call(path, data=None):
        request = urllib.request.Request(base + path, data=None if data is None else json.dumps(data).encode(),
                                         headers={"Content-Type": "application/json"}, method="GET" if data is None else "POST")
        try:
            with urllib.request.urlopen(request, timeout=300) as reply:
                return reply.status, json.loads(reply.read() or b"{}")
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read() or b"{}")

    started = time.time()
    while True:
        try:
            call("/api/overview")
            break
        except OSError:
            if time.time() - started > wait:
                print(f"  RED    the dashboard does not answer on port {port}")
                return False
            time.sleep(1)

    info = call("/api/overview")[1]

    def proposal(path, data):
        code, p = call(path, data)
        assert code == 200, p.get("error")
        made.append(p["id"])
        return p

    def rain():
        outdoor = {c["id"] for c in info["courts"] if not c["indoor"]}
        days = sorted(m["start"][:10] for m in info["matches"] if m["court_id"] in outdoor)
        if not days:
            return True                         # nothing outdoors in the next two days to move
        day = days[0]
        p = proposal("/api/disruptions/rain", dict(day=day, start="00:00", end="23:59"))
        moved = [u for u in p["plan"]["updates"] if u.get("start")]
        return all(not (u["court_id"] in outdoor and u["start"].startswith(day)) for u in moved)

    def assistant():
        code, a = call("/api/assistant", dict(history=[{"role": "user", "content": "It will rain tomorrow from 14:00 to 18:00"}],
                                              service="offline"))
        made.extend(p["id"] for p in a.get("proposals", []))
        return code == 200 and a.get("reply")

    def ai():
        service = next(s["id"] for s in info["services"] if s["ready"])
        code, a = call("/api/assistant", dict(history=[{"role": "user", "content": "Which events are running? Answer in one line."}],
                                              service=service))
        assert code == 200, a.get("error")
        return bool(a["reply"])

    tests = {
        "dashboard answers": lambda: "club" in info,
        "page, style and script load": lambda: all(_get(base + f) == 200 for f in ("/", "/web/app.js", "/web/style.css")),
        "players and events are there": lambda: len(call("/api/players")[1]) >= 2 and info["events"],
        f"scheduler works ({info['solver']})": lambda: bool(info["solver"]),
        "rain plan keeps outdoor courts free": rain,
        "assistant works without a key": assistant,
        "wrong input gets a clear message": lambda: call("/api/disruptions/rain", dict(day="not a day"))[0] == 400,
    }
    if any(s["ready"] for s in info["services"]):
        tests["AI assistant answers with your key"] = ai
    passed = 0
    for name, test in tests.items():
        began = time.time()
        try:
            ok, note = bool(test()), ""
        except Exception as error:              # every failure is shown, the rest still runs
            ok, note = False, f"  {type(error).__name__}: {error}"
        passed += ok
        start, end = (("\033[92m" if ok else "\033[91m"), "\033[0m") if color else ("", "")
        print(f"  {start}{'GREEN' if ok else 'RED  '}{end}  {name} ({time.time() - began:.1f} s){note}", flush=True)
    for proposal_id in made:
        call(f"/api/proposals/{proposal_id}/discard", {})
    print(f"\n  {passed} of {len(tests)} checks passed")
    if not any(s["ready"] for s in info["services"]):
        print("  No AI key is saved yet. Add a free Groq or Gemini key under Settings, then run this check again.")
    return passed == len(tests)


def _get(url):
    try:
        with urllib.request.urlopen(url, timeout=30) as reply:
            return reply.status
    except urllib.error.HTTPError as error:
        return error.code
