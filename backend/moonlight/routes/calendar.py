"""Settings, PIN, people and events."""
from __future__ import annotations

import asyncio
import json
import os
import re
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Body, HTTPException

from .. import (
    caldav_sync, countdowns, db, energy, event_scan, ha_client, home_security, media, public_holidays, recipe_import,
    security, seed, voice,
)
from ..common import (
    as_datetime, as_int, bad, body_dict, choice, hub, next_sort, not_found, opt_str,
    person_exists, req_str, require_pin,
)
from ..recurrence import expand_event, normalize_repeat
from . import displays as displays_routes
from .recipes import image_url, reader, tidy_images
from . import immich as immich_routes

router = APIRouter(prefix="/api")

# ---------------------------------------------------------------- settings


def settings_out(c) -> dict:
    out = {k: db.get_setting(c, k, v) for k, v in db.default_settings().items()}
    # A style added later (small, 0.9.34) starts from its defaults in installs that saved the others.
    for k in ("screens", "idle_minutes"):
        out[k] = {**db.DEFAULT_SETTINGS[k], **(out[k] if isinstance(out[k], dict) else {})}
    out["pin_set"] = bool(db.get_setting(c, "pin_hash"))
    out["media_players"] = media.players_setting(c)
    out["holidays"] = public_holidays.region(c)
    out["security"] = {**home_security.saved(c), "popup": home_security.popup_setting(c)}
    out["energy"] = energy.saved(c)
    out["voice"] = voice.saved(c)
    saved_wx = db.get_setting(c, "weather_entity", None)
    out["weather_entity"] = ha_client.env_entity() if saved_wx is None else saved_wx
    return out


@router.get("/settings")
def get_settings():
    with db.connect() as c:
        return settings_out(c)


@router.get("/holidays")
def get_holidays(start: str, end: str, country: str | None = None, subdiv: str = ""):
    """Public holidays start..end inclusive, in the household's region or the `country`/`subdiv` given (to preview one
    in Settings before saving it)."""
    try:
        lo, hi = date.fromisoformat(start), date.fromisoformat(end)
    except ValueError:
        raise bad("start and end must be dates like 2026-12-01")
    if hi < lo or (hi - lo).days > 800:
        raise bad("end must be after start, at most two years later")
    if country is not None:
        r = public_holidays.validate({"country": country, "subdiv": subdiv})
    else:
        with db.connect() as c:
            r = public_holidays.region(c)
    return public_holidays.between(r, lo, hi)


@router.get("/holidays/countries")
def holiday_countries():
    """Countries (and their regions) with known public holidays, for Settings."""
    return public_holidays.countries()


@router.patch("/settings")
async def patch_settings(body: dict = Body(...)):
    body = body_dict(body)
    pin = body.get("pin")
    if pin is None or str(pin) == "":
        raise bad("pin is required")
    new_pin = body.get("new_pin")
    if new_pin not in (None, "") and not re.fullmatch(r"\d{4}", str(new_pin)):
        raise bad("new_pin must be 4 digits")
    with db.connect() as c:
        if db.get_setting(c, "pin_hash"):
            require_pin(c, pin)
        else:
            db.set_pin(c, str(pin))  # first PIN supplied becomes the household PIN
        if "family_name" in body:
            db.set_setting(c, "family_name", req_str(body, "family_name"))
        if "week_start" in body:
            db.set_setting(c, "week_start", choice(body["week_start"], "week_start", ("monday", "sunday")))
        if "temp_unit" in body:
            db.set_setting(c, "temp_unit", choice(body["temp_unit"], "temp_unit", ("C", "F")))
        if "theme" in body:
            db.set_setting(c, "theme", choice(body["theme"], "theme", ("auto", "light", "dark")))
        if "chore_approval" in body:
            if not isinstance(body["chore_approval"], bool):
                raise bad("chore_approval must be a boolean")
            db.set_setting(c, "chore_approval", body["chore_approval"])
        immich_routes.apply_settings(c, body)  # screensaver_seconds, idle_minutes, photo_details, screensaver_countdowns, screensaver_music
        media_changed = media.apply_settings(c, body)  # media_players
        displays_routes.apply_settings(c, body)  # screens
        security_changed = home_security.apply_settings(c, body)  # security
        energy_changed = energy.apply_settings(c, body)  # energy
        voice.apply_settings(c, body)  # voice
        if "weather_entity" in body:
            wx = "" if body["weather_entity"] is None else body["weather_entity"]
            if not isinstance(wx, str) or (wx.strip() and not ha_client.ENTITY_RE.match(wx.strip())):
                raise bad("weather_entity must be a weather entity id like weather.home, or empty for demo weather")
            db.set_setting(c, "weather_entity", wx.strip())
        holidays_changed = "holidays" in body and public_holidays.validate(body["holidays"]) != public_holidays.region(c)
        if "holidays" in body:
            db.set_setting(c, public_holidays.KEY, public_holidays.validate(body["holidays"]))
        tz_changed = False
        if "timezone" in body:
            try:
                ZoneInfo(str(body["timezone"]))
            except Exception:
                raise bad("timezone must be an IANA zone name like Europe/London")
            tz_changed = db.get_setting(c, "timezone", db.default_timezone()) != body["timezone"]
            db.set_setting(c, "timezone", str(body["timezone"]))
        if new_pin not in (None, ""):
            db.set_pin(c, str(new_pin))
        out = settings_out(c)
    if tz_changed:
        await asyncio.to_thread(caldav_sync.reparse_all)
        await hub.broadcast("events")
    if holidays_changed:
        await hub.broadcast("events", "chores")
    if media_changed:
        media.settings_changed()
        await hub.broadcast("media")
    if security_changed:
        await home_security.settings_changed()
    if energy_changed:
        await energy.settings_changed()
    await hub.broadcast("settings")
    return out


