"""Rain forecast from Open-Meteo, which is free and needs no key."""
import json
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

from . import db
from .schedule import parse, stamp

URL = "https://api.open-meteo.com/v1/forecast"


class WeatherError(RuntimeError):
    pass


def forecast(latitude, longitude, days=3):
    query = urllib.parse.urlencode(dict(latitude=latitude, longitude=longitude, hourly="precipitation_probability,precipitation",
                                        forecast_days=days, timezone="auto"))
    try:
        with urllib.request.urlopen(f"{URL}?{query}", timeout=30) as reply:
            data = json.load(reply)
    except OSError as error:
        raise WeatherError(f"The forecast could not be fetched ({error}).") from error
    hourly = data.get("hourly", {})
    return [dict(time=t, chance=p or 0, rain=r or 0) for t, p, r in
            zip(hourly.get("time", []), hourly.get("precipitation_probability", []), hourly.get("precipitation", []))]


def rain_windows(hours, threshold):
    """Joined periods where the chance of rain reaches the threshold."""
    out, current = [], None
    for h in hours:
        moment = parse(h["time"])
        if h["chance"] >= threshold:
            if current and moment == current["end"]:
                current["end"] = moment + timedelta(hours=1)
                current["peak"] = max(current["peak"], h["chance"])
            else:
                current = dict(start=moment, end=moment + timedelta(hours=1), peak=h["chance"])
                out.append(current)
    return [dict(day=w["start"].strftime("%Y-%m-%d"), start=w["start"].strftime("%H:%M"),
                 end=min(w["end"], w["start"].replace(hour=23, minute=59)).strftime("%H:%M"), peak=w["peak"]) for w in out]


def at_risk(c, hours, at=None):
    """Planned matches on outdoor courts that fall inside a rainy period."""
    club = db.settings(c)
    windows = rain_windows(hours, float(club["rain_threshold"]))
    at = at or datetime.now()
    out = []
    matches = db.rows(c, "SELECT m.*, c.name AS court FROM matches m JOIN courts c ON c.id = m.court_id "
                         "WHERE m.status = 'scheduled' AND c.indoor = 0 AND m.start >= ?", stamp(at))
    for w in windows:
        s, e = parse(f"{w['day']}T{w['start']}"), parse(f"{w['day']}T{w['end']}")
        hit = [m for m in matches if s <= parse(m["start"]) < e or parse(m["start"]) <= s < parse(m["start"]) + timedelta(minutes=90)]
        out.append(dict(w, matches=len(hit)))
    return out
