#!/usr/bin/env python3
"""Gigaset Info Services: Dutch weather + Home Assistant status lines on the screensaver.

Based on git-moiseev/gigaset-info. The base station fetches /info/request.do about
once a minute per handset (follows <meta name="expires">). Tested layout on a
Comfort 550HX: one title line plus about 7 lines of about 20 characters.
"""

import logging
import os
import time
from datetime import datetime
from html import escape
from threading import Lock
from zoneinfo import ZoneInfo

import requests
from flask import Flask, Response, request

app = Flask(__name__)
logging.basicConfig(level=logging.INFO)

LAT = float(os.environ["LAT"])
LON = float(os.environ["LON"])
TZ = ZoneInfo(os.getenv("TZ_NAME", "Europe/Amsterdam"))  # the base sends tz=0, so ignore it
WEATHER_TTL = int(os.getenv("WEATHER_TTL", 1800))
EXPIRES = int(os.getenv("EXPIRES", 60))
DEG = os.getenv("DEGREE_SIGN", "°")

HA_URL = os.getenv("HA_URL", "").rstrip("/")
HA_TOKEN = os.getenv("HA_TOKEN", "")
HA_ENTITY = os.getenv("HA_ENTITY", "sensor.gigaset_ticker")
HA_TTL = int(os.getenv("HA_TTL", 20))
HA_SEPARATOR = os.getenv("HA_SEPARATOR", "|")
# Comma-separated handset ids that show HA lines; empty = every handset.
HA_HANDSETS = {h.strip().upper() for h in os.getenv("HA_HANDSETS", "").split(",") if h.strip()}
# For testing the layout without HA: e.g. "Wasmachine klaar 14:32|Vaatwas klaar"
DEMO_LINES = os.getenv("DEMO_LINES", "")
MAX_STATUS_LINES = int(os.getenv("MAX_STATUS_LINES", 3))

DAYS = ["ma", "di", "wo", "do", "vr", "za", "zo"]
MONTHS = ["jan", "feb", "mrt", "apr", "mei", "jun", "jul", "aug", "sep", "okt", "nov", "dec"]

WEATHER_CODES = {
    0: "Onbewolkt", 1: "Vrijwel helder", 2: "Half bewolkt", 3: "Bewolkt",
    45: "Mist", 48: "Rijpmist",
    51: "Lichte motregen", 53: "Motregen", 55: "Zware motregen",
    56: "IJzel", 57: "IJzel",
    61: "Lichte regen", 63: "Regen", 65: "Zware regen",
    66: "IJzel", 67: "IJzel",
    71: "Lichte sneeuw", 73: "Sneeuw", 75: "Zware sneeuw", 77: "Sneeuwkorrels",
    80: "Buien", 81: "Buien", 82: "Zware buien",
    85: "Sneeuwbuien", 86: "Sneeuwbuien",
    95: "Onweer", 96: "Onweer, hagel", 99: "Onweer, hagel",
}

WEATHER_PARAMS = {
    "latitude": LAT,
    "longitude": LON,
    "current": "temperature_2m,weather_code",
    "hourly": "precipitation,precipitation_probability",
    "daily": "temperature_2m_max,temperature_2m_min",
    "forecast_hours": 12,
    "forecast_days": 1,
    "timezone": str(TZ),
}

_weather = {"data": None, "at": 0.0}
_weather_lock = Lock()
_ha = {"lines": [], "at": 0.0}
_ha_lock = Lock()


def get_weather():
    """Return (data, stale). Cached; on errors the last good data is returned."""
    with _weather_lock:
        if _weather["data"] is not None and time.monotonic() - _weather["at"] < WEATHER_TTL:
            return _weather["data"], False
        try:
            r = requests.get("https://api.open-meteo.com/v1/forecast", params=WEATHER_PARAMS, timeout=8)
            r.raise_for_status()
            _weather["data"] = r.json()
            _weather["at"] = time.monotonic()
            return _weather["data"], False
        except (requests.RequestException, ValueError):
            app.logger.exception("Weather API error")
            return _weather["data"], True


def get_status_lines():
    """Status lines from the HA sensor (or DEMO_LINES). Never raises; empty on errors."""
    if DEMO_LINES:
        raw = DEMO_LINES
    elif HA_URL and HA_TOKEN:
        with _ha_lock:
            if time.monotonic() - _ha["at"] < HA_TTL:
                return _ha["lines"]
            try:
                r = requests.get(
                    f"{HA_URL}/api/states/{HA_ENTITY}",
                    headers={"Authorization": f"Bearer {HA_TOKEN}"},
                    timeout=3,
                )
                r.raise_for_status()
                state = r.json().get("state", "")
                raw = "" if state in ("unknown", "unavailable") else state
            except (requests.RequestException, ValueError):
                app.logger.warning("HA unreachable or %s missing", HA_ENTITY)
                raw = ""
            _ha["lines"] = [p.strip() for p in raw.split(HA_SEPARATOR) if p.strip()]
            _ha["at"] = time.monotonic()
            return _ha["lines"]
    else:
        return []
    return [p.strip() for p in raw.split(HA_SEPARATOR) if p.strip()]