def _sample_data() -> dict:
    path = os.environ.get("MOONLIGHT_SEED") or seed.default_seed_path()
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except OSError:
        return {}


@router.get("/sample-data")
def sample_data():
    """How much of the demo family (seeded on first start) is still here, for Settings > Sample data."""
    with db.connect() as c:
        return {"remaining": seed.count_sample(c, _sample_data())}


@router.post("/sample-data/remove")
async def remove_sample_data(body: dict = Body(...)):
    body = body_dict(body)
    with db.connect() as c:
        require_pin(c, body.get("pin"))
        removed = seed.remove_sample(c, _sample_data())
    for topic in ("people", "events", "chores", "points", "rewards", "lists", "meals", "recipes"):
        await hub.broadcast(topic)
    return {"removed": removed}


@router.post("/pin/verify")
def verify_pin(body: dict = Body(...)):
    body = body_dict(body)
    with db.connect() as c:
        return {"ok": security.check_pin(c, body.get("pin"))}


# ---------------------------------------------------------------- people

ROLES = ("adult", "child")
NAME_MAX = 40
HEX_COLOR = re.compile(r"^#(?:[0-9A-Fa-f]{3}|[0-9A-Fa-f]{6})$")


def person_name(body: dict) -> str:
    name = req_str(body, "name")
    if len(name) > NAME_MAX:
        raise bad(f"name must be at most {NAME_MAX} characters")
    return name


def person_color(body: dict) -> str:
    color = req_str(body, "color")
    if not HEX_COLOR.match(color):
        raise bad("color must look like #RRGGBB")
    if len(color) == 4:  # #RGB -> #RRGGBB (screens tint the colour, which needs six digits)
        color = "#" + "".join(ch * 2 for ch in color[1:])
    return color.upper()


def initials(name: str) -> str:
    parts = [p for p in name.split() if p]
    if not parts:
        return "?"
    if len(parts) == 1:
        return parts[0][0].upper()
    return (parts[0][0] + parts[-1][0]).upper()


def person_out(r: dict) -> dict:
    return {
        "id": r["id"], "name": r["name"], "initials": initials(r["name"]),
        "color": r["color"], "role": r["role"], "sort": r["sort"], "birthday": r.get("birthday"),
    }


def person_birthday(body: dict) -> str | None:
    try:
        return countdowns.normalize_birthday(body.get("birthday"))
    except ValueError:
        raise bad("birthday must be a date like 2018-11-23, or 11-23 without the year")


@router.get("/people")
def list_people():
    with db.connect() as c:
        return [person_out(r) for r in db.rows(c, "SELECT * FROM people ORDER BY sort, name")]


