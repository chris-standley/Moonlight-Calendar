"""Wall screens: pairing (TV-app style 6-digit code), the list of paired screens, their setup, revoking.

Every screen opens the same address (/display) and is told apart by the token it got when it was paired. Each
paired screen has a name, a style (large, compact or phone) and its own setup: menu sections, the section it opens
on, its speaker and its screensaver delay. A screen whose setup was never changed follows its style's settings
(Settings `screens`, `media_players`, `idle_minutes`), which are also what the Home Assistant app shows.

Two kinds of device that aren't screens pair the same way: `layout: "service"` (the Home Assistant integration) and
`layout: "app"` (the iPhone and iPad app, which belongs to a person rather than a wall). They have no style or setup,
are listed apart from the screens so they can be revoked, and approving can't turn a screen into one or back.
"""
from __future__ import annotations

import json
import re
import secrets
import threading
import time

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import JSONResponse

from .. import auth, db, media, security
from ..common import LAYOUTS, as_int, bad, body_dict, choice, hub, layout_name, not_found, opt_str, require_pin

router = APIRouter(prefix="/api")

SECTIONS = ("today", "calendar", "chores", "rewards", "meals", "recipes", "lists", "nursery", "security", "energy")  # Settings is always shown
# The bottom bar of a compact screen stood upright: up to four of its menu's tabs, the rest under More.
BAR_TABS = (*SECTIONS, "music", "settings")
BAR_MAX = 4
# A kiosk app's own camera viewer, opened by choosing one of its views (Kiosk Satellite: select.<kiosk>_camera_view).
CAMERA_VIEWER_RE = re.compile(r"^select\.[a-z0-9_]+$")
# A kiosk app's own voice assistant, started as if its wake word fired (Kiosk Satellite: esphome.<kiosk>_vs_wake).
KIOSK_ASSIST_RE = re.compile(r"^esphome\.[a-z0-9_]+_vs_wake$")
# Today's side column (setup `today`): which cards, in order; whose tasks; and shortcut buttons.
TODAY_CARDS = ("meals", "tasks", "music", "list", "shortcuts")
SHORTCUT_ENTITY_RE = re.compile(r"^(light|switch|fan|input_boolean|script|scene|button|input_button)\.[a-z0-9_]+$")
ANNOUNCE_TARGET_RE = re.compile(r"^(assist_satellite|media_player)\.[a-z0-9_]+$")
SHORTCUT_ID_RE = re.compile(r"^[a-z0-9]{1,16}$")
MAX_SHORTCUTS = 12


def default_today(layout: str) -> dict:
    """Today as it always was: meals and the children's tasks, then (compact screens) what's playing and the shopping
    list; a small screen has room for the first two."""
    cards = {"large": ["meals", "tasks", "list"], "phone": ["meals", "tasks", "list"], "small": ["meals", "tasks"]}.get(
        layout, ["meals", "tasks", "music", "list"])
    return {"cards": cards, "tasks_people": [], "shortcuts": []}
SERVICE = "service"  # a non-screen client, e.g. the Home Assistant integration
APP = "app"  # the iPhone and iPad app
NOT_SCREENS = (SERVICE, APP)
DEFAULT_NAMES = {SERVICE: "Service", APP: "Phone", "phone": "Phone"}
PAIR_TTL = 600  # seconds a pairing code stays valid
MAX_PENDING = 50
_pairings: dict[str, dict] = {}  # pair_id -> {code, layout, name, expires, token, display}
_lock = threading.Lock()


def _purge(now: float) -> None:
    for pid in [p for p, e in _pairings.items() if e["expires"] < now]:
        del _pairings[pid]


def style_setup(c, layout: str) -> dict:
    """What a screen of this style shows when it has no setup of its own."""
    screens = db.get_setting(c, "screens", db.DEFAULT_SETTINGS["screens"])
    idle = db.get_setting(c, "idle_minutes", db.DEFAULT_SETTINGS["idle_minutes"])
    s = {**db.DEFAULT_SETTINGS["screens"][layout], **(screens.get(layout) or {})}
    out = {"start": s["start"], "sections": list(s["sections"]), "speaker": media.players_setting(c)[layout],
           "idle_minutes": idle.get(layout, db.DEFAULT_SETTINGS["idle_minutes"][layout]),
           "top_bar": s.get("top_bar", True) is not False, "menu_right": s.get("menu_right") is True,
           "ha_header": s.get("ha_header", True) is not False, "settings_tab": s.get("settings_tab", True) is not False,
           "camera_viewer": "", "kiosk_assist": "", "today": default_today(layout)}
    if s.get("bar"):
        out["bar"] = list(s["bar"])  # unset = the menu's first four
    return out


