"""Benutzerverwaltung: Rollen, Sperren, Passwortwechsel, Projektsichtbarkeit (privat/geteilt)."""

from __future__ import annotations

import uuid
from typing import Any

from .conftest import USER_PASSWORD, create_user, user_client


def _name(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:6]}"


def test_new_user_must_change_password_first(app: Any, authed: tuple[Any, dict[str, str]]) -> None:
    c, h = authed
    name = _name("bea")
    u = create_user(c, h, name)
    assert u["must_change_password"] and not u["is_admin"] and not u["allow_external_ai"]
    bc, bh = user_client(app, name, change_password=False)
    me = bc.get("/api/auth/me").json()
    assert me["must_change_password"] is True and me["is_admin"] is False
    # Vor dem Passwortwechsel ist nichts außer Anmeldung/Passwort erlaubt
    r = bc.get("/api/projects")
    assert r.status_code == 403 and "Passwort" in r.json()["message"]
    # Gleiches Passwort zählt nicht als Wechsel
    same = bc.post("/api/auth/password", json={"current": USER_PASSWORD, "new": USER_PASSWORD}, headers=bh)
    assert same.status_code == 400
    ok = bc.post("/api/auth/password", json={"current": USER_PASSWORD, "new": "neu-und-lang-123"}, headers=bh)
    assert ok.status_code == 200
    assert bc.get("/api/projects").status_code == 200
    assert bc.get("/api/auth/me").json()["must_change_password"] is False


def test_non_admin_cannot_administrate(app: Any, authed: tuple[Any, dict[str, str]]) -> None:
    c, h = authed
    name = _name("ole")
    create_user(c, h, name)
    oc, oh = user_client(app, name)
    assert oc.get("/api/users").status_code == 403
    assert (
        oc.post("/api/users", json={"username": "x-y", "password": "0123456789"}, headers=oh).status_code
        == 403
    )
    assert oc.put("/api/textai/mode", json={"mode": "hybrid"}, headers=oh).status_code == 403
    assert oc.post("/api/setup/models/download", json={"keys": []}, headers=oh).status_code == 403
    assert oc.put("/api/setup/ollama", json={}, headers=oh).status_code in (403, 422)
    assert oc.post("/api/textai/prices", json={}, headers=oh).status_code in (403, 422)
    # Lesen der Einrichtung bleibt erlaubt (Statusanzeigen, Stimmenstudio)
    assert oc.get("/api/setup").status_code == 200
    assert oc.get("/api/textai").status_code == 200


def test_private_projects_are_invisible_to_others(app: Any, authed: tuple[Any, dict[str, str]]) -> None:
    c, h = authed
    name = _name("ida")
    create_user(c, h, name)
    ic, ih = user_client(app, name)
    p = ic.post("/api/projects", json={"title": "Geheim"}, headers=ih).json()
    pid = p["id"]
    assert p["visibility"] == "private" and p["is_owner"] and p["can_manage"]
    assert p["owner"]["username"] == name
    role = ic.post(f"/api/projects/{pid}/roles", json={"name": "Erzähler"}, headers=ih).json()
    v = ic.post(f"/api/projects/{pid}/script/versions", json={"mode": "template"}, headers=ih).json()
    ch = ic.post(f"/api/script-versions/{v['id']}/chapters", json={"title": "K1"}, headers=ih).json()

    # Administration sieht fremde private Projekte nicht – weder in Listen noch über IDs
    assert pid not in {x["id"] for x in c.get("/api/projects").json()}
    assert c.get(f"/api/projects/{pid}").status_code == 404
    assert c.get(f"/api/projects/{pid}/roles").status_code in (404, 405)
    assert c.patch(f"/api/roles/{role['id']}", json={"name": "X"}, headers=h).status_code == 404
    assert c.get(f"/api/script-versions/{v['id']}").status_code == 404
    # Über die Elternkette (Kapitel → Fassung → Projekt)
    assert c.patch(f"/api/script-chapters/{ch['id']}", json={"title": "X"}, headers=h).status_code == 404
    assert c.delete(f"/api/projects/{pid}", headers=h).status_code == 404
    assert c.get(f"/api/media/projects/{pid}/cover").status_code == 404
    assert c.get(f"/api/jobs?project_id={pid}").json() == []
    assert c.get(f"/api/projects/{pid}/textai").status_code == 404

    # Teilen: alle sehen und bearbeiten es, verwalten dürfen nur Eigentümer und Administration
    shared = ic.patch(f"/api/projects/{pid}", json={"visibility": "shared"}, headers=ih).json()
    assert shared["visibility"] == "shared"
    other = _name("tom")
    create_user(c, h, other)
    tc, th = user_client(app, other)
    seen = tc.get(f"/api/projects/{pid}").json()
    assert seen["is_owner"] is False and seen["can_manage"] is False
    assert tc.patch(f"/api/roles/{role['id']}", json={"name": "Erzählerin"}, headers=th).status_code == 200
    assert tc.patch(f"/api/projects/{pid}", json={"title": "Gemeinsam"}, headers=th).status_code == 200
    assert tc.patch(f"/api/projects/{pid}", json={"visibility": "private"}, headers=th).status_code == 403
    assert tc.delete(f"/api/projects/{pid}", headers=th).status_code == 403
    pol = tc.put(f"/api/projects/{pid}/textai/policy", json={"data_scope": "summaries"}, headers=th)
    assert pol.status_code == 403
    # Administration verwaltet geteilte Projekte, kann sie aber nicht fremd-privat stellen
    assert c.get(f"/api/projects/{pid}").json()["can_manage"] is True
    assert c.patch(f"/api/projects/{pid}", json={"visibility": "private"}, headers=h).status_code == 403

    # Wieder privat → sofort weg für die anderen
    assert ic.patch(f"/api/projects/{pid}", json={"visibility": "private"}, headers=ih).status_code == 200
    assert tc.get(f"/api/projects/{pid}").status_code == 404
    assert tc.patch(f"/api/roles/{role['id']}", json={"name": "Y"}, headers=th).status_code == 404