@router.post("/people")
async def create_person(body: dict = Body(...)):
    body = body_dict(body)
    name = person_name(body)
    color = person_color(body)
    role = choice(body.get("role", "child"), "role", ROLES)
    birthday = person_birthday(body)
    with db.connect() as c:
        pid = db.new_id("p")
        sort = as_int(body["sort"], "sort") if "sort" in body else next_sort(c, "people")
        c.execute("INSERT INTO people(id, name, color, role, sort, birthday) VALUES(?,?,?,?,?,?)",
                  (pid, name, color, role, sort, birthday))
        out = person_out(db.row(c, "SELECT * FROM people WHERE id = ?", (pid,)))
    await hub.broadcast("people", "points", *(("countdowns",) if birthday else ()))
    return out


@router.patch("/people/{person_id}")
async def update_person(person_id: str, body: dict = Body(...)):
    body = body_dict(body)
    with db.connect() as c:
        r = db.row(c, "SELECT * FROM people WHERE id = ?", (person_id,))
        if not r:
            raise not_found("Person not found")
        if "name" in body:
            r["name"] = person_name(body)
        if "color" in body:
            r["color"] = person_color(body)
        if "role" in body:
            r["role"] = choice(body["role"], "role", ROLES)
        if "sort" in body:
            r["sort"] = as_int(body["sort"], "sort")
        if "birthday" in body:
            r["birthday"] = person_birthday(body)
        c.execute("UPDATE people SET name=?, color=?, role=?, sort=?, birthday=? WHERE id=?",
                  (r["name"], r["color"], r["role"], r["sort"], r.get("birthday"), person_id))
        out = person_out(r)
    await hub.broadcast("people", "countdowns")
    return out


@router.delete("/people/{person_id}")
async def delete_person(person_id: str, body: dict | None = Body(None)):
    body = body_dict(body)
    with db.connect() as c:
        require_pin(c, body.get("pin"))
        if not person_exists(c, person_id):
            raise not_found("Person not found")
        c.execute("DELETE FROM people WHERE id = ?", (person_id,))
        # Detach from events; drop their chores, completions, ledger and personal rewards.
        for ev in db.rows(c, "SELECT id, person_ids FROM events"):
            ids = json.loads(ev["person_ids"])
            if person_id in ids:
                ids.remove(person_id)
                c.execute("UPDATE events SET person_ids = ? WHERE id = ?", (json.dumps(ids), ev["id"]))
        c.execute("DELETE FROM completions WHERE chore_id IN (SELECT id FROM chores WHERE person_id = ?)",
                  (person_id,))
        c.execute("DELETE FROM chores WHERE person_id = ?", (person_id,))
        c.execute("DELETE FROM ledger WHERE person_id = ?", (person_id,))
        c.execute("DELETE FROM rewards WHERE person_id = ?", (person_id,))
        c.execute("UPDATE items SET person_id = NULL WHERE person_id = ?", (person_id,))
        for cal in db.rows(c, "SELECT id, person_ids FROM calendars"):
            ids = json.loads(cal["person_ids"])
            if person_id in ids:
                ids.remove(person_id)
                c.execute("UPDATE calendars SET person_ids = ? WHERE id = ?", (json.dumps(ids), cal["id"]))
    # "accounts": calendars' person mappings changed too (Settings > Calendars refetches on it).
    await hub.broadcast("people", "events", "chores", "points", "rewards", "lists", "accounts", "countdowns")
    return {"ok": True}


# ---------------------------------------------------------------- events


# Synced events (calendar_id set) take their people from the calendar mapping unless the event
# names its own (X-MOONLIGHT-PEOPLE), and their colour from the calendar.
EVENT_SELECT = ("SELECT e.*, cal.person_ids AS cal_person_ids, cal.color AS cal_color, a.kind AS source, "
                "COALESCE(cal.busy_blocks, cal.busy_auto) AS cal_busy_blocks, cal.read_only AS cal_read_only "
                "FROM events e LEFT JOIN calendars cal ON cal.id = e.calendar_id "
                "LEFT JOIN accounts a ON a.id = cal.account_id")


def known_people(c) -> set[str]:
    return {r["id"] for r in db.rows(c, "SELECT id FROM people")}


