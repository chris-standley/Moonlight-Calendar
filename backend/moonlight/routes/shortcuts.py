"""Shortcut buttons on a screen's Today (Settings > Screens > Today): lights, switches, scripts and scenes in Home
Assistant, and announcements said on chosen speakers. A screen can only run the shortcuts set up for it."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Body, HTTPException, Request

from .. import auth, db, media
from ..common import body_dict
from .displays import ANNOUNCE_TARGET_RE, SHORTCUT_ENTITY_RE, style_setup

router = APIRouter(prefix="/api/shortcuts")

MAX_MESSAGE = 300
RUN_SERVICE = {"script": ("script", "turn_on"), "scene": ("scene", "turn_on"), "button": ("button", "press"),
               "input_button": ("input_button", "press")}  # the rest toggle


def _mine(request: Request) -> list[dict]:
    me = auth.current(request)["display"]
    if not me:
        return []
    with db.connect() as c:
        setup = {**style_setup(c, me["layout"]), **media.setup_of(me)}
    return list((setup.get("today") or {}).get("shortcuts") or [])


def _svc() -> media.MediaService:
    svc = media.service()
    if svc is None:
        raise HTTPException(status_code=409, detail="Moonlight isn't connected to Home Assistant")
    return svc


async def _states(svc: media.MediaService) -> list[dict]:
    try:
        async with svc._client() as client:
            r = await client.get("/states")
        r.raise_for_status()
        got = r.json()
    except Exception as e:  # noqa: BLE001 - Home Assistant down or odd
        raise HTTPException(status_code=502, detail=f"Couldn't ask Home Assistant ({media._describe(e)})")
    return [s for s in got if isinstance(s, dict) and isinstance(s.get("entity_id"), str)] if isinstance(got, list) else []


@router.get("")
async def mine(request: Request):
    """This screen's shortcuts, each with `state` ("on", "off", ... or null when Home Assistant can't say)."""
    items = _mine(request)
    states: dict[str, dict] = {}
    svc = media.service()
    if svc is not None and any(i["kind"] == "toggle" for i in items):
        try:
            states = {s["entity_id"]: s for s in await _states(svc)}
        except HTTPException:
            states = {}
    out = []
    for i in items:
        st = states.get(i.get("entity_id", "")) if i["kind"] == "toggle" else None
        out.append({**i, "state": st.get("state") if st else None})
    return out


@router.get("/entities")
async def entities():
    """For Settings > Screens > Today: what a shortcut can switch or run, and the speakers an announcement can go to."""
    svc = _svc()
    toggles, speakers = [], []
    for s in await _states(svc):
        eid = s["entity_id"]
        name = str((s.get("attributes") or {}).get("friendly_name") or eid)
        if SHORTCUT_ENTITY_RE.match(eid):
            toggles.append({"entity_id": eid, "name": name, "state": s.get("state")})
        elif ANNOUNCE_TARGET_RE.match(eid):
            speakers.append({"entity_id": eid, "name": name, "state": s.get("state")})
    key = lambda x: (x["entity_id"].split(".")[0], x["name"].lower())  # noqa: E731
    return {"toggles": sorted(toggles, key=key), "speakers": sorted(speakers, key=key)}


@router.post("/{sid}")
async def run(sid: str, request: Request, body: dict | None = Body(None)):
    """Run one of this screen's shortcuts. An announcement takes `{message}`."""
    body = body_dict(body)
    sc = next((i for i in _mine(request) if i["id"] == sid), None)
    if sc is None:
        raise HTTPException(status_code=404, detail="That shortcut isn't set up on this screen")
    svc = _svc()
    if sc["kind"] == "toggle":
        eid = sc["entity_id"]
        domain, service = RUN_SERVICE.get(eid.split(".")[0], ("homeassistant", "toggle"))
        try:
            await svc.call_service(domain, service, {"entity_id": eid})
        except media.MediaError as e:
            raise HTTPException(status_code=e.status, detail=str(e))
        return {"ok": True, "failed": []}
    message = str(body.get("message") or "").strip()
    if not message:
        raise HTTPException(status_code=400, detail="Write what to say")
    if len(message) > MAX_MESSAGE:
        raise HTTPException(status_code=400, detail=f"Keep it under {MAX_MESSAGE} characters")
    tts = ""
    if any(t.startswith("media_player.") for t in sc["targets"]):
        tts = next((s["entity_id"] for s in await _states(svc) if s["entity_id"].startswith("tts.")), "")

    async def say(target: str) -> str | None:
        try:
            if target.startswith("assist_satellite."):
                await svc.call_service("assist_satellite", "announce", {"entity_id": target, "message": message})
            elif tts:
                await svc.call_service("tts", "speak", {"entity_id": tts, "media_player_entity_id": target, "message": message})
            else:
                return f"{target}: Home Assistant has no text-to-speech"
        except media.MediaError as e:
            return f"{target}: {e}"
        return None

    errors = [e for e in await asyncio.gather(*(say(t) for t in sc["targets"])) if e]
    if len(errors) == len(sc["targets"]):
        raise HTTPException(status_code=502, detail=errors[0])
    return {"ok": True, "failed": errors}
