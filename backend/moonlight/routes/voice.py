"""Assist (Home Assistant's voice assistant) on the screens; see voice.py."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, WebSocket
from fastapi.responses import Response, StreamingResponse

from .. import auth, db, media, voice
from ..common import layout_name

router = APIRouter(prefix="/api/voice")


@router.get("/kiosks")
async def kiosk_assistants():
    """For Settings > Screens: kiosk apps' own voice assistants in Home Assistant, as the action that wakes each
    (Kiosk Satellite's esphome.<kiosk>_vs_wake)."""
    svc = media.service()
    if svc is None:
        raise HTTPException(status_code=409, detail="Moonlight isn't connected to Home Assistant")
    try:
        async with svc._client() as client:
            r = await client.get("/services")
        r.raise_for_status()
        domains = r.json()
    except Exception as e:  # noqa: BLE001 - Home Assistant down or odd: nothing to offer
        raise HTTPException(status_code=502, detail=f"Couldn't ask Home Assistant ({media._describe(e)})")
    out = []
    for d in domains if isinstance(domains, list) else []:
        if isinstance(d, dict) and d.get("domain") == "esphome":
            for name in sorted(d.get("services") or {}):
                if name.endswith("_vs_wake"):
                    out.append({"action": f"esphome.{name}", "name": name[:-len("_vs_wake")].replace("_", " ").strip()})
    return out


@router.post("/kiosk")
async def kiosk_wake(request: Request):
    """Start this screen's kiosk assistant listening (setup `kiosk_assist`), as if its wake word fired: the screen's
    Assist button on a kiosk whose own app holds the microphone. 409 when the screen has none."""
    me = auth.current(request)["display"]
    action = str(media.setup_of(me).get("kiosk_assist") or "") if me else ""
    if not action:
        raise HTTPException(status_code=409, detail="This screen has no kiosk assistant set (Settings > Screens)")
    svc = media.service()
    if svc is None:
        raise HTTPException(status_code=409, detail="Moonlight isn't connected to Home Assistant")
    domain, service = action.split(".", 1)
    try:
        await svc.call_service(domain, service, {"slot": 1})
    except media.MediaError as e:
        raise HTTPException(status_code=e.status, detail=str(e))
    return {"ok": True}


@router.get("")
async def status(layout: str = "compact"):
    """What this style of screen can do: {available, reason?, pipelines, preferred, pipeline, wake_engine, wake,
    replies, mic}. `pipeline` is the one screens use (Settings, else Home Assistant's preferred one)."""
    layout = layout_name(layout or "compact")
    with db.connect() as c:
        conf = voice.saved(c)
    out = {"available": False, "pipelines": [], "preferred": "", "pipeline": conf["pipeline"], "wake_engine": False,
           "wake": conf["wake"].get(layout, False), "wake_by_layout": conf["wake"], "replies": conf["replies"],
           "mic": conf["mic"]}
    svc = media.service()
    if svc is None:
        return {**out, "reason": "Moonlight isn't connected to Home Assistant"}
    try:
        got = await voice.pipelines(svc)
    except voice.VoiceError as e:
        return {**out, "reason": str(e)}
    ids = {p["id"] for p in got["pipelines"]}
    chosen = conf["pipeline"] if conf["pipeline"] in ids else got["preferred"]
    out.update(got, available=bool(got["pipelines"]), pipeline=chosen)
    if not got["pipelines"]:
        out["reason"] = "Home Assistant has no Assist pipeline yet"
    return out


@router.post("/sample")
async def start_sample(seconds: float = 20):
    """Record what the screens listening for the wake word hear for the next `seconds` (at most 60)."""
    voice.record_sample(seconds)
    return {"recording": min(max(seconds, 1), voice.SAMPLE_MAX_SECONDS)}


@router.get("/sample.wav")
async def sample():
    """The last recording made by POST /api/voice/sample (empty if none)."""
    return Response(voice.sample_wav(), media_type="audio/wav", headers={"Cache-Control": "no-store"})


@router.get("/sample.json")
async def sample_json(start: float = 0, seconds: float = 0):
    """Part of the last recording (at most 10 s from `start`) as base64 16-bit PCM, with its loudness every 100 ms."""
    return voice.sample_part(start, seconds)


@router.post("/sample/replay")
async def replay_sample():
    """Play the last recording to Home Assistant's wake word engine (as recorded, and slowed or sped up as if the
    screen had its sample rate wrong) and say which of them woke it."""
    svc = media.service()
    if svc is None:
        raise HTTPException(503, "Moonlight isn't connected to Home Assistant")
    with db.connect() as c:
        pipeline = voice.saved(c)["pipeline"]
    try:
        return await voice.replay_sample(svc, pipeline)
    except voice.VoiceError as e:
        raise HTTPException(e.status, str(e))


@router.websocket("/ws")
async def voice_socket(ws: WebSocket, layout: str = "compact"):
    await ws.accept()
    svc = media.service()
    if svc is None:
        await ws.send_json({"type": "error", "code": "unreachable", "message": "Moonlight isn't connected to Home Assistant"})
        await ws.close()
        return
    layout = layout_name(layout or "compact")
    with db.connect() as c:
        conf = voice.saved(c)
    replies, speaker = conf["replies"], ""
    display = auth.current(ws)["display"]
    if replies == "speaker":
        speaker = media.entity_for(layout, display)
        replies = "speaker" if speaker else "screen"  # a screen with no speaker answers out loud itself
    await voice.relay(ws, svc, pipeline=conf["pipeline"], replies=replies, speaker=speaker, display=display,
                      layout=layout)
    try:
        await ws.close()
    except RuntimeError:
        pass  # already closed by the screen


@router.get("/audio/{key}")
async def audio(key: str, request: Request):
    """A spoken reply, streamed from Home Assistant (only replies the voice relay has handed out)."""
    svc = media.service()
    if svc is None or voice.audio_path(key) is None:
        raise HTTPException(status_code=404, detail="That reply has gone")
    cm = voice.fetch_audio(svc, key)
    try:
        status, ctype, body = await cm.__aenter__()
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Couldn't fetch the reply from Home Assistant: {e}")
    if status != 200:
        await cm.__aexit__(None, None, None)
        raise HTTPException(status_code=502, detail=f"Home Assistant answered {status} for the reply")

    async def stream():
        try:
            async for chunk in body:
                yield chunk
        finally:
            await cm.__aexit__(None, None, None)

    return StreamingResponse(stream(), media_type=ctype if ctype.startswith("audio/") else "audio/mpeg",
                             headers={"Cache-Control": "no-store"})