def event_out(r: dict, known: set[str] | None = None) -> dict:
    """`known` (the people who still exist) drops stale ids, e.g. from a synced event's X-MOONLIGHT-PEOPLE or a
    calendar mapping written before someone was removed."""
    out = {
        "id": r["id"], "title": r["title"], "person_ids": json.loads(r["person_ids"]),
        "start": r["start"], "end": r["end"], "all_day": bool(r["all_day"]),
        "location": r["location"], "notes": r["notes"],
        "repeat": json.loads(r["repeat"]) if r["repeat"] else None,
        "calendar_id": r.get("calendar_id"), "source": r.get("source"),
        "custom_repeat": bool(r.get("custom_repeat")), "color": r.get("cal_color"),
        "read_only": bool(r.get("cal_read_only")),
        # Only on calendars shown as free/busy blocks: busy | tentative | away | elsewhere | free.
        "busy": (r.get("busy") or "busy") if r.get("cal_busy_blocks") else None,
        "attachments": [{"id": i, "url": image_url(i)} for i in json.loads(r.get("attachments") or "[]")],
    }
    if known is not None:
        out["person_ids"] = [p for p in out["person_ids"] if p in known]
    if out["calendar_id"] and not out["person_ids"]:
        out["person_ids"] = json.loads(r.get("cal_person_ids") or "[]")
        if known is not None:
            out["person_ids"] = [p for p in out["person_ids"] if p in known]
    return out


def _load_event(c, event_id: str) -> dict | None:
    return db.row(c, EVENT_SELECT + " WHERE e.id = ?", (event_id,))


def next_occurrence(c, event_id: str, today: date, years: int = 2) -> date | None:
    """The day of an event's next occurrence that hasn't ended before `today` (for countdowns), or None if it's gone
    or has no more within `years`."""
    r = _load_event(c, event_id)
    if not r:
        return None
    ev = event_out(r)
    lo = datetime.combine(today, time(0))
    if not ev["repeat"] and not r.get("custom_repeat"):
        start = datetime.fromisoformat(ev["start"])
        return start.date() if datetime.fromisoformat(ev["end"]) > lo or start >= lo else None
    hi = datetime.combine(date(today.year + years, today.month, min(today.day, 28)), time(0))
    if r.get("custom_repeat") and r.get("raw_ics"):
        occ = caldav_sync.expand_custom(ev, r["raw_ics"], f"{r['id']}:{r['etag']}", lo, hi)
    else:
        occ = expand_event(ev, lo, hi, public_holidays.checker(c))
    starts = sorted(o["start"] for o in occ)
    return datetime.fromisoformat(starts[0]).date() if starts else None


def _sync_error(e: Exception) -> HTTPException:
    if isinstance(e, ValueError):
        return bad(str(e))
    return HTTPException(status_code=getattr(e, "status", 502), detail=str(e))


def _apply_event_fields(c, ev: dict, body: dict, creating: bool) -> dict:
    if creating or "title" in body:
        ev["title"] = req_str(body, "title")
    if creating or "person_ids" in body:
        ids = body.get("person_ids") or []
        if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
            raise bad("person_ids must be a list of ids")
        # Ids of people who were removed (a screen showing an older copy of the event) are dropped, not refused.
        ev["person_ids"] = [i for i in dict.fromkeys(ids) if person_exists(c, i)]
    if "all_day" in body or creating:
        ev["all_day"] = bool(body.get("all_day", False))
    if creating or "start" in body:
        ev["start"] = as_datetime(body.get("start"), "start")
    if creating or "end" in body:
        ev["end"] = as_datetime(body.get("end"), "end") if body.get("end") is not None else None
    if ev.get("end") is None:
        ev["end"] = ev["start"]
    if ev["all_day"]:
        # Snap to midnight; end is exclusive, so at least the next day.
        s = datetime.fromisoformat(ev["start"]).date()
        e = datetime.fromisoformat(ev["end"])
        e_day = e.date() if e.time() == time(0) else date.fromordinal(e.date().toordinal() + 1)
        if e_day <= s:
            e_day = date.fromordinal(s.toordinal() + 1)
        ev["start"] = f"{s.isoformat()}T00:00"
        ev["end"] = f"{e_day.isoformat()}T00:00"
    if ev["end"] < ev["start"]:
        raise bad("end must not be before start")
    if creating or "location" in body:
        ev["location"] = opt_str(body, "location")
    if creating or "notes" in body:
        ev["notes"] = opt_str(body, "notes")
    if creating or "repeat" in body:
        try:
            ev["repeat"] = normalize_repeat(body.get("repeat"))
        except ValueError as e:
            raise bad(str(e))
    if creating or "attachments" in body:
        ev["attachments"] = _attachment_ids(c, body.get("attachments"))
    else:
        ev["attachments"] = [a["id"] for a in ev.get("attachments") or []]
    return ev