def p(text, center=False):
    # Comfort 550HX: bold is never rendered (font-weight is ignored; a <p> with <b> was
    # not shown at all), so there is no bold. Centering works. Lines longer than about
    # 16-18 characters are cut off with "..." and do not wrap.
    style = ' style="text-align:center"' if center else ""
    return f"<p{style}>{escape(text)}</p>"


def rain_line(data, now):
    """One line about rain in the next hours: 'Droog tot 21:00' or 'Regen vanaf 15:00'."""
    hourly = data.get("hourly") or {}
    times = hourly.get("time") or []
    precip = hourly.get("precipitation") or []
    prob = hourly.get("precipitation_probability") or []
    upcoming = []
    for i, t in enumerate(times):
        moment = datetime.fromisoformat(t).replace(tzinfo=TZ)
        if moment.hour < now.hour and moment.date() == now.date():
            continue
        mm = precip[i] if i < len(precip) and precip[i] is not None else 0
        pr = prob[i] if i < len(prob) and prob[i] is not None else 0
        upcoming.append((moment, mm >= 0.2 or pr >= 60))
    if not upcoming:
        return None
    if upcoming[0][1]:
        return "Nu kans op regen"
    for moment, wet in upcoming:
        if wet:
            return f"Regen vanaf {moment:%H}:00"
    return f"Droog tot {upcoming[-1][0]:%H}:00"


def weather_lines(data, stale):
    if data is None:
        return [p("Geen weerbericht", center=True)]
    cur = data.get("current") or {}
    daily = data.get("daily") or {}
    now = datetime.now(TZ)
    lines = []
    temp = cur.get("temperature_2m")
    if temp is not None:
        lines.append(p(f"{temp:+.1f}".replace(".", ",") + f" {DEG}C", center=True))
    lines.append(p(WEATHER_CODES.get(cur.get("weather_code"), "Onbekend"), center=True))
    tmax = (daily.get("temperature_2m_max") or [None])[0]
    tmin = (daily.get("temperature_2m_min") or [None])[0]
    if tmax is not None and tmin is not None:
        lines.append(p(f"Max {tmax:.0f}{DEG}  min {tmin:.0f}{DEG}", center=True))
    rain = rain_line(data, now)
    if rain:
        lines.append(p(rain, center=True))
    if stale:
        lines.append(p("(oude gegevens)", center=True))
    return lines


def render(handset_id):
    now = datetime.now(TZ)
    title = f"{DAYS[now.weekday()]} {now.day} {MONTHS[now.month - 1]}  {now:%H:%M}"

    data, stale = get_weather()
    body = weather_lines(data, stale)

    if not HA_HANDSETS or handset_id.upper() in HA_HANDSETS:
        status = get_status_lines()[:MAX_STATUS_LINES]
        if status:
            # Make room: drop the min/max line when status lines are shown.
            body = [b for b in body if "Max " not in b]
            body += [p(s, center=True) for s in status]

    return f"""<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html PUBLIC "-//OMA//DTD XHTML Mobile 1.2//EN"
"http://www.openmobilealliance.org/tech/DTD/xhtml-mobile12.dtd">
<html xmlns="http://www.w3.org/1999/xhtml">
<head>
<title>{escape(title)}</title>
<meta name="expires" content="{EXPIRES}" />
</head>
<body>
{chr(10).join(body)}
</body>
</html>"""


TEST_PAGE = os.getenv("TEST_PAGE", "") == "1"

TEST_PAGES = [
    ("Test A", [
        "<p>A1 gewoon</p>",
        '<p style="text-align:center">A2 midden</p>',
        '<p style="font-weight:bold">A3 vet</p>',
        '<p style="text-align:center;font-weight:bold">A4 midden vet</p>',
        "<p>A5 komma 5,8</p>",
        "<p>A6 graad 5°C</p>",
        "<p>A7 Wasmachine klaar 14</p>",
    ]),
    ("Test B", [
        '<p style="">B1 lege style</p>',
        "<p>B2 plus +5.8 C</p>",
        "<p>B3 Vaatwas klaar</p>",
        "<p>B4 entity 5&#176;C</p>",
        "<p>B5 dubbel  spatie</p>",
        "<p>B6 cijfers 14:32</p>",
        "<p>B7 regel zeven</p>",
    ]),
]


def render_test():
    """Alternates between two diagnostic pages every minute."""
    title, lines = TEST_PAGES[datetime.now(TZ).minute % 2]
    return f"""<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html PUBLIC "-//OMA//DTD XHTML Mobile 1.2//EN"
"http://www.openmobilealliance.org/tech/DTD/xhtml-mobile12.dtd">
<html xmlns="http://www.w3.org/1999/xhtml">
<head>
<title>{title}</title>
<meta name="expires" content="30" />
</head>
<body>
{chr(10).join(lines)}
</body>
</html>"""


@app.route("/info/request.do")
@app.route("/info/menu.jsp")
def info():
    if TEST_PAGE:
        page = render_test()
    else:
        page = render(request.args.get("handsetid", ""))
    app.logger.info("handset=%s sent:\n%s", request.args.get("handsetid", "-"), page)
    return Response(
        page,
        content_type="application/xhtml+xml; charset=utf-8",
        headers={"Cache-Control": "no-store"},
    )


@app.route("/health")
def health():
    return {"status": "ok"}


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000, debug=False)