def display_out(d: dict, current_id: str | None = None, c=None) -> dict:
    out = {
        "id": d["id"], "name": d["name"], "layout": d["layout"], "created_at": d["created_at"],
        "last_seen": d["last_seen"], "revoked": bool(d["revoked"]), "current": d["id"] == current_id,
    }
    if d["layout"] in LAYOUTS:
        own = media.setup_of(d)
        if c is None:
            with db.connect() as c2:
                base = style_setup(c2, d["layout"])
        else:
            base = style_setup(c, d["layout"])
        out["setup"] = {**base, **{k: v for k, v in own.items() if k in base or k == "bar"}}
        out["own_setup"] = bool(own)
    return out


def create_display(name: str, layout: str) -> tuple[str, dict]:
    """Store a new paired screen; returns its token (shown once) and row."""
    token = auth.new_token()
    d = {"id": db.new_id("ds"), "name": name, "layout": layout, "token_hash": auth.hash_token(token),
         "created_at": db.now_iso(), "last_seen": None, "revoked": 0, "setup": None}
    with db.connect() as c:
        c.execute(
            "INSERT INTO displays(id, name, layout, token_hash, created_at, last_seen, revoked) "
            "VALUES(:id, :name, :layout, :token_hash, :created_at, :last_seen, :revoked)", d)
    return token, d


@router.get("/auth/status")
def auth_status(request: Request):
    a = auth.current(request)
    return {
        "required": a["enabled"],
        "authorised": a["via"] is not None,
        "via": a["via"],
        "display": display_out(a["display"], a["display"]["id"]) if a["display"] else None,
    }


@router.post("/pair/start")
def pair_start(body: dict | None = Body(None)):
    body = body_dict(body)
    security.limit_pair_start()
    layout = body.get("layout") or "compact"
    layout = layout if layout in NOT_SCREENS else layout_name(layout)
    name = opt_str(body, "name").strip()[:60]  # suggested name, used if the approver leaves it blank
    now = time.time()
    with _lock:
        _purge(now)
        if len(_pairings) >= MAX_PENDING:
            raise HTTPException(status_code=429, detail="Too many screens waiting to pair; try again later")
        codes = {e["code"] for e in _pairings.values()}
        code = f"{secrets.randbelow(1_000_000):06d}"
        while code in codes:
            code = f"{secrets.randbelow(1_000_000):06d}"
        pair_id = secrets.token_urlsafe(24)
        _pairings[pair_id] = {"code": code, "layout": layout, "name": name, "expires": now + PAIR_TTL, "token": None, "display": None}
    return {"pair_id": pair_id, "code": code, "layout": layout, "expires_in": PAIR_TTL}


@router.get("/pair/{pair_id}")
def pair_poll(pair_id: str, request: Request):
    now = time.time()
    with _lock:
        _purge(now)
        entry = _pairings.get(pair_id)
        if entry is None:
            return {"status": "expired"}
        if entry["token"] is None:
            return {"status": "pending", "expires_in": int(entry["expires"] - now)}
        del _pairings[pair_id]  # the token is handed out exactly once
    token = entry["token"]
    resp = JSONResponse({"status": "approved", "token": token, "display": entry["display"]})
    resp.headers.append("set-cookie", auth.cookie_header(token, auth.is_secure(request)))
    return resp


@router.get("/displays")
def list_displays(request: Request):
    me = auth.current(request)["display"]
    with db.connect() as c:
        ds = db.rows(c, "SELECT * FROM displays WHERE revoked = 0 ORDER BY created_at")
        return [display_out(d, me["id"] if me else None, c) for d in ds]