MAX_ATTACHMENTS = 10


def _attachment_ids(c, value) -> list[str]:
    """Pictures kept with an event: uploaded with POST /api/images, given as ids or as {id, url} from GET."""
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > MAX_ATTACHMENTS:
        raise bad(f"attachments must be a list of at most {MAX_ATTACHMENTS} pictures")
    ids = [v.get("id") if isinstance(v, dict) else v for v in value]
    for i in ids:
        if not isinstance(i, str) or not c.execute("SELECT 1 FROM images WHERE id = ?", (i,)).fetchone():
            raise bad("attachments must be uploaded pictures (POST /api/images)")
    return list(dict.fromkeys(ids))


def _save_attachments(event_id: str, ids: list[str]) -> None:
    """Pictures stay on Moonlight, also for events in a synced calendar, so they're written after the event itself
    (a move between calendars re-creates the row)."""
    with db.connect() as c:
        c.execute("UPDATE events SET attachments = ? WHERE id = ?", (json.dumps(ids), event_id))


def _save_event(c, ev: dict, insert: bool) -> None:
    args = (ev["title"], json.dumps(ev["person_ids"]), ev["start"], ev["end"], int(ev["all_day"]),
            ev["location"], ev["notes"], json.dumps(ev["repeat"]) if ev["repeat"] else None, ev["id"])
    if insert:
        c.execute('INSERT INTO events(title, person_ids, start, "end", all_day, location, notes, repeat, id) '
                  "VALUES(?,?,?,?,?,?,?,?,?)", args)
    else:
        c.execute('UPDATE events SET title=?, person_ids=?, start=?, "end"=?, all_day=?, location=?, notes=?, '
                  "repeat=? WHERE id=?", args)


def _window(start: str, end: str) -> tuple[datetime, datetime]:
    try:
        return datetime.combine(date.fromisoformat(start), time(0)), datetime.combine(date.fromisoformat(end), time(0))
    except ValueError:
        raise bad("start and end must be YYYY-MM-DD")


def _occurrences(rs: datetime, re_: datetime, calendars: str) -> list[dict]:
    """Every occurrence between rs and re_ of the events that `calendars` (SQL on cal) lets through."""
    if re_ <= rs:
        return []
    rs_s, re_s = rs.strftime("%Y-%m-%dT%H:%M"), re_.strftime("%Y-%m-%dT%H:%M")
    with db.connect() as c:
        # Repeating series are expanded in Python; one-offs are pre-filtered in SQL.
        candidates = db.rows(
            c,
            EVENT_SELECT + f' WHERE ({calendars}) AND (e.repeat IS NOT NULL '
            'OR e.custom_repeat = 1 OR (e.start < ? AND (e."end" > ? OR e.start >= ?)))',
            (re_s, rs_s, rs_s),
        )
        known = known_people(c)
        is_holiday = public_holidays.checker(c)
    out = []
    for r in candidates:
        if r.get("custom_repeat") and r.get("raw_ics"):
            out.extend(caldav_sync.expand_custom(event_out(r, known), r["raw_ics"], f"{r['id']}:{r['etag']}", rs, re_))
        else:
            out.extend(expand_event(event_out(r, known), rs, re_, is_holiday))
    out = [o for o in out if o.get("busy") != "free"]  # free time on a busy-blocks calendar isn't shown
    out.sort(key=lambda o: (o["start"], not o["all_day"], o["end"], o["title"]))
    return out


@router.get("/events")
def list_events(start: str, end: str):
    rs, re_ = _window(start, end)
    return _occurrences(rs, re_, "e.calendar_id IS NULL OR cal.visible = 1")


@router.get("/events/screensaver")
def screensaver_events(start: str, end: str):
    """Events between start and end in the calendars set to show on the screensaver while they're on (an energy
    saving session, say), also when the calendar itself is hidden. Screens pick the ones happening now."""
    rs, re_ = _window(start, end)
    return _occurrences(rs, re_, "cal.screensaver_now = 1")


@router.get("/events/{event_id}")
def get_event(event_id: str):
    with db.connect() as c:
        r = _load_event(c, event_id)
        known = known_people(c)
    if not r:
        raise not_found("Event not found")
    return event_out(r, known)


