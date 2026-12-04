"""Today's side column per screen (setup `today`) and its shortcut buttons."""
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from moonlight import media
from moonlight.main import create_app

TOKEN = "t0ken"
PIN = "1234"


class FakeHA:
    def __init__(self):
        self.calls: list = []
        self.states = [
            {"entity_id": "light.office", "state": "off", "attributes": {"friendly_name": "Office light"}},
            {"entity_id": "script.movie_time", "state": "off", "attributes": {"friendly_name": "Movie time"}},
            {"entity_id": "sensor.temp", "state": "20", "attributes": {}},
            {"entity_id": "assist_satellite.echo_dot", "state": "idle", "attributes": {"friendly_name": "Echo Dot"}},
            {"entity_id": "media_player.kitchen", "state": "idle", "attributes": {"friendly_name": "Kitchen"}},
            {"entity_id": "tts.piper", "state": "unknown", "attributes": {}},
        ]

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/core/api/states":
            return httpx.Response(200, json=self.states)
        if path.startswith("/core/api/services/"):
            self.calls.append((path.removeprefix("/core/api/services/"), json.loads(request.content)))
            return httpx.Response(200, json=[])
        return httpx.Response(404)


@pytest.fixture
def ha():
    return FakeHA()


@pytest.fixture
def client(tmp_path, ha):
    media.reset()
    media.set_service(media.MediaService("http://supervisor/core/api", TOKEN, transport=httpx.MockTransport(ha.handler)))
    app = create_app(db_path=str(tmp_path / "t.db"), demo=False, auth_enabled=False)
    c = TestClient(app)
    c.patch("/api/settings", json={"pin": PIN})
    yield c
    media.reset()


def as_screen(monkeypatch, setup: dict, layout: str = "compact"):
    from moonlight import auth
    screen = {"id": "ds_1", "layout": layout, "setup": json.dumps(setup)}
    monkeypatch.setattr(auth, "current", lambda request: {"via": "display", "display": screen, "user": None})


def test_today_setup_defaults_and_checks(client):
    from moonlight import db
    from moonlight.routes import displays
    with db.connect() as c:
        assert displays.style_setup(c, "compact")["today"] == {"cards": ["meals", "tasks", "music", "list"], "tasks_people": [], "shortcuts": []}
        assert displays.style_setup(c, "large")["today"]["cards"] == ["meals", "tasks", "list"]
        c.execute("INSERT INTO people(id, name, color, role) VALUES('p_chris', 'Chris', '#123456', 'adult')")
        got = displays.check_today(c, "small", {"cards": ["tasks", "shortcuts", "tasks"], "tasks_people": ["p_chris"], "shortcuts": [
            {"label": " Office light ", "emoji": "💡", "kind": "toggle", "entity_id": "light.office"},
            {"id": "ann", "label": "Announce", "kind": "announce", "targets": ["assist_satellite.echo_dot", "media_player.kitchen"]}]})
        assert got["cards"] == ["tasks", "shortcuts"] and got["tasks_people"] == ["p_chris"]
        assert got["shortcuts"][0]["label"] == "Office light" and len(got["shortcuts"][0]["id"]) == 8
        assert got["shortcuts"][1] == {"id": "ann", "label": "Announce", "emoji": "", "kind": "announce",
                                       "targets": ["assist_satellite.echo_dot", "media_player.kitchen"]}
        for bad in ({"cards": ["weather"]}, {"tasks_people": ["p_nobody"]}, {"colour": 1},
                    {"shortcuts": [{"label": "Lock", "kind": "toggle", "entity_id": "lock.front_door"}]},
                    {"shortcuts": [{"label": "", "kind": "toggle", "entity_id": "light.office"}]},
                    {"shortcuts": [{"label": "Say", "kind": "announce", "targets": []}]}):
            with pytest.raises(Exception):
                displays.check_today(c, "small", bad)


def test_entities_for_the_picker(client):
    got = client.get("/api/shortcuts/entities").json()
    assert [t["entity_id"] for t in got["toggles"]] == ["light.office", "script.movie_time"]
    assert [s["entity_id"] for s in got["speakers"]] == ["assist_satellite.echo_dot", "media_player.kitchen"]


def test_a_screen_runs_only_its_own_shortcuts(client, ha, monkeypatch):
    assert client.get("/api/shortcuts").json() == []  # not a screen
    today = {"cards": ["shortcuts"], "shortcuts": [
        {"id": "light", "label": "Light", "kind": "toggle", "entity_id": "light.office"},
        {"id": "movie", "label": "Movie", "kind": "toggle", "entity_id": "script.movie_time"},
        {"id": "ann", "label": "Announce", "kind": "announce", "targets": ["assist_satellite.echo_dot", "media_player.kitchen"]}]}
    as_screen(monkeypatch, {"today": today}, "small")
    mine = client.get("/api/shortcuts").json()
    assert [(m["id"], m["state"]) for m in mine] == [("light", "off"), ("movie", "off"), ("ann", None)]
    assert client.post("/api/shortcuts/light").json()["ok"] is True
    assert ha.calls[-1] == ("homeassistant/toggle", {"entity_id": "light.office"})
    client.post("/api/shortcuts/movie")
    assert ha.calls[-1] == ("script/turn_on", {"entity_id": "script.movie_time"})
    assert client.post("/api/shortcuts/ann", json={"message": " "}).status_code == 400
    assert client.post("/api/shortcuts/ann", json={"message": "Dinner's ready"}).json() == {"ok": True, "failed": []}
    assert ("assist_satellite/announce", {"entity_id": "assist_satellite.echo_dot", "message": "Dinner's ready"}) in ha.calls
    assert ("tts/speak", {"entity_id": "tts.piper", "media_player_entity_id": "media_player.kitchen", "message": "Dinner's ready"}) in ha.calls
    assert client.post("/api/shortcuts/nope").status_code == 404
