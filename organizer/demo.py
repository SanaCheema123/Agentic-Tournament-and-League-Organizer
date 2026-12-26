"""An invented club to try everything with: members, courts and two running events."""
import json
from datetime import date, timedelta

from . import db, planner

NAMES = ["Ayesha Khan", "Hina Malik", "Sara Ahmed", "Zainab Raza", "Fatima Qureshi", "Maryam Siddiqui",
         "Amna Butt", "Iqra Javed", "Mahnoor Iqbal", "Noor Fatima", "Hira Aslam", "Laiba Hussain",
         "Ali Hassan", "Usman Tariq", "Bilal Ahmed", "Hamza Sheikh", "Fahad Mirza", "Saad Anwar",
         "Omer Farooq", "Danish Ali", "Zeeshan Haider", "Kashif Nadeem", "Talha Rehman", "Shoaib Akhtar"]
EVENINGS = {d: [["17:00", "22:00"]] for d in ("mon", "tue", "wed", "thu", "fri")}
WEEKENDS = {d: [["07:00", "20:00"]] for d in ("sat", "sun")}
MORNINGS = {d: [["07:00", "12:00"]] for d in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")}
PATTERNS = [EVENINGS | WEEKENDS, WEEKENDS, EVENINGS | WEEKENDS, MORNINGS | WEEKENDS, {}]


def create(force=False):
    """Fill an empty club. Players get example.com e-mail addresses and no phone numbers."""
    db.init()
    with db.session() as c:
        if db.one(c, "SELECT id FROM players LIMIT 1") and not force:
            return False
        for table in ("messages", "proposals", "blocks", "matches", "entries", "events", "players", "courts", "log"):
            c.execute(f"DELETE FROM {table}")
        for i in range(1, 7):
            c.execute("INSERT INTO courts (id, name, indoor) VALUES (?, ?, ?)", (i, f"Court {i}", int(i > 4)))
        for i, name in enumerate(NAMES):
            rating = 1900 - (i % 12) * 70 - (i // 12) * 25
            first = name.split()[0].lower()
            c.execute("INSERT INTO players (name, rating, email, language, availability) VALUES (?, ?, ?, ?, ?)",
                      (name, rating, f"{first}@example.com", "ur" if i % 3 == 1 else "en",
                       json.dumps(PATTERNS[i % len(PATTERNS)])))
    today = date.today()
    with db.session() as c:
        women = [p["id"] for p in db.players(c) if p["name"].split()[0] in [n.split()[0] for n in NAMES[:12]]]
        men = [p["id"] for p in db.players(c) if p["id"] not in women]
        league = planner.propose_event(c, "Winter League", "round_robin", women, str(today + timedelta(days=1)),
                                       str(today + timedelta(days=21)), groups=2)
        planner.apply(c, league["id"], "demo")
        cup = planner.propose_event(c, "Club Cup", "knockout", men, str(today + timedelta(days=1)),
                                    str(today + timedelta(days=14)))
        planner.apply(c, cup["id"], "demo")
        c.execute("DELETE FROM messages")          # the demo starts with an empty outbox
    return True
