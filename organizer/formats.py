"""Draws for the three formats: round robin groups, knockout brackets and ladders."""
import math


class FormatError(ValueError):
    pass


def snake_groups(players, count):
    """Split players sorted by rating into groups so every group gets a fair mix of strengths."""
    groups = [[] for _ in range(count)]
    for i, p in enumerate(sorted(players, key=lambda p: -p["rating"])):
        row, place = divmod(i, count)
        groups[place if row % 2 == 0 else count - 1 - place].append(p)
    return groups


def round_robin(players, groups=1):
    """Every player meets every other player of the same group once. Circle method for the rounds."""
    if len(players) < 2:
        raise FormatError("A round robin needs at least two players.")
    groups = max(1, min(groups, len(players) // 2))
    entries, matches = [], []
    for g, members in enumerate(snake_groups(players, groups)):
        name = chr(ord("A") + g)
        for seed, p in enumerate(members, 1):
            entries.append(dict(player_id=p["id"], seed=seed, grp=name))
        ring = [p["id"] for p in members] + ([None] if len(members) % 2 else [])
        n = len(ring)
        for r in range(n - 1):
            for i in range(n // 2):
                a, b = ring[i], ring[n - 1 - i]
                if a is not None and b is not None:
                    label = f"Group {name}, round {r + 1}" if groups > 1 else f"Round {r + 1}"
                    matches.append(dict(round=r + 1, label=label, a=a, b=b))
            ring = [ring[0]] + [ring[-1]] + ring[1:-1]
    return entries, matches


def seed_order(size):
    """Bracket positions of seeds 1..size, so the top seeds meet as late as possible."""
    order = [1, 2]
    while len(order) < size:
        total = len(order) * 2 + 1
        order = [x for s in order for x in (s, total - s)]
    return order


ROUND_NAMES = {2: "Final", 4: "Semi final", 8: "Quarter final"}


def knockout(players):
    """Single elimination. Byes go to the top seeds. Later matches wait for the winners of earlier ones."""
    if len(players) < 2:
        raise FormatError("A knockout needs at least two players.")
    seeded = sorted(players, key=lambda p: -p["rating"])
    size = 2 ** math.ceil(math.log2(len(seeded)))
    slots = [seeded[s - 1]["id"] if s <= len(seeded) else None for s in seed_order(size)]
    entries = [dict(player_id=p["id"], seed=i) for i, p in enumerate(seeded, 1)]
    matches, previous, round_no, remaining = [], [], 1, size
    for i in range(0, size, 2):
        a, b = slots[i], slots[i + 1]
        name = ROUND_NAMES.get(remaining, f"Round of {remaining}")
        m = dict(key=f"r1m{i // 2}", round=1, label=f"{name} {i // 2 + 1}" if remaining > 2 else name, a=a, b=b)
        if a is None or b is None:
            m.update(status="bye", winner=a if a is not None else b)
        matches.append(m)
        previous.append(m)
    while len(previous) > 1:
        round_no += 1
        remaining //= 2
        name = ROUND_NAMES.get(remaining, f"Round of {remaining}")
        current = []
        for i in range(0, len(previous), 2):
            fa, fb = previous[i], previous[i + 1]
            m = dict(key=f"r{round_no}m{i // 2}", round=round_no,
                     label=f"{name} {i // 2 + 1}" if remaining > 2 else name,
                     a=fa.get("winner") if fa.get("status") == "bye" else None,
                     b=fb.get("winner") if fb.get("status") == "bye" else None,
                     feed_a=fa["key"], feed_b=fb["key"])
            current.append(m)
        matches += current
        previous = current
    return entries, matches


def ladder(players):
    entries = [dict(player_id=p["id"], position=i) for i, p in enumerate(sorted(players, key=lambda p: -p["rating"]), 1)]
    return entries, ladder_round(entries, 1)


def ladder_round(entries, round_no):
    """Neighbours play. Odd rounds pair 1-2, 3-4, even rounds 2-3, 4-5, so everyone can climb."""
    order = [e["player_id"] for e in sorted(entries, key=lambda e: e["position"])]
    start = 0 if round_no % 2 else 1
    out = []
    for i in range(start, len(order) - 1, 2):
        out.append(dict(round=round_no, label=f"Ladder round {round_no}, places {i + 1} and {i + 2}",
                        a=order[i], b=order[i + 1]))
    return out


def parse_score(score):
    """'6-4 3-6 10-7' gives the sets won by each side. 'W/O' and empty scores give (0, 0)."""
    sets = [0, 0]
    for part in score.replace(",", " ").split():
        if "-" in part:
            left, _, right = part.partition("-")
            left, right = left.split("(")[0], right.split("(")[0]
            if left.isdigit() and right.isdigit() and left != right:
                sets[0 if int(left) > int(right) else 1] += 1
    return tuple(sets)


def standings(entries, matches, names):
    """Round robin table: wins first, then sets difference."""
    table = {e["player_id"]: dict(player_id=e["player_id"], name=names.get(e["player_id"], "?"),
                                  group=e.get("grp") or "", played=0, won=0, lost=0, sets_for=0, sets_against=0)
             for e in entries}
    for m in matches:
        if m["status"] not in ("played", "walkover") or not m["winner"]:
            continue
        a_sets, b_sets = parse_score(m["score"] or "")
        for side, other, won_sets, lost_sets in ((m["a"], m["b"], a_sets, b_sets), (m["b"], m["a"], b_sets, a_sets)):
            if side in table:
                row = table[side]
                row["played"] += 1
                row["won" if m["winner"] == side else "lost"] += 1
                row["sets_for"] += won_sets
                row["sets_against"] += lost_sets
    return sorted(table.values(), key=lambda r: (r["group"], -r["won"], -(r["sets_for"] - r["sets_against"]), r["name"]))