@router.post("/events")
async def create_event(body: dict = Body(...)):
    body = body_dict(body)
    with db.connect() as c:
        ev = _apply_event_fields(c, {"id": db.new_id("e")}, body, creating=True)
        try:
            target = caldav_sync.target_calendar(c, body, ev["person_ids"])
        except ValueError as e:
            raise bad(str(e))
        if target is None:
            _save_event(c, ev, insert=True)
    if target is not None:  # written to iCloud first; stored once the server accepts it
        try:
            await asyncio.to_thread(caldav_sync.save_event, None, ev, target, True)
        except (caldav_sync.SyncError, ValueError) as e:
            await hub.broadcast("accounts")
            raise _sync_error(e)
    _save_attachments(ev["id"], ev["attachments"])
    with db.connect() as c:
        out = event_out(_load_event(c, ev["id"]), known_people(c))
    await hub.broadcast("events")
    return out


@router.patch("/events/{event_id}")
async def update_event(event_id: str, body: dict = Body(...)):
    body = body_dict(body)
    with db.connect() as c:
        r = _load_event(c, event_id)
        if not r:
            raise not_found("Event not found")
        ev = _apply_event_fields(c, event_out(r, known_people(c)), body, creating=False)
        try:
            target = caldav_sync.target_calendar(c, body, ev["person_ids"], current=r["calendar_id"])
        except ValueError as e:
            raise bad(str(e))
        if target is None and r["calendar_id"] is None:
            _save_event(c, ev, insert=False)
    if target is not None or r["calendar_id"] is not None:
        try:
            await asyncio.to_thread(caldav_sync.save_event, r, ev, target, "repeat" in body)
        except (caldav_sync.SyncError, ValueError) as e:
            await hub.broadcast("events", "accounts")
            raise _sync_error(e)
        if target is None:  # moved from a synced calendar to local-only
            with db.connect() as c:
                _save_event(c, ev, insert=False)
    _save_attachments(event_id, ev["attachments"])
    with db.connect() as c:
        out = event_out(_load_event(c, event_id), known_people(c))
    await hub.broadcast("events")
    return out


@router.delete("/events/{event_id}")
async def delete_event(event_id: str):
    with db.connect() as c:
        r = db.row(c, "SELECT * FROM events WHERE id = ?", (event_id,))
        if not r:
            raise not_found("Event not found")
        if r["calendar_id"] is None:
            c.execute("DELETE FROM events WHERE id = ?", (event_id,))
    if r["calendar_id"] is not None:
        try:
            await asyncio.to_thread(caldav_sync.delete_event, r)
        except caldav_sync.SyncError as e:
            await hub.broadcast("events", "accounts")
            raise _sync_error(e)
    with db.connect() as c:
        tidy_images(c)
    await hub.broadcast("events")
    return {"ok": True}


@router.post("/events/scan")
async def scan_event(body: dict = Body(...)):
    """{image: id from POST /api/images, today?: YYYY-MM-DD}: Claude reads a photo of an invitation or flier into an
    unsaved draft event, with the photo as its attachment. One Anthropic request per call."""
    body = body_dict(body)
    with db.connect() as c:
        key, model = reader(c)
        iid = body.get("image")
        r = db.row(c, "SELECT mime, data FROM images WHERE id = ?", (iid,)) if isinstance(iid, str) else None
        if not r:
            raise bad("image must be an uploaded picture (POST /api/images)")
        people = [person_out(p) for p in db.rows(c, "SELECT * FROM people ORDER BY sort, name")]
    if not key:
        raise HTTPException(status_code=409, detail="Reading invitations here needs Claude: add an Anthropic API key in "
                            "Settings › Recipes. The iPhone app can read them on the phone without one.")
    today = date.fromisoformat(body["today"]) if isinstance(body.get("today"), str) and re.fullmatch(
        r"\d{4}-\d{2}-\d{2}", body["today"]) else date.today()
    try:
        d = await event_scan.read_invite(key, model, (r["mime"], r["data"]), today, [p["name"] for p in people])
    except recipe_import.ImportError_ as e:
        raise HTTPException(status_code=422, detail=str(e))
    names = {n.casefold() for n in d.pop("for_people")}
    return {**d, "person_ids": [p["id"] for p in people if p["name"].casefold() in names],
            "attachments": [{"id": iid, "url": image_url(iid)}]}