@router.post("/displays/approve")
async def approve(body: dict = Body(...)):
    body = body_dict(body)
    code = str(body.get("code") or "").strip().replace(" ", "")
    if not (len(code) == 6 and code.isdigit()):
        raise HTTPException(status_code=400, detail="Enter the 6-digit code shown on the screen")
    with db.connect() as c:
        require_pin(c, body.get("pin"))
    now = time.time()
    with _lock:
        _purge(now)
        found = next(((pid, e) for pid, e in _pairings.items() if e["code"] == code and e["token"] is None), None)
        if found is None:
            raise not_found("No screen is waiting with that code (codes expire after 10 minutes)")
        pid, entry = found
        if entry["layout"] in NOT_SCREENS:
            layout = entry["layout"]  # not a screen: no style, whatever the approver picked
        else:
            layout = layout_name(body.get("layout") or entry["layout"])
        name = (opt_str(body, "name").strip()[:60] or entry.get("name")
                or DEFAULT_NAMES.get(layout) or f"{layout.capitalize()} screen")
        token, d = create_display(name, layout)
        entry["token"] = token
        entry["display"] = display_out(d, d["id"])
        entry["expires"] = now + 120  # the waiting screen polls every few seconds
    await hub.broadcast("displays")
    return display_out(d)


@router.post("/displays/this")
async def claim_this_device(request: Request, body: dict = Body(...)):
    """Make the device Moonlight is open on through Home Assistant (ingress) a screen of its own: `{pin, name?,
    layout?}`. A kiosk whose start page can only be a Home Assistant page (Kiosk Satellite, say) gets its own name,
    style and setup this way without the LAN pairing code. Returns the screen and its token (shown once); the browser
    keeps the token and sends it with every request, which the auth middleware reads under ingress too."""
    body = body_dict(body)
    a = auth.current(request)
    if a["via"] != "ingress":
        raise HTTPException(status_code=403, detail="Only from Moonlight opened in Home Assistant; other screens pair with a code")
    if a["display"]:
        raise HTTPException(status_code=409, detail=f"This device is already the screen {a['display']['name']}")
    with db.connect() as c:
        require_pin(c, body.get("pin"))
    layout = layout_name(body.get("layout") or "compact")
    name = opt_str(body, "name").strip()[:60] or DEFAULT_NAMES.get(layout) or f"{layout.capitalize()} screen"
    token, d = create_display(name, layout)
    await hub.broadcast("displays")
    return {"token": token, "display": display_out(d, d["id"])}


@router.patch("/displays/{display_id}")
async def update(display_id: str, request: Request, body: dict = Body(...)):
    """Change a paired screen: `{pin, name?, layout?, setup?}`. `setup` is `{start?, sections?, speaker?,
    idle_minutes?, bar?, top_bar?, menu_right?, ha_header?, settings_tab?, camera_viewer?, kiosk_assist?, today?}` merged into its own setup, or `null` to follow its style again."""
    body = body_dict(body)
    with db.connect() as c:
        require_pin(c, body.get("pin"))
        d = db.row(c, "SELECT * FROM displays WHERE id = ? AND revoked = 0", (display_id,))
        if not d:
            raise not_found("Screen not found")
        if "name" in body:
            name = str(body["name"] or "").strip()[:60] if isinstance(body["name"], str) else ""
            if not name:
                raise bad("name is required")
            d["name"] = name
        if d["layout"] in NOT_SCREENS and ("layout" in body or "setup" in body):
            raise bad("Only screens have a style and setup")
        if "layout" in body:
            d["layout"] = layout_name(body["layout"])
        if "setup" in body:
            d["setup"] = None if body["setup"] is None else json.dumps(
                _check_setup(c, d["layout"], {**media.setup_of(d), **_as_dict(body["setup"])}))
        c.execute("UPDATE displays SET name = ?, layout = ?, setup = ? WHERE id = ?",
                  (d["name"], d["layout"], d.get("setup"), display_id))
        me = auth.current(request)["display"]
        out = display_out(d, me["id"] if me else None, c)
    if "setup" in body:
        media.settings_changed()  # its own speaker may be new
    await hub.broadcast("displays")
    return out


def _as_dict(val) -> dict:
    if not isinstance(val, dict):
        raise bad("setup must be an object like {\"start\": \"today\"}, or null")
    return val


