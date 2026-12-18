#!/usr/bin/env python3
"""Vollständiger API-Durchlauf gegen einen laufenden Stack im TESTMODUS.

Prüft den ganzen Datenfluss bis zum abspielbaren Export: Upload (fortsetzbar), Analyse, Transkription,
Korrektur, Sprecher, Rollen (Ollama-Schnittstelle), Stimmen inkl. Einwilligung/Widerruf, Skript,
Freigabe, Vorschau, Produktion, Exportprüfung, Range-Anfragen, Cache-Wiederverwendung, Satzkorrektur.

Aufruf:
  E2E_BASE_URL=http://127.0.0.1:8000 E2E_PASSWORD=... E2E_AUDIO_DIR=testdata/generated \
      python tests/e2e/api_flow.py
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import httpx

BASE = os.environ.get("E2E_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
USER = os.environ.get("E2E_USER", "admin")
PASSWORD = os.environ.get("E2E_PASSWORD", "")
AUDIO = Path(os.environ.get("E2E_AUDIO_DIR", "testdata/generated"))
TIMEOUT = float(os.environ.get("E2E_JOB_TIMEOUT", "600"))
REPORT: dict[str, Any] = {"checks": []}


def ok(name: str, cond: bool, detail: Any = "") -> None:
    REPORT["checks"].append({"check": name, "ok": bool(cond)})
    mark = "✔" if cond else "✘"
    print(f"{mark} {name}" + (f" – {detail}" if detail and not cond else ""), flush=True)
    if not cond:
        raise SystemExit(f"Prüfung fehlgeschlagen: {name}: {detail}")


class Api:
    def __init__(self, client: httpx.Client | None = None) -> None:
        # Wie ein Browser: Origin mit Schema, Host und Port (prüft die Herkunftsprüfung hinter nginx)
        self.c = client or httpx.Client(base_url=BASE, timeout=120, trust_env=False, headers={"Origin": BASE})
        self.csrf = ""

    def login(self) -> None:
        r = self.c.post("/api/auth/login", json={"username": USER, "password": PASSWORD})
        ok("Anmeldung", r.status_code == 200, r.text)
        self.csrf = self.c.cookies.get("hoerwerk_csrf") or ""

    def req(self, method: str, url: str, expect: int | tuple[int, ...] = 200, **kw: Any) -> Any:
        headers = kw.pop("headers", {})
        if method in ("POST", "PUT", "PATCH", "DELETE"):
            headers["X-CSRF-Token"] = self.csrf
        r = self.c.request(method, url, headers=headers, **kw)
        exp = expect if isinstance(expect, tuple) else (expect,)
        if r.status_code not in exp:
            raise SystemExit(f"{method} {url} → {r.status_code} (erwartet {exp}): {r.text[:500]}")
        ct = r.headers.get("content-type", "")
        return r.json() if ct.startswith("application/json") else r

    def get(self, url: str, **kw: Any) -> Any:
        return self.req("GET", url, **kw)

    def post(self, url: str, json_body: Any = None, **kw: Any) -> Any:
        return self.req("POST", url, json=json_body, **kw)

    def wait(self, job: dict[str, Any], name: str, expect: str = "succeeded") -> dict[str, Any]:
        t0 = time.monotonic()
        while True:
            j = self.get(f"/api/jobs/{job['id']}")
            if j["status"] in ("succeeded", "failed", "cancelled"):
                break
            if time.monotonic() - t0 > TIMEOUT:
                raise SystemExit(f"Zeitüberschreitung bei {name}: {j['progress']}")
            time.sleep(0.5)
        ok(
            f"Auftrag {name}: {expect}",
            j["status"] == expect,
            f"{j['status']}: {j.get('error')} {j.get('error_hint')}",
        )
        return j

    def wait_all(self, project_id: str, kinds: set[str] | None = None) -> None:
        t0 = time.monotonic()
        while True:
            active = [
                j
                for j in self.get(f"/api/jobs?project_id={project_id}&active=true")
                if kinds is None or j["kind"] in kinds
            ]
            if not active:
                return
            if time.monotonic() - t0 > TIMEOUT:
                raise SystemExit(f"Zeitüberschreitung: {[a['kind'] for a in active]}")
            time.sleep(0.5)


def upload(api: Api, pid: str, path: Path, chunk: int = 256 * 1024) -> dict[str, Any]:
    size = path.stat().st_size
    up = api.post(f"/api/projects/{pid}/uploads", {"filename": path.name, "size": size})
    data = path.read_bytes()
    off = 0
    first = True
    while off < size:
        piece = data[off : off + chunk]
        api.req(
            "PATCH",
            f"/api/uploads/{up['id']}",
            content=piece,
            headers={"Upload-Offset": str(off), "Content-Type": "application/offset+octet-stream"},
        )
        if first:
            # Wiederaufnahme simulieren: Server liefert verbindlichen Stand
            st = api.get(f"/api/uploads/{up['id']}")
            ok("Upload-Fortsetzung kennt Offset", st["offset"] == len(piece), st)
            # falscher Offset wird abgelehnt
            api.req(
                "PATCH",
                f"/api/uploads/{up['id']}",
                expect=409,
                content=b"x",
                headers={"Upload-Offset": "0", "Content-Type": "application/offset+octet-stream"},
            )
            first = False
        off += len(piece)
    return api.post(f"/api/uploads/{up['id']}/complete")


def ffprobe(path: Path) -> dict[str, Any]:
    out = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            "-show_chapters",
            str(path),
        ],
        capture_output=True,
        check=True,
    )
    return json.loads(out.stdout)


def check_sse(api: Api) -> None:
    """Live-Ereignisse kommen ungepuffert an (z. B. durch den Reverse-Proxy): ``hello`` binnen Sekunden."""
    t0 = time.monotonic()
    seen = False
    with api.c.stream("GET", "/api/events", timeout=httpx.Timeout(15.0)) as r:
        ok(
            "SSE: Content-Type text/event-stream",
            r.headers.get("content-type", "").startswith("text/event-stream"),
        )
        for line in r.iter_lines():
            if line.startswith("event: hello"):
                seen = True
                break
            if time.monotonic() - t0 > 10:
                break
    ok("SSE: erstes Ereignis ungepuffert empfangen", seen and time.monotonic() - t0 < 10)


def main() -> None:
    if not PASSWORD:
        sys.exit("E2E_PASSWORD setzen")
    api = Api()
    run(api)
    if os.environ.get("E2E_CHECK_SSE"):
        check_sse(api)


def run(api: Api) -> None:
    status = api.get("/api/public-status")
    ok("Stack läuft im Testmodus", status.get("test_mode") is True, status)
    r = api.c.get("/api/projects")
    ok("Ohne Anmeldung gesperrt", r.status_code == 401)
    api.login()
    r = api.c.post("/api/projects", json={"title": "x"})
    ok("Schreiben ohne CSRF-Token abgelehnt", r.status_code == 403)
    r = api.c.post(
        "/api/projects",
        json={"title": "x"},
        headers={"X-CSRF-Token": api.csrf, "Origin": "https://angreifer.example"},
    )
    ok("Schreiben von fremder Herkunft abgelehnt", r.status_code == 403)

    p = api.post("/api/projects", {"title": "Sandvik – Fortsetzung", "description": "E2E"})
    pid = p["id"]

    # ---- Schritt 1 -------------------------------------------------------------------------
    a = upload(api, pid, AUDIO / "buch-a-leuchtturm.m4b")
    b = upload(api, pid, AUDIO / "buch-b-nebel.mp3")
    dup = upload(api, pid, AUDIO / "buch-b-nebel.mp3")
    ok("Duplikat erkannt", dup.get("duplicate_of_id") == b["id"], dup)
    api.req("DELETE", f"/api/sources/{dup['id']}")
    bad = Path(tempfile.mkdtemp()) / "kaputt.mp3"
    bad.write_bytes(b"<html>keine Audiodatei</html>" * 50)
    up = api.post(f"/api/projects/{pid}/uploads", {"filename": bad.name, "size": bad.stat().st_size})
    api.req(
        "PATCH",
        f"/api/uploads/{up['id']}",
        content=bad.read_bytes(),
        headers={"Upload-Offset": "0", "Content-Type": "application/offset+octet-stream"},
    )
    api.req("POST", f"/api/uploads/{up['id']}/complete", expect=(400, 415, 422))
    ok("Ungültige Datei abgelehnt", True)
    api.wait_all(pid, {"analyze_source"})
    src_resp = api.get(f"/api/projects/{pid}/sources")
    sources = src_resp["sources"]
    ok("Zwei Quellen analysiert", len(sources) == 2 and all(s["status"] == "ready" for s in sources), sources)
    sa = next(s for s in sources if s["id"] == a["id"])
    ok("Kapitel aus M4B übernommen", len(sa["chapters"]) == 2, sa["chapters"])
    peaks = api.get(f"/api/sources/{a['id']}/peaks")
    ok("Wellenform vorberechnet", len(peaks.get("peaks", [])) > 100)
    rng = api.c.get(f"/api/media/sources/{a['id']}/original", headers={"Range": "bytes=100-199"})
    ok("Range-Anfrage (206)", rng.status_code == 206 and len(rng.content) == 100, rng.status_code)
    r = api.c.post(f"/api/projects/{pid}/transcribe", json={}, headers={"X-CSRF-Token": api.csrf})
    ok("Transkription ohne Rechtebestätigung gesperrt", r.status_code in (400, 403, 409), r.text)
    ok("Rechtetext wird angezeigt", "Rechte" in src_resp["rights_statement"])
    for s in sources:
        api.post(
            f"/api/sources/{s['id']}/rights", {"confirmed": True, "statement": src_resp["rights_statement"]}
        )

    # ---- Schritt 2 -------------------------------------------------------------------------
    for job in api.post(f"/api/projects/{pid}/transcribe", {}):
        api.wait(job, "Transkription")
    tr = api.get(f"/api/sources/{a['id']}/transcript")
    segs = tr["segments"]
    ok("Transkript mit Segmenten", len(segs) >= 5, len(segs))
    text_all = " ".join(s["text"] for s in segs)
    ok("Nahtstellen ohne doppelte Wörter", "Leuchtturm noch im Nebel" in text_all, text_all[:200])
    ok("Unsichere Wörter markiert", any(s["uncertain"] for s in segs))
    seg = segs[0]
    api.req(
        "PATCH", f"/api/segments/{seg['id']}", json={"text": seg["text"].replace("windigen", "stürmischen")}
    )
    api.post(f"/api/segments/{seg['id']}/split", {"char_offset": 20})
    api.post(f"/api/sources/{a['id']}/transcript/undo")
    tr2 = api.get(f"/api/sources/{a['id']}/transcript")
    ok("Rückgängig stellt Segmentanzahl wieder her", len(tr2["segments"]) == len(segs))
    ok("Korrektur gespeichert", "stürmischen" in tr2["segments"][0]["text"])
    srt = api.get(f"/api/sources/{a['id']}/transcript/export?format=srt")
    ok("SRT-Export", "-->" in srt.text)
    found = api.get(f"/api/projects/{pid}/search?q=Logbuch")
    ok("Suche findet Treffer", len(found) >= 1)
    for s in sources:
        api.post(f"/api/sources/{s['id']}/transcript/approve")

    # ---- Schritt 3 -------------------------------------------------------------------------
    api.wait(api.post(f"/api/projects/{pid}/diarize"), "Sprecheranalyse")
    sp = api.get(f"/api/projects/{pid}/speakers")
    speakers = sp["speakers"]
    ok("Sprecher erkannt (≥3 über beide Bücher)", len(speakers) >= 3, [s["label"] for s in speakers])
    ok("Hörproben ausgewählt", all(len(s["clips"]) >= 1 for s in speakers if s["speech_seconds"] > 8))
    ok("Buchübergreifender Abgleich vorgeschlagen", len(sp.get("matches", [])) >= 1, sp.get("matches"))
    if sp.get("matches"):
        api.post(f"/api/speaker-matches/{sp['matches'][0]['id']}/accept")
    # Text-KI: Standard nach Installation/Update ist „Nur lokal“; externe Ziele werden dann nie kontaktiert
    ti = api.get("/api/textai")
    ok("Text-KI-Betriebsart „Nur lokal“", ti["mode"] == "local", ti["mode"])
    plan = api.post(
        f"/api/projects/{pid}/textai/plan?store_plan=false", {"job_kind": "suggest_roles", "params": {}}
    )
    st = plan["subtasks"][0]
    ok(
        "Rollenvorschlag lokal, ohne Freigabe, ohne API-Gebühr",
        st["locality"] == "local"
        and not st["consent_required"]
        and st["estimate"]["cost"]["basis"] == "lokal",
        st,
    )
    cloud = api.post("/api/textai/profiles", {"name": "Cloud im lokalen Modus", "kind": "openai"})
    r = api.c.post(f"/api/textai/profiles/{cloud['id']}/test", headers={"X-CSRF-Token": api.csrf})
    ok("Im Modus „Nur lokal“ kein Kontakt zu externen Anbietern", r.status_code == 409, r.text)
    api.req("DELETE", f"/api/textai/profiles/{cloud['id']}")
    job = api.wait(api.post(f"/api/projects/{pid}/roles/suggest"), "Rollennamen (Ollama)")
    used = [t.get("used") for t in (job.get("result") or {}).get("textai", [])]
    ok(
        "Auftrag nennt das tatsächlich verwendete lokale Ziel",
        any(u and u["locality"] == "local" for u in used),
        used,
    )
    sp = api.get(f"/api/projects/{pid}/speakers")
    roles = sp["roles"]
    names = {r["name"] for r in roles}
    ok(
        "Rollenvorschläge mit Belegen",
        {"Erzähler", "Lena"} <= names and all(r.get("evidence") is not None for r in roles),
        names,
    )
    for r in roles:
        api.req("PATCH", f"/api/roles/{r['id']}", json={"confirmed": True})
    api.post(f"/api/projects/{pid}/speakers/confirm")

    # ---- Schritt 4 -------------------------------------------------------------------------
    by_name = {r["name"]: r for r in roles}
    narrator = by_name["Erzähler"]
    nar_speaker = narrator["speaker_ids"][0]
    clip = next(s for s in sp["speakers"] if s["id"] == nar_speaker)["clips"][0]
    v_ref = api.post(
        f"/api/projects/{pid}/voices",
        {"name": "Erzähler (Referenz)", "kind": "reference", "role_id": narrator["id"]},
    )
    r = api.c.post(
        f"/api/voices/{v_ref['id']}/versions",
        json={"clip_id": clip["id"]},
        headers={"X-CSRF-Token": api.csrf},
    )
    ok("Referenzstimme ohne Einwilligung abgelehnt", r.status_code == 403, r.text)
    consent_statement = api.get(f"/api/projects/{pid}/voices")["consent_statement"]
    r = api.c.post(
        f"/api/voices/{v_ref['id']}/consent",
        json={"statement": "Passt schon.", "scope": "x"},
        headers={"X-CSRF-Token": api.csrf},
    )
    ok("Einwilligung nur mit exaktem Text", r.status_code in (400, 422), r.text)
    api.post(
        f"/api/voices/{v_ref['id']}/consent",
        {"statement": consent_statement, "scope": "Nur dieses Projekt", "speaker_id": nar_speaker},
    )
    vv = {"id": api.post(f"/api/voices/{v_ref['id']}/versions", {"clip_id": clip["id"]})["version_id"]}
    api.post(f"/api/voice-versions/{vv['id']}/confirm")
    t = api.wait(
        api.post(f"/api/voice-versions/{vv['id']}/test", {"text": "Ein kurzer Testsatz."}), "Testsatz"
    )
    au = api.c.get(f"/api/media/jobs/{t['id']}/result")
    ok("Testsatz abspielbar", au.status_code == 200 and au.content[:4] == b"RIFF")

    lena = by_name["Lena"]
    v_des = api.post(
        f"/api/projects/{pid}/voices", {"name": "Lena (neu)", "kind": "design", "role_id": lena["id"]}
    )
    d = api.wait(
        api.post(
            f"/api/voices/{v_des['id']}/design",
            {"instruct": "Junge Frau, warm, klar", "text": "Hallo, ich bin Lena.", "count": 2},
        ),
        "Stimmdesign",
    )
    cands = d["result"]["candidates"]
    ok("Mehrere Designvarianten", len(cands) == 2)
    sel = api.post(f"/api/voices/{v_des['id']}/candidates/{cands[1]}/select")
    dv = next(x for x in sel["voice"]["versions"] if x["id"] == sel["version_id"])
    ok(
        "Design wird als Referenz mit exaktem Text übernommen",
        dv.get("ref_text") == "Hallo, ich bin Lena.",
        dv,
    )
    api.post(f"/api/voice-versions/{dv['id']}/confirm")

    others = [r for r in roles if r["name"] not in ("Erzähler", "Lena")]
    for r_ in others:
        v_std = api.post(
            f"/api/projects/{pid}/voices",
            {"name": f"{r_['name']} (Standard)", "kind": "standard", "role_id": r_["id"]},
        )
        sv = api.post(f"/api/voices/{v_std['id']}/versions", {"standard_voice": "de_DE-thorsten-medium"})
        api.post(f"/api/voice-versions/{sv['version_id']}/confirm")
    # Widerruf sperrt Synthese, erneute Einwilligung erlaubt sie wieder
    api.post(f"/api/voices/{v_ref['id']}/consent/revoke")
    r = api.c.post(
        f"/api/voice-versions/{vv['id']}/test", json={"text": "Gesperrt?"}, headers={"X-CSRF-Token": api.csrf}
    )
    ok("Widerruf sperrt Synthese", r.status_code == 403, r.text)
    renewed = api.post(
        f"/api/voices/{v_ref['id']}/consent",
        {"statement": consent_statement, "scope": "Nur dieses Projekt", "speaker_id": nar_speaker},
    )
    ok("Erneute Berechtigung erzeugt neue Version", bool(renewed.get("renewed_version_id")), renewed)
    r = api.c.post(
        f"/api/voice-versions/{vv['id']}/test", json={"text": "Alt?"}, headers={"X-CSRF-Token": api.csrf}
    )
    ok("Alte Version bleibt an widerrufene Berechtigung gebunden", r.status_code == 403)
    api.wait(
        api.post(f"/api/voice-versions/{renewed['renewed_version_id']}/test", {"text": "Wieder erlaubt."}),
        "Testsatz nach erneuter Berechtigung",
    )
    api.post(f"/api/projects/{pid}/voices/adopt")

    # ---- Schritt 5 -------------------------------------------------------------------------
    api.wait(api.post(f"/api/projects/{pid}/bible/generate"), "Serienbibel")
    bible = api.get(f"/api/projects/{pid}/bible")
    ok("Serienbibel erstellt", bool(bible["content"]) and bible["content"].get("characters"))
    ver = api.post(
        f"/api/projects/{pid}/script/versions",
        {
            "mode": "template",
            "title": "Das Licht von Sandvik",
            "settings": {
                "plot": "Lena findet heraus, warum das Licht erlischt.",
                "chapters": 2,
                "target_minutes": 2,
                "tone": "ruhig",
                "audience": "Erwachsene",
                "perspective": "Erzähler",
            },
        },
    )
    vid = ver["id"]
    api.wait(api.post(f"/api/script-versions/{vid}/outline"), "Handlungsplan")
    api.wait(api.post(f"/api/script-versions/{vid}/scenes"), "Szenen")
    v = api.get(f"/api/script-versions/{vid}")
    ok(
        "Skript mit 2 Kapiteln und Blöcken",
        len(v["chapters"]) == 2 and len(v["blocks"]) >= 8,
        (len(v["chapters"]), len(v["blocks"])),
    )
    ok("Keine Regie im gesprochenen Text", all("[" not in bl["text"] for bl in v["blocks"]))
    ok(
        "Laufzeitschätzung und Besetzung",
        v["stats"]["seconds"] > 0 and not v["stats"]["missing_casting"],
        v["stats"],
    )
    blk = v["blocks"][1]
    api.req(
        "PATCH",
        f"/api/blocks/{blk['id']}",
        json={"text": "Siehst du das Licht dort oben?", "direction": "leise"},
    )
    scene_id = blk["scene_id"]
    api.wait(
        api.post(f"/api/script-versions/{vid}/scenes/{scene_id}/rewrite", {"instruction": "spannender"}),
        "Szene neu schreiben",
    )
    v = api.get(f"/api/script-versions/{vid}")
    ok("Manuelle Änderung geschützt", any(b["text"] == "Siehst du das Licht dort oben?" for b in v["blocks"]))
    order = [b["scene_id"] for b in sorted(v["blocks"], key=lambda b: (b["chapter_id"], b["position"]))]
    idx = [i for i, sid in enumerate(order) if sid == scene_id]
    ok("Neu geschriebene Szene bleibt zusammenhängend", idx == list(range(idx[0], idx[-1] + 1)), order)
    ok("Freigabeprüfung ohne Befund", v.get("approval_problems") == [], v.get("approval_problems"))
    # Projektgrenzen: unbekannte Rolle wird abgelehnt
    api.req(
        "PATCH", f"/api/blocks/{blk['id']}", expect=(400, 404, 409, 422), json={"role_id": "gibt-es-nicht"}
    )
    # Regie in Klammern sperrt die Freigabe – serverseitig, nicht nur in der Oberfläche
    probe = v["blocks"][2]
    api.req("PATCH", f"/api/blocks/{probe['id']}", json={"text": "Komm her [flüstert] schnell."})
    v = api.get(f"/api/script-versions/{vid}")
    ok(
        "Freigabeprüfung meldet Klammerregie",
        any(pr["reason"] == "bracket_direction" for pr in v.get("approval_problems", [])),
        v.get("approval_problems"),
    )
    blocked = api.req("POST", f"/api/script-versions/{vid}/approve", expect=(400, 409), json={})
    ok("Freigabe mit Klammerregie abgelehnt", "Klammerregie" in str(blocked), blocked)
    api.req("PATCH", f"/api/blocks/{probe['id']}", json={"text": probe["text"]})
    r = api.c.post(
        f"/api/projects/{pid}/production/start",
        json={"version_id": vid, "confirm": True},
        headers={"X-CSRF-Token": api.csrf},
    )
    ok("Produktion ohne Freigabe abgelehnt", r.status_code == 403, r.text)
    api.post(f"/api/script-versions/{vid}/approve")

    # ---- Schritt 6 -------------------------------------------------------------------------
    plan = api.get(f"/api/projects/{pid}/production/plan")
    if not plan["estimate"]["basis"]:  # frische Installation: noch nie gemessen
        ok(
            "Plan ohne Benchmark: Laufzeit unbekannt",
            plan["estimate"]["compute_seconds"] is None,
            plan["estimate"],
        )
    api.wait(api.post(f"/api/projects/{pid}/production/benchmark"), "Probesynthese")
    plan = api.get(f"/api/projects/{pid}/production/plan")
    ok(
        "Plan mit gemessener Schätzung",
        plan["estimate"]["compute_seconds"] is not None and plan["ready"],
        plan,
    )
    pv = api.wait(api.post(f"/api/projects/{pid}/production/preview", {"version_id": vid}), "Vorschau")
    ok("Vorschau erzeugt", bool(pv["result"].get("production_id")))
    st = api.post(f"/api/projects/{pid}/production/start", {"version_id": vid, "confirm": True})
    prod_id = st["production_id"]
    api.wait(st["job"], "Produktion")
    det = api.get(f"/api/productions/{prod_id}")
    kinds = sorted({e["kind"] for e in det["exports"]})
    ok("Exporte M4B/MP3/WAV", {"m4b", "mp3_full", "mp3_chapter", "wav_master"} <= set(kinds), kinds)
    tmp = Path(tempfile.mkdtemp())
    m4b = next(e for e in det["exports"] if e["kind"] == "m4b")
    data = api.c.get(m4b["download"]).content
    (tmp / "out.m4b").write_bytes(data)
    info = ffprobe(tmp / "out.m4b")
    ok("M4B mit 2 Kapitelmarken", len(info.get("chapters", [])) == 2, info.get("chapters"))
    tags = {k.lower(): v for k, v in info["format"].get("tags", {}).items()}
    ok(
        "Synthetische Sprache in Metadaten markiert",
        "synthetisch" in json.dumps(tags, ensure_ascii=False).lower()
        or "ki-generiert" in json.dumps(tags, ensure_ascii=False).lower(),
        tags,
    )
    ok(
        "Testmodus in Metadaten gekennzeichnet",
        "testmodus" in json.dumps(tags, ensure_ascii=False).lower(),
        tags,
    )
    ok("Abspielbare Dauer", float(info["format"]["duration"]) > 5)

    # Satzkorrektur: nur ein Satz neu, Cache für den Rest
    key = det["chapters"][0]["blocks"][0]["sentences"][0]["key"]
    rr = api.wait(api.post(f"/api/renders/{key}/rerender"), "Satz neu vertonen")
    api.req("PUT", f"/api/renders/{key}/choice", json={"variant": rr["result"]["variant"]})
    upd = api.wait(api.post(f"/api/productions/{prod_id}/update"), "Produktion aktualisieren")
    ok(
        "Satzkorrektur: keine Neusynthese, nur betroffenes Kapitel neu gemischt",
        upd["result"].get("rendered") == 0 and upd["result"].get("chapters_remixed") == 1,
        upd["result"],
    )
    det2 = api.get(f"/api/productions/{prod_id}")
    ok(
        "Neue Variante gewählt",
        det2["chapters"][0]["blocks"][0]["sentences"][0]["selected_variant"] == rr["result"]["variant"],
    )

    # Pausenänderung in neuer Version: alle Sätze aus dem Cache, nur Mischung
    fork = api.post(f"/api/script-versions/{vid}/fork")
    fb = fork["blocks"][0]
    api.req("PATCH", f"/api/blocks/{fb['id']}", json={"pause_ms": fb["pause_ms"] + 900})
    api.post(f"/api/script-versions/{fork['id']}/approve")
    st2 = api.post(f"/api/projects/{pid}/production/start", {"version_id": fork["id"], "confirm": True})
    res2 = api.wait(st2["job"], "Produktion nach Pausenänderung")["result"]
    ok("Pausenänderung: nur neu gemischt, keine Synthese", res2.get("rendered") == 0, res2)
    old = api.get(f"/api/productions/{prod_id}")
    ok("Ältere Produktion als veraltet markiert", bool(old["stale_reasons"]), old["stale_reasons"])

    # Wiederaufnahme nach Worker-Neustart (nur wenn ein Neustart-Befehl übergeben wurde)
    restart_cmd = os.environ.get("E2E_RESTART_CMD")
    if restart_cmd:
        fork2 = api.post(f"/api/script-versions/{fork['id']}/fork")
        b0 = fork2["blocks"][0]
        api.req(
            "PATCH",
            f"/api/blocks/{b0['id']}",
            json={"text": b0["text"] + " Neu geschrieben für den Neustarttest."},
        )
        for bl in fork2["blocks"][1:6]:
            api.req("PATCH", f"/api/blocks/{bl['id']}", json={"text": bl["text"] + " Und noch ein Satz."})
        api.post(f"/api/script-versions/{fork2['id']}/approve")
        st3 = api.post(f"/api/projects/{pid}/production/start", {"version_id": fork2["id"], "confirm": True})
        t0 = time.monotonic()
        while True:
            j = api.get(f"/api/jobs/{st3['job']['id']}")
            if j["status"] == "running" and (j["progress"].get("done") or 0) >= 2:
                break
            if time.monotonic() - t0 > TIMEOUT or j["status"] in ("succeeded", "failed"):
                raise SystemExit(f"Neustarttest: Auftrag nicht im erwarteten Zustand: {j['status']}")
            time.sleep(0.3)
        subprocess.run(restart_cmd, shell=True, check=True)  # noqa: S602 – Testbefehl aus CI
        res3 = api.wait(st3["job"], "Produktion nach Worker-Neustart")
        ok(
            "Fortsetzung nach Neustart nutzt Checkpoints",
            res3["attempts"] >= 2 and res3["result"].get("rendered", 99) < 6 + 5,
            res3["result"],
        )

    # Löschen inkl. abgeleiteter Dateien
    api.req("DELETE", f"/api/projects/{pid}")
    r = api.c.get(f"/api/projects/{pid}")
    ok("Projekt gelöscht", r.status_code == 404)
    print(f"\nAlle {len(REPORT['checks'])} Prüfungen bestanden.")


if __name__ == "__main__":
    main()