def test_disable_ends_sessions_and_blocks_login(app: Any, authed: tuple[Any, dict[str, str]]) -> None:
    c, h = authed
    name = _name("max")
    u = create_user(c, h, name)
    mc, _mh = user_client(app, name)
    assert mc.get("/api/projects").status_code == 200
    r = c.patch(f"/api/users/{u['id']}", json={"disabled": True}, headers=h)
    assert r.status_code == 200 and r.json()["disabled"] is True
    assert mc.get("/api/projects").status_code == 401
    login = mc.post("/api/auth/login", json={"username": name, "password": "eigenes-passwort-456"})
    assert login.status_code == 403 and "gesperrt" in login.json()["message"]
    # Entsperren und Passwort zurücksetzen → neues Passwort muss gewechselt werden
    c.patch(f"/api/users/{u['id']}", json={"disabled": False}, headers=h)
    r = c.post(f"/api/users/{u['id']}/password", json={"password": "zurueckgesetzt-99"}, headers=h)
    assert r.status_code == 200 and r.json()["must_change_password"] is True
    login = mc.post("/api/auth/login", json={"username": name, "password": "zurueckgesetzt-99"})
    assert login.status_code == 200 and login.json()["must_change_password"] is True


def test_admin_rules_and_delete_with_transfer(app: Any, authed: tuple[Any, dict[str, str]]) -> None:
    c, h = authed
    me = c.get("/api/auth/me").json()
    assert me["is_admin"] is True
    # Eigenes Konto: nicht herabstufen, sperren oder löschen
    assert c.patch(f"/api/users/{me['id']}", json={"is_admin": False}, headers=h).status_code == 409
    assert c.patch(f"/api/users/{me['id']}", json={"disabled": True}, headers=h).status_code == 409
    assert c.delete(f"/api/users/{me['id']}", headers=h).status_code == 409
    # Doppelte Namen (ohne Groß-/Kleinschreibung)
    name = _name("Lena")
    create_user(c, h, name)
    dup = c.post("/api/users", json={"username": name.lower(), "password": USER_PASSWORD}, headers=h)
    assert dup.status_code == 409
    # Projekte gehen beim Löschen an ein anderes Konto – privat bleibt privat
    lena = next(u for u in c.get("/api/users").json() if u["username"] == name)
    lc, lh = user_client(app, name)
    pid = lc.post("/api/projects", json={"title": "Lenas Buch"}, headers=lh).json()["id"]
    assert c.delete(f"/api/users/{lena['id']}", headers=h).status_code == 409
    r = c.delete(f"/api/users/{lena['id']}?transfer_to={me['id']}", headers=h)
    assert r.status_code == 200 and r.json()["projects_transferred"] == 1
    moved = c.get(f"/api/projects/{pid}").json()
    assert moved["owner"]["id"] == me["id"] and moved["visibility"] == "private"
    assert lc.get("/api/projects").status_code == 401
    # Zweites Administrationskonto: Rollen lassen sich wechseln, solange eines aktiv bleibt
    adm = create_user(c, h, _name("zweit"), is_admin=True)
    assert adm["is_admin"] and adm["allow_external_ai"]
    r = c.patch(f"/api/users/{adm['id']}", json={"is_admin": False}, headers=h)
    assert r.status_code == 200 and r.json()["is_admin"] is False


def test_live_events_only_for_visible_projects(app: Any, authed: tuple[Any, dict[str, str]]) -> None:
    from hoerwerk.api.routes_jobs import _stream_access
    from hoerwerk.db import session_scope
    from hoerwerk.models import AuthSession, User

    c, h = authed
    name = _name("sse")
    create_user(c, h, name)
    sc, sh = user_client(app, name)
    own = sc.post("/api/projects", json={"title": "Eigen"}, headers=sh).json()["id"]
    hidden = c.post("/api/projects", json={"title": "Admin privat"}, headers=h).json()["id"]
    with session_scope() as db:
        from sqlalchemy import select

        uid = db.scalar(select(User.id).where(User.username == name))
        sid = db.scalar(select(AuthSession.id).where(AuthSession.user_id == uid))
    assert uid and sid
    allowed = _stream_access(uid, sid)
    assert allowed is not None and own in allowed and hidden not in allowed
    # Gesperrt → Strom endet
    c.patch(f"/api/users/{uid}", json={"disabled": True}, headers=h)
    assert _stream_access(uid, sid) is None