def _check_setup(c, layout: str, s: dict) -> dict:
    """Validate a screen's own setup; anything not given comes from its style."""
    base = style_setup(c, layout)
    out = {}
    for k, v in s.items():
        if k == "sections":
            if not isinstance(v, list) or not v or any(x not in SECTIONS for x in v):
                raise bad("setup.sections must be a non-empty list of " + ", ".join(SECTIONS))
            out[k] = [x for x in SECTIONS if x in v]
        elif k == "start":
            out[k] = choice(v, "setup.start", SECTIONS)
        elif k == "speaker":
            v = "" if v is None else v
            if not isinstance(v, str) or (v and not media.ENTITY_RE.match(v.strip())):
                raise bad("setup.speaker must be a media_player entity id or empty")
            out[k] = v.strip()
        elif k == "idle_minutes":
            v = as_int(v, "setup.idle_minutes")
            if not 0 <= v <= 1440:
                raise bad("setup.idle_minutes must be between 0 (never) and 1440")
            out[k] = v
        elif k == "bar":
            if v is not None:  # null = back to the menu's first four
                out[k] = check_bar(v, "setup.bar")
        elif k in ("top_bar", "menu_right", "ha_header", "settings_tab"):
            if not isinstance(v, bool):
                raise bad(f"setup.{k} must be true or false")
            out[k] = v
        elif k == "camera_viewer":
            v = "" if v is None else v
            if not isinstance(v, str) or (v.strip() and not CAMERA_VIEWER_RE.match(v.strip())):
                raise bad("setup.camera_viewer must be a select entity id (a kiosk's camera view) or empty")
            out[k] = v.strip()
        elif k == "today":
            out[k] = check_today(c, layout, v)
        elif k == "kiosk_assist":
            v = "" if v is None else v
            if not isinstance(v, str) or (v.strip() and not KIOSK_ASSIST_RE.match(v.strip())):
                raise bad("setup.kiosk_assist must be a kiosk's wake action (esphome.<kiosk>_vs_wake) or empty")
            out[k] = v.strip()
        else:
            raise bad(f"Unknown setup field {k}")
    sections = out.get("sections", base["sections"])
    if out.get("start", base["start"]) not in sections:
        out["start"] = sections[0]
    return out


def check_today(c, layout: str, v) -> dict:
    """setup.today: {cards?, tasks_people?, shortcuts?}; anything not given is as it always was."""
    if v is None:
        return default_today(layout)
    if not isinstance(v, dict):
        raise bad("setup.today must be an object like {\"cards\": [\"tasks\", \"shortcuts\"]}")
    out = default_today(layout)
    for k in v:
        if k not in out:
            raise bad(f"Unknown setup.today field {k}")
    if "cards" in v:
        cards = v["cards"]
        if not isinstance(cards, list) or any(x not in TODAY_CARDS for x in cards):
            raise bad("setup.today.cards must be a list of " + ", ".join(TODAY_CARDS))
        out["cards"] = list(dict.fromkeys(cards))
    if "tasks_people" in v:
        ids = v["tasks_people"]
        if not isinstance(ids, list) or any(not isinstance(x, str) for x in ids):
            raise bad("setup.today.tasks_people must be a list of person ids (empty: the children)")
        known = {r["id"] for r in c.execute("SELECT id FROM people").fetchall()}
        missing = [x for x in ids if x not in known]
        if missing:
            raise bad(f"No such person: {missing[0]}")
        out["tasks_people"] = list(dict.fromkeys(ids))
    if "shortcuts" in v:
        out["shortcuts"] = check_shortcuts(v["shortcuts"])
    return out


