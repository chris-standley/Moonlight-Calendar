"""Screen pairing and the auth middleware: run from backend/ with `python -m pytest`."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from moonlight.main import create_app  # noqa: E402

PIN = "4321"
INGRESS_IP = "172.30.32.2"
INGRESS = {"X-Ingress-Path": "/api/hassio_ingress/abc123", "X-Remote-User-Display-Name": "Chris"}


# ---------------------------------------------------------------- auth on

@pytest.fixture
def app_on(tmp_path):
    return create_app(db_path=str(tmp_path / "t.db"), demo=False, static_dir=tmp_path / "no-dist", auth_enabled=True)


@pytest.fixture
def ha(app_on):
    """A Home Assistant user arriving through ingress."""
    c = TestClient(app_on, client=(INGRESS_IP, 40000), headers=INGRESS)
    assert c.patch("/api/settings", json={"pin": PIN}).status_code == 200
    return c


def lan(app, **kw):
    return TestClient(app, client=("192.168.1.50", 51000), **kw)


def pair(ha_client, screen, name="Kitchen", layout="kitchen"):
    start = screen.post("/api/pair/start", json={"layout": layout}).json()
    r = ha_client.post("/api/displays/approve", json={"code": start["code"], "name": name, "pin": PIN})
    assert r.status_code == 200, r.text
    r = screen.get(f"/api/pair/{start['pair_id']}")
    assert r.json()["status"] == "approved"
    return r.json()["token"], r.json()["display"]


def test_unpaired_lan_is_locked_out(app_on, ha):
    s = lan(app_on)
    assert s.get("/api/people").status_code == 401
    assert s.get("/api/people").json()["pairing"] is True
    assert s.post("/api/events", json={}).status_code == 401
    assert s.get("/api/health").status_code == 200
    assert s.get("/api/auth/status").json() == {"required": True, "authorised": False, "via": None, "display": None}
    # HTML still served so the pairing screen can load.
    assert s.get("/display/kitchen").status_code == 200
    # Faking the ingress header from the LAN, or the ingress IP without the header, is not enough.
    assert s.get("/api/people", headers=INGRESS).status_code == 401
    assert TestClient(app_on, client=(INGRESS_IP, 1)).get("/api/people").status_code == 401
    # A made-up token is rejected.
    assert s.get("/api/people", headers={"Authorization": "Bearer mlt_nope"}).status_code == 401
    with pytest.raises(WebSocketDisconnect):
        with s.websocket_connect("/api/ws") as ws:
            ws.receive_json()


def test_ingress_allowed(ha):
    assert ha.get("/api/people").status_code == 200
    st = ha.get("/api/auth/status").json()
    assert st["authorised"] and st["via"] == "ingress"
    with ha.websocket_connect("/api/ws") as ws:
        assert ws.receive_json()["type"] == "hello"


def test_pairing_flow(app_on, ha):
    screen = lan(app_on)
    start = screen.post("/api/pair/start", json={"layout": "kitchen"}).json()
    assert len(start["code"]) == 6 and start["code"].isdigit() and start["expires_in"] == 600
    assert screen.get(f"/api/pair/{start['pair_id']}").json()["status"] == "pending"
    assert screen.get("/api/pair/not-a-real-id").json() == {"status": "expired"}

    # Approving needs an authorised session, the right PIN and a waiting code.
    assert lan(app_on).post("/api/displays/approve", json={"code": start["code"], "pin": PIN}).status_code == 401
    assert ha.post("/api/displays/approve", json={"code": start["code"], "pin": "0000"}).status_code == 403
    bad_code = "000000" if start["code"] != "000000" else "111111"
    assert ha.post("/api/displays/approve", json={"code": bad_code, "pin": PIN}).status_code == 404
    assert ha.post("/api/displays/approve", json={"code": "12ab", "pin": PIN}).status_code == 400
    r = ha.post("/api/displays/approve", json={"code": start["code"], "name": "Kitchen", "pin": PIN})
    assert r.status_code == 200
    d = r.json()
    assert d["name"] == "Kitchen" and d["layout"] == "compact" and d["revoked"] is False

    r = screen.get(f"/api/pair/{start['pair_id']}")
    body = r.json()
    assert body["status"] == "approved" and body["token"].startswith("mlt_") and body["display"]["id"] == d["id"]
    sc = r.headers["set-cookie"]
    assert "moonlight_display=" in sc and "HttpOnly" in sc and "Max-Age=" in sc
    # Handed out once only.
    assert screen.get(f"/api/pair/{start['pair_id']}").json()["status"] == "expired"
    # The cookie now opens the API, and the screen shows up with last_seen.
    assert screen.get("/api/people").status_code == 200
    st = screen.get("/api/auth/status").json()
    assert st["via"] == "display" and st["display"]["name"] == "Kitchen"
    listed = screen.get("/api/displays").json()
    assert [x["id"] for x in listed] == [d["id"]] and listed[0]["current"] is True and listed[0]["last_seen"]
    assert ha.get("/api/displays").json()[0]["current"] is False
    # The token is stored hashed.
    import sqlite3
    from moonlight import db
    raw = sqlite3.connect(db.db_path()).execute("SELECT token_hash FROM displays").fetchone()[0]
    assert body["token"] not in raw


def test_token_bearer_query_and_websocket(app_on, ha):
    token, _ = pair(ha, lan(app_on))
    assert lan(app_on, headers={"Authorization": f"Bearer {token}"}).get("/api/people").status_code == 200
    # ?token= on the first page load (TouchKio) sets the long-lived cookie.
    fresh = lan(app_on)
    r = fresh.get(f"/display/kitchen?token={token}")
    assert r.status_code == 200 and "moonlight_display=" in r.headers.get("set-cookie", "")
    assert fresh.get("/api/people").status_code == 200
    # Bearer without cookie also (re)sets it.
    r = lan(app_on).get("/api/people", headers={"Authorization": f"Bearer {token}"})
    assert "moonlight_display=" in r.headers.get("set-cookie", "")
    with lan(app_on).websocket_connect(f"/api/ws?token={token}") as ws:
        assert ws.receive_json()["type"] == "hello"


def test_service_pairing_home_assistant(app_on, ha):
    """The HA integration pairs as a non-screen "service" client with a suggested name, then uses a Bearer token."""
    hass = lan(app_on)
    st = hass.get("/api/auth/status").json()
    assert st["required"] is True and st["authorised"] is False
    start = hass.post("/api/pair/start", json={"layout": "service", "name": "Home Assistant"}).json()
    assert start["layout"] == "service"
    # The approver can't turn it into a screen; a blank name falls back to the suggested one.
    r = ha.post("/api/displays/approve", json={"code": start["code"], "name": "", "layout": "kitchen", "pin": PIN})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["layout"] == "service" and d["name"] == "Home Assistant"
    token = hass.get(f"/api/pair/{start['pair_id']}").json()["token"]
    client = lan(app_on, headers={"Authorization": f"Bearer {token}"})
    assert client.get("/api/summary").status_code == 200
    assert client.get("/api/auth/status").json()["authorised"] is True
    with lan(app_on).websocket_connect("/api/ws", headers={"Authorization": f"Bearer {token}"}) as ws:
        assert ws.receive_json()["type"] == "hello"
    assert [x["layout"] for x in ha.get("/api/displays").json()] == ["service"]
    # Revoking it locks the integration out again (it then re-pairs via a reauth flow).
    assert ha.request("DELETE", f"/api/displays/{d['id']}", json={"pin": PIN}).status_code == 200
    assert client.get("/api/summary").status_code == 401


def test_pair_start_validation(app_on, ha):
    s = lan(app_on)
    assert s.post("/api/pair/start", json={"layout": "toaster"}).status_code == 400
    assert s.post("/api/pair/start", json={"layout": "kitchen", "name": 5}).status_code == 400
    # A screen can't be approved as a service, and a screen's suggested name is used when none is typed.
    start = s.post("/api/pair/start", json={"layout": "hallway", "name": "Landing"}).json()
    assert ha.post("/api/displays/approve",
                   json={"code": start["code"], "layout": "service", "pin": PIN}).status_code == 400
    d = ha.post("/api/displays/approve", json={"code": start["code"], "pin": PIN}).json()
    assert d["layout"] == "large" and d["name"] == "Landing"


def test_revoked_screen_is_rejected(app_on, ha):
    screen = lan(app_on)
    token, d = pair(ha, screen)
    assert screen.get("/api/people").status_code == 200
    assert ha.request("DELETE", f"/api/displays/{d['id']}", json={"pin": "0000"}).status_code == 403
    assert ha.request("DELETE", f"/api/displays/{d['id']}", json={"pin": PIN}).status_code == 200
    r = screen.get("/api/people")
    assert r.status_code == 401
    assert "Max-Age=0" in r.headers.get("set-cookie", "")  # stale cookie cleared
    assert lan(app_on, headers={"Authorization": f"Bearer {token}"}).get("/api/people").status_code == 401
    with pytest.raises(WebSocketDisconnect):
        with lan(app_on).websocket_connect(f"/api/ws?token={token}") as ws:
            ws.receive_json()
    assert ha.get("/api/displays").json() == []
    assert ha.request("DELETE", f"/api/displays/{d['id']}", json={"pin": PIN}).status_code == 404


def test_auth_off_by_default(tmp_path, monkeypatch):
    monkeypatch.delenv("MOONLIGHT_AUTH", raising=False)
    monkeypatch.delenv("SUPERVISOR_TOKEN", raising=False)
    app = create_app(db_path=str(tmp_path / "t.db"), demo=False, static_dir=tmp_path / "x")
    assert lan(app).get("/api/people").status_code == 200
    monkeypatch.setenv("SUPERVISOR_TOKEN", "abc")  # inside the add-on: on unless MOONLIGHT_AUTH=off
    app = create_app(db_path=str(tmp_path / "t.db"), demo=False, static_dir=tmp_path / "x")
    assert lan(app).get("/api/people").status_code == 401
    monkeypatch.setenv("MOONLIGHT_AUTH", "off")
    app = create_app(db_path=str(tmp_path / "t.db"), demo=False, static_dir=tmp_path / "x")
    assert lan(app).get("/api/people").status_code == 200


def test_rename_screen(app_on, ha):
    _, d = pair(ha, lan(app_on), name="Kitchen")
    r = ha.patch(f"/api/displays/{d['id']}", json={"name": "Kitchen wall", "pin": PIN})
    assert r.status_code == 200 and r.json()["name"] == "Kitchen wall"
    assert [x["name"] for x in ha.get("/api/displays").json()] == ["Kitchen wall"]
    assert ha.patch(f"/api/displays/{d['id']}", json={"name": "x", "pin": "0000"}).status_code == 403
    assert ha.patch(f"/api/displays/{d['id']}", json={"name": " ", "pin": PIN}).status_code == 400
    assert ha.patch("/api/displays/nope", json={"name": "x", "pin": PIN}).status_code == 404


def test_one_address_and_per_screen_setup(app_on, ha):
    s = lan(app_on)
    assert s.get("/display").status_code == 200
    token, d = pair(ha, s, name="Landing", layout="large")
    assert d["layout"] == "large" and d["own_setup"] is False
    assert d["setup"] == {"start": "calendar", "sections": ["calendar", "chores", "rewards", "meals", "recipes", "lists",
                                                         "nursery", "security", "energy"],
                          "speaker": "", "idle_minutes": 5, "top_bar": True, "menu_right": False, "ha_header": True, "settings_tab": True, "camera_viewer": "", "kiosk_assist": "",
                          "today": {"cards": ["meals", "tasks", "list"], "tasks_people": [], "shortcuts": []}}
    auth = {"Authorization": f"Bearer {token}"}
    me = s.get("/api/auth/status", headers=auth).json()["display"]
    assert me["name"] == "Landing" and me["current"] and me["setup"]["start"] == "calendar"

    # Its own setup: other screens of the same style keep following the style.
    _, other = pair(ha, lan(app_on), name="Study", layout="large")
    r = ha.patch(f"/api/displays/{d['id']}", json={"pin": PIN, "setup": {
        "sections": ["meals", "today"], "start": "meals", "speaker": "media_player.landing", "idle_minutes": 10}})
    assert r.status_code == 200, r.text
    assert r.json()["setup"] == {"start": "meals", "sections": ["today", "meals"], "speaker": "media_player.landing",
                                 "idle_minutes": 10, "top_bar": True, "menu_right": False, "ha_header": True, "settings_tab": True, "camera_viewer": "", "kiosk_assist": "",
                                 "today": {"cards": ["meals", "tasks", "list"], "tasks_people": [], "shortcuts": []}} and r.json()["own_setup"] is True
    shown = {x["name"]: x for x in ha.get("/api/displays").json()}
    assert shown["Study"]["setup"]["start"] == "calendar" and shown["Study"]["own_setup"] is False
    # Style settings change the screens that follow them, not the one with its own setup.
    ha.patch("/api/settings", json={"pin": PIN, "screens": {"large": {"start": "chores"}}})
    shown = {x["name"]: x for x in ha.get("/api/displays").json()}
    assert shown["Study"]["setup"]["start"] == "chores" and shown["Landing"]["setup"]["start"] == "meals"

    # Hiding the start section moves the start; a new style keeps its own setup; null follows the style again.
    r = ha.patch(f"/api/displays/{d['id']}", json={"pin": PIN, "setup": {"sections": ["today"]}}).json()
    assert r["setup"]["start"] == "today"
    r = ha.patch(f"/api/displays/{d['id']}", json={"pin": PIN, "layout": "kitchen", "name": "Kitchen"}).json()
    assert (r["layout"], r["name"], r["setup"]["sections"]) == ("compact", "Kitchen", ["today"])
    r = ha.patch(f"/api/displays/{d['id']}", json={"pin": PIN, "setup": None}).json()
    assert r["own_setup"] is False and r["setup"]["start"] == "today" and r["setup"]["idle_minutes"] == 3

    for bad in ({"setup": {"sections": []}}, {"setup": {"start": "settings"}}, {"setup": {"speaker": "light.x"}},
                {"setup": {"idle_minutes": -1}}, {"setup": {"colour": "red"}}, {"setup": []}, {"layout": "tv"},
                {"setup": {"bar": ["today", "calendar", "meals", "lists", "music"]}}, {"setup": {"bar": ["garage"]}},
                {"setup": {"bar": "today"}}):
        assert ha.patch(f"/api/displays/{d['id']}", json={"pin": PIN, **bad}).status_code == 400, bad
    assert ha.patch(f"/api/displays/{other['id']}", json={"pin": "0000", "layout": "phone"}).status_code == 403


def test_old_style_names_are_renamed(tmp_path):
    import sqlite3

    from moonlight import db

    path = str(tmp_path / "old.db")
    create_app(db_path=path, demo=False, static_dir=tmp_path / "x", auth_enabled=True)
    with sqlite3.connect(path) as c:
        c.execute("INSERT INTO displays(id, name, layout, token_hash, created_at, revoked) "
                  "VALUES('ds_1', 'Hall', 'hallway', 'h1', '2026-10-01', 0), ('ds_2', 'Kit', 'kitchen', 'h2', '2026-10-01', 0)")
        c.execute("INSERT INTO settings(key, value) VALUES('idle_minutes', '{\"hallway\": 9, \"kitchen\": 2, \"phone\": 0}')")
    db.init_db()
    with sqlite3.connect(path) as c:
        assert dict(c.execute("SELECT id, layout FROM displays")) == {"ds_1": "large", "ds_2": "compact"}
        assert c.execute("SELECT value FROM settings WHERE key = 'idle_minutes'").fetchone()[0] == \
            '{"large": 9, "compact": 2, "phone": 0}'


def test_recipes_join_menus_that_show_meals_once(tmp_path):
    import json
    import sqlite3

    from moonlight import db

    path = str(tmp_path / "old.db")
    create_app(db_path=path, demo=False, static_dir=tmp_path / "x", auth_enabled=True)
    with sqlite3.connect(path) as c:
        c.execute("DELETE FROM settings WHERE key = ?", (db.RECIPES_MARKER,))
        c.execute("INSERT OR REPLACE INTO settings(key, value) VALUES('screens', ?)", (json.dumps(
            {"large": {"start": "meals", "sections": ["calendar", "meals", "lists"]},
             "compact": {"start": "today", "sections": ["today", "lists"]}}),))
        c.execute("INSERT INTO displays(id, name, layout, token_hash, created_at, revoked, setup) "
                  "VALUES('ds_1', 'Hall', 'large', 'h1', '2026-10-01', 0, ?)", (json.dumps({"sections": ["meals"]}),))
    db.init_db()
    with sqlite3.connect(path) as c:
        screens = json.loads(c.execute("SELECT value FROM settings WHERE key = 'screens'").fetchone()[0])
        assert screens["large"]["sections"] == ["calendar", "meals", "recipes", "lists"]
        assert screens["compact"]["sections"] == ["today", "lists"]
        assert json.loads(c.execute("SELECT setup FROM displays").fetchone()[0])["sections"] == ["meals", "recipes"]
        # Hiding Recipes later sticks.
        c.execute("UPDATE settings SET value = ? WHERE key = 'screens'",
                  (json.dumps({"large": {"start": "meals", "sections": ["meals"]}}),))
    db.init_db()
    with sqlite3.connect(path) as c:
        assert json.loads(c.execute("SELECT value FROM settings WHERE key = 'screens'").fetchone()[0])["large"]["sections"] == ["meals"]


def test_the_phone_app_is_not_a_screen(app_on, ha):
    phone = lan(app_on)
    start = phone.post("/api/pair/start", json={"layout": "app", "name": "iPhone"}).json()
    assert start["layout"] == "app"
    r = ha.post("/api/displays/approve", json={"code": start["code"], "layout": "large", "pin": PIN})
    d = r.json()
    assert (d["layout"], d["name"]) == ("app", "iPhone")  # the approver can't make it a screen
    assert "setup" not in d
    token = phone.get(f"/api/pair/{start['pair_id']}").json()["token"]
    assert lan(app_on, headers={"Authorization": f"Bearer {token}"}).get("/api/people").status_code == 200
    assert ha.patch(f"/api/displays/{d['id']}", json={"pin": PIN, "layout": "phone"}).status_code == 400
    assert ha.patch(f"/api/displays/{d['id']}", json={"pin": PIN, "name": "Chris's iPhone"}).json()["name"] == "Chris's iPhone"


def test_bottom_bar_choice(app_on, ha):
    """A compact screen stood upright keeps up to four chosen tabs in its bottom bar; unset = automatic."""
    _, d = pair(ha, lan(app_on), name="Kitchen", layout="compact")
    assert "bar" not in d["setup"]
    r = ha.patch(f"/api/displays/{d['id']}", json={"pin": PIN, "setup": {"bar": ["today", "meals", "music", "meals"]}})
    assert r.status_code == 200, r.text
    assert r.json()["setup"]["bar"] == ["today", "meals", "music"] and r.json()["own_setup"] is True
    r = ha.patch(f"/api/displays/{d['id']}", json={"pin": PIN, "setup": {"idle_minutes": 4}}).json()
    assert r["setup"]["bar"] == ["today", "meals", "music"]  # other changes keep it
    r = ha.patch(f"/api/displays/{d['id']}", json={"pin": PIN, "setup": {"bar": None}}).json()
    assert "bar" not in r["setup"]

    # The style's choice, for compact screens without their own setup.
    _, other = pair(ha, lan(app_on), name="Hall", layout="compact")
    assert ha.patch("/api/settings", json={"pin": PIN, "screens": {"compact": {"bar": ["calendar", "settings"]}}}).status_code == 200
    shown = {x["name"]: x for x in ha.get("/api/displays").json()}
    assert shown["Hall"]["setup"]["bar"] == ["calendar", "settings"]
    assert ha.patch("/api/settings", json={"pin": PIN, "screens": {"compact": {"bar": ["x"]}}}).status_code == 400
    ha.patch("/api/settings", json={"pin": PIN, "screens": {"compact": {"bar": None}}})
    shown = {x["name"]: x for x in ha.get("/api/displays").json()}
    assert "bar" not in shown["Hall"]["setup"]


def test_device_in_home_assistant_becomes_its_own_screen(app_on, ha):
    """A kiosk that can only open Home Assistant pages (ingress) claims a screen of its own, with its own setup."""
    assert lan(app_on).post("/api/displays/this", json={"pin": PIN}).status_code == 401
    assert ha.post("/api/displays/this", json={"pin": "0000"}).status_code == 403
    r = ha.post("/api/displays/this", json={"pin": PIN, "name": "Office Echo Show", "layout": "compact"})
    assert r.status_code == 200, r.text
    token, d = r.json()["token"], r.json()["display"]
    assert (d["name"], d["layout"], d["current"]) == ("Office Echo Show", "compact", True)

    # Under ingress the token says which screen this is; without it, it's just the Home Assistant app.
    me = {"Authorization": f"Bearer {token}"}
    st = ha.get("/api/auth/status", headers=me).json()
    assert st["via"] == "ingress" and st["display"]["id"] == d["id"]
    other_phone = TestClient(app_on, client=(INGRESS_IP, 40001), headers=INGRESS)
    assert other_phone.get("/api/auth/status").json()["display"] is None
    assert ha.post("/api/displays/this", json={"pin": PIN}, headers=me).status_code == 409

    # Its own sections; another compact screen keeps following the style.
    _, kitchen = pair(ha, lan(app_on), name="Kitchen", layout="compact")
    r = ha.patch(f"/api/displays/{d['id']}", json={"pin": PIN, "setup": {"sections": ["energy", "security"], "start": "energy",
                                                                            "idle_minutes": 0}})
    assert r.status_code == 200, r.text
    assert ha.get("/api/auth/status", headers=me).json()["display"]["setup"]["sections"] == ["security", "energy"]
    shown = {x["name"]: x for x in ha.get("/api/displays").json()}
    assert shown["Kitchen"]["own_setup"] is False and "today" in shown["Kitchen"]["setup"]["sections"]


def test_small_style_top_bar_and_camera_viewer(app_on, ha):
    """The small style (a 5.5in kiosk) starts without a top bar and with fewer sections; any screen can turn the top
    bar off and name a kiosk camera viewer."""
    r = ha.post("/api/displays/this", json={"pin": PIN, "name": "Office Echo Show", "layout": "small"})
    assert r.status_code == 200, r.text
    d = r.json()["display"]
    assert d["layout"] == "small" and d["setup"]["top_bar"] is False and d["setup"]["camera_viewer"] == ""
    assert d["setup"]["sections"] == ["today", "calendar", "chores", "lists", "security", "energy"]
    s = ha.get("/api/settings").json()
    assert s["screens"]["small"]["top_bar"] is False and s["idle_minutes"]["small"] == 3

    url = f"/api/displays/{d['id']}"
    for bad_setup in ({"top_bar": "no"}, {"menu_right": 1}, {"ha_header": "off"}, {"settings_tab": 0},
                      {"kiosk_assist": "esphome.ks_echo_show_5_open_url"}, {"camera_viewer": "camera.driveway"}, {"camera_viewer": 3}):
        assert ha.patch(url, json={"pin": PIN, "setup": bad_setup}).status_code == 400
    r = ha.patch(url, json={"pin": PIN, "setup": {"top_bar": True, "menu_right": True, "ha_header": False, "settings_tab": False,
                                                  "kiosk_assist": "esphome.ks_echo_show_5_vs_wake",
                                                  "camera_viewer": "select.office_echo_show_5_camera_view"}})
    assert r.status_code == 200, r.text
    assert r.json()["setup"]["top_bar"] is True and r.json()["setup"]["menu_right"] is True
    assert r.json()["setup"]["ha_header"] is False and r.json()["setup"]["settings_tab"] is False
    assert r.json()["setup"]["kiosk_assist"] == "esphome.ks_echo_show_5_vs_wake"
    assert r.json()["setup"]["camera_viewer"] == "select.office_echo_show_5_camera_view"

    # Per style too, from Settings: a compact screen without its top bar.
    r = ha.patch("/api/settings", json={"pin": PIN, "screens": {"compact": {"top_bar": False}}})
    assert r.status_code == 200 and r.json()["screens"]["compact"]["top_bar"] is False
    assert ha.patch("/api/settings", json={"pin": PIN, "screens": {"compact": {"top_bar": 0}}}).status_code == 400