def check_shortcuts(items) -> list[dict]:
    """Shortcut buttons: {id?, label, emoji?, kind: "toggle", entity_id} turns a light, switch, script or scene on and
    off (or runs it); {id?, label, emoji?, kind: "announce", targets} asks for a message and says it on those speakers."""
    if not isinstance(items, list) or len(items) > MAX_SHORTCUTS:
        raise bad(f"setup.today.shortcuts must be a list of up to {MAX_SHORTCUTS}")
    out, seen = [], set()
    for i, it in enumerate(items):
        f = f"setup.today.shortcuts[{i}]"
        if not isinstance(it, dict):
            raise bad(f"{f} must be an object")
        label = it.get("label")
        if not isinstance(label, str) or not label.strip() or len(label.strip()) > 30:
            raise bad(f"{f}.label must be 1 to 30 characters")
        emoji = it.get("emoji") or ""
        if not isinstance(emoji, str) or len(emoji) > 8:
            raise bad(f"{f}.emoji must be up to 8 characters")
        sid = it.get("id")
        if not (isinstance(sid, str) and SHORTCUT_ID_RE.match(sid)) or sid in seen:
            sid = secrets.token_hex(4)
        seen.add(sid)
        kind = it.get("kind")
        sc = {"id": sid, "label": label.strip(), "emoji": emoji.strip(), "kind": kind}
        if kind == "toggle":
            ent = it.get("entity_id")
            if not isinstance(ent, str) or not SHORTCUT_ENTITY_RE.match(ent.strip()):
                raise bad(f"{f}.entity_id must be a light, switch, fan, input_boolean, script, scene or button")
            sc["entity_id"] = ent.strip()
        elif kind == "announce":
            targets = it.get("targets")
            if (not isinstance(targets, list) or not targets or len(targets) > 10
                    or any(not isinstance(t, str) or not ANNOUNCE_TARGET_RE.match(t) for t in targets)):
                raise bad(f"{f}.targets must list 1 to 10 assist_satellite or media_player entities")
            sc["targets"] = list(dict.fromkeys(targets))
        else:
            raise bad(f"{f}.kind must be toggle or announce")
        out.append(sc)
    return out


def check_bar(v, field: str) -> list[str]:
    """The tabs a compact screen keeps in its bottom bar when upright, in the order given."""
    if not isinstance(v, list) or len(v) > BAR_MAX or any(x not in BAR_TABS for x in v):
        raise bad(f"{field} must be a list of up to {BAR_MAX} of " + ", ".join(BAR_TABS))
    return list(dict.fromkeys(v))


def apply_settings(c, body: dict) -> None:
    """PATCH /api/settings `screens`: {layout: {start?, sections?, bar?}}; layouts not sent are kept."""
    if "screens" not in body:
        return
    val = body["screens"]
    if not isinstance(val, dict):
        raise bad("screens must be an object like {\"compact\": {\"start\": \"today\"}}")
    cur = {k: dict(v) for k, v in db.get_setting(c, "screens", db.DEFAULT_SETTINGS["screens"]).items()}
    for layout, conf in val.items():
        layout = layout_name(layout, "screens keys")
        if not isinstance(conf, dict):
            raise bad("screens keys are large, compact, phone, each an object")
        s = {**db.DEFAULT_SETTINGS["screens"][layout], **cur.get(layout, {})}
        if "sections" in conf:
            secs = conf["sections"]
            if not isinstance(secs, list) or not secs or any(x not in SECTIONS for x in secs):
                raise bad(f"screens.{layout}.sections must be a non-empty list of " + ", ".join(SECTIONS))
            s["sections"] = [x for x in SECTIONS if x in secs]
        if "start" in conf:
            s["start"] = choice(conf["start"], f"screens.{layout}.start", SECTIONS)
        for flag in ("top_bar", "menu_right", "ha_header", "settings_tab"):
            if flag in conf:
                if not isinstance(conf[flag], bool):
                    raise bad(f"screens.{layout}.{flag} must be true or false")
                s[flag] = conf[flag]
        if "bar" in conf:
            if conf["bar"] is None:
                s.pop("bar", None)
            else:
                s["bar"] = check_bar(conf["bar"], f"screens.{layout}.bar")
        if s["start"] not in s["sections"]:
            if "start" in conf:
                raise bad(f"screens.{layout}.start must be one of its sections")
            s["start"] = s["sections"][0]
        cur[layout] = s
    db.set_setting(c, "screens", cur)


@router.delete("/displays/{display_id}")
async def revoke(display_id: str, body: dict | None = Body(None)):
    body = body_dict(body)
    with db.connect() as c:
        require_pin(c, body.get("pin"))
        if not db.row(c, "SELECT id FROM displays WHERE id = ? AND revoked = 0", (display_id,)):
            raise not_found("Screen not found")
        c.execute("UPDATE displays SET revoked = 1 WHERE id = ?", (display_id,))
    auth.forget_seen(display_id)
    await hub.broadcast("displays")
    return {"ok": True}
