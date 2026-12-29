#!/usr/bin/env python3
"""Vollständiger API-Durchlauf gegen einen laufenden Stack im TESTMODUS.

Prüft den ganzen Datenfluss bis zum abspielbaren Export: Upload (fortsetzbar), Analyse, Transkription,
Korrektur, Sprecher, Rollen (Ollama-Schnittstelle), Stimmen inkl. Einwilligung/Widerruf, Skript,
Freigabe, Vorschau, Produktion, Exportprüfung, Range-Anfragen, Cache-Wiederverwendung, Satzkorrektur
zusätzliche Audioressourcen (samplegenauer Nachweis im Master) sowie das Hörspiel-Soundstudio (KI-Vertonung, Freigaben, Mock-Freesound/Openverse mit Ausweichen,
Mehrspur-Mischung mit echtem FFmpeg, Credits/Lizenzen).

Optional für Anbieter-Statistiken (nur Testserver): ``E2E_SOUND_FAKE_URL`` (direkt erreichbar) oder
``E2E_SOUND_STATS_CMD`` (Befehl, der ``/_stats`` des Testservers als JSON ausgibt).

Aufruf:
  E2E_BASE_URL=http://127.0.0.1:8000 E2E_PASSWORD=... E2E_AUDIO_DIR=testdata/generated \
      python tests/e2e/api_flow.py
"""

from __future__ import annotations

import io
import json
import math
import os
import random
import struct
import subprocess
import sys
import tempfile
import time
import wave
from collections import Counter
from pathlib import Path
from typing import Any
from urllib.parse import quote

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
    api.req("POST", f"/api/projects/{pid}/diarize", json={"expected_speakers": -1}, expect=422)
    api.req("POST", f"/api/projects/{pid}/diarize", json={"preset": "unbekannt"}, expect=422)
    j = api.wait(
        api.post(f"/api/projects/{pid}/diarize", {"expected_speakers": 1}), "Sprecheranalyse (1 erwartet)"
    )
    sp = api.get(f"/api/projects/{pid}/speakers")
    per_source = Counter(s["source_id"] for s in sp["speakers"])
    ok(
        "Erwartete Sprecherzahl legt nichts zwangsweise zusammen",
        len(per_source) == 2 and max(per_source.values()) >= 2,
        per_source,
    )
    ok(
        "Abweichung von der erwarteten Sprecherzahl wird gemeldet",
        any(s["hint"] and "1 erwartet" in s["hint"] for s in sp["sources"]),
        sp["sources"],
    )
    before = {s["id"] for s in sp["speakers"]}
    pre = api.post(f"/api/projects/{pid}/diarize/preview", {})
    ok("Vorschau vor erneuter Analyse", pre["recomputed_segments"] > 0 and len(pre["sources"]) == 2, pre)
    api.wait(
        api.post(f"/api/projects/{pid}/diarize?force=true", {"expected_speakers": 0, "max_speakers": 1}),
        "Sprecheranalyse (erneut, alte Höchstzahl wirkungslos)",
    )
    sp = api.get(f"/api/projects/{pid}/speakers")
    speakers = sp["speakers"]
    ok("Erneute Analyse behält Sprecheridentitäten", {s["id"] for s in speakers} == before)
    ok("Sprecher erkannt (≥3 über beide Bücher)", len(speakers) >= 3, [s["label"] for s in speakers])
    line = api.get(f"/api/sources/{a['id']}/speaker-timeline")
    ok("Zeitleiste mit Passagen und Abschnitten", bool(line["turns"]) and bool(line["segments"]))
    ok("Hörproben ausgewählt", all(len(s["clips"]) >= 1 for s in speakers if s["speech_seconds"] > 8))
    ok("Buchübergreifender Abgleich vorgeschlagen", len(sp.get("matches", [])) >= 1, sp.get("matches"))
    queue = api.get(f"/api/projects/{pid}/speakers/review")
    m = next(x for x in queue["items"] if x["kind"] == "cross")
    cmp = api.post("/api/speakers/compare", {"a": m["speaker_ids"][0], "b": m["speaker_ids"][1]})
    ok("Direkter Vergleich mit Hörbeispielen", all(s["examples"] for s in cmp["sides"]), cmp)
    api.post(f"/api/speaker-matches/{m['match_id']}/accept")
    n = len(api.get(f"/api/projects/{pid}/speakers")["speakers"])
    api.post(f"/api/projects/{pid}/speakers/undo")
    again = api.get(f"/api/projects/{pid}/speakers")
    ok("Zusammenführen rückgängig", len(again["speakers"]) == n + 1 == len(speakers))
    m = next(x for x in again["matches"] if {x["a"], x["b"]} == set(m["speaker_ids"]))
    api.post(f"/api/speaker-matches/{m['id']}/accept")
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
    dl = api.c.get(f"/api/media/jobs/{t['id']}/result?download=1")
    cd = dl.headers.get("content-disposition", "")
    ok(
        "Testsatz herunterladbar (Anhang mit Dateiname, ohne Inhalt in der URL)",
        dl.status_code == 200 and cd.startswith("attachment") and "Testsatz" in cd and ".wav" in cd,
        cd,
    )
    ok(
        "Wiedergabe ohne Download-Schalter bleibt im Player",
        "attachment" not in au.headers.get("content-disposition", ""),
    )

    def reference_voice(role: dict[str, Any]) -> dict[str, Any]:
        """Referenzstimme aus der empfohlenen Hörprobe der Rolle (Einwilligung, Version, Bestätigung)."""
        basis = api.get(f"/api/projects/{pid}/voices")["role_basis"][role["id"]]
        chosen = next(x for x in basis["clips"] if x["id"] == basis["suggested_clip_id"])
        voice = api.post(
            f"/api/projects/{pid}/voices",
            {"name": f"{role['name']} (Referenz)", "kind": "reference", "role_id": role["id"]},
        )
        api.post(
            f"/api/voices/{voice['id']}/consent",
            {
                "statement": consent_statement,
                "scope": "Nur dieses Projekt",
                "speaker_id": chosen["speaker_id"],
            },
        )
        made = api.post(f"/api/voices/{voice['id']}/versions", {"clip_id": chosen["id"]})
        api.post(f"/api/voice-versions/{made['version_id']}/confirm")
        version = next(x for x in made["voice"]["versions"] if x["id"] == made["version_id"])
        return {"origin": version["origin"], "clip": chosen, "basis": version["basis"]}

    lena = by_name["Lena"]
    # Lena hat Hörproben aus Schritt 3: kein Stimmdesign, auch nicht direkt über die API
    r = api.c.post(
        f"/api/projects/{pid}/voices",
        json={"name": "Lena (Design)", "kind": "design", "role_id": lena["id"]},
        headers={"X-CSRF-Token": api.csrf},
    )
    ok(
        "Stimmdesign trotz Hörprobe abgelehnt",
        r.status_code == 409 and r.json().get("code") == "reference_required",
        r.text,
    )
    made = reference_voice(lena)
    ok(
        "Referenzstimme stammt nachvollziehbar aus der Hörprobe der Rolle",
        made["origin"]["clip_id"] == made["clip"]["id"]
        and made["clip"]["speaker_id"] in lena["speaker_ids"]
        and made["basis"]["status"] == "current",
        made,
    )

    # Stimmdesign bleibt für Rollen ohne Hörprobe möglich (Rolle nur für diese Prüfung)
    extra_role = api.post(f"/api/projects/{pid}/roles", {"name": "Fischerin", "kind": "character"})
    v_des = api.post(
        f"/api/projects/{pid}/voices",
        {"name": "Fischerin (neu)", "kind": "design", "role_id": extra_role["id"]},
    )
    d = api.wait(
        api.post(
            f"/api/voices/{v_des['id']}/design",
            {"instruct": "Junge Frau, warm, klar", "text": "Hallo, ich bin die Fischerin.", "count": 2},
        ),
        "Stimmdesign",
    )
    cands = d["result"]["candidates"]
    ok("Mehrere Designvarianten", len(cands) == 2)
    dl = api.c.get(f"/api/media/candidates/{cands[0]}?download=1")
    ok(
        "Stimmvariante herunterladbar",
        dl.status_code == 200 and "Stimmvariante" in dl.headers.get("content-disposition", ""),
        dl.headers.get("content-disposition"),
    )
    sel = api.post(f"/api/voices/{v_des['id']}/candidates/{cands[1]}/select")
    dv = next(x for x in sel["voice"]["versions"] if x["id"] == sel["version_id"])
    ok(
        "Design wird als Referenz mit exaktem Text übernommen",
        dv.get("ref_text") == "Hallo, ich bin die Fischerin.",
        dv,
    )
    api.post(f"/api/voice-versions/{dv['id']}/confirm")
    api.req("DELETE", f"/api/voices/{v_des['id']}")
    api.req("DELETE", f"/api/roles/{extra_role['id']}")

    others = [r for r in roles if r["name"] not in ("Erzähler", "Lena")]
    role_basis = api.get(f"/api/projects/{pid}/voices")["role_basis"]
    for r_ in others:
        if role_basis[r_["id"]]["required"]:
            reference_voice(r_)
            continue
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
    # Besetzungsabgleich: Rollen und Bibel-Figuren in einer Liste, jede Rolle ist besetzt
    cast = api.get(f"/api/projects/{pid}/casting")
    cast_roles = [x for x in cast["persons"] if x["role_id"]]
    ok(
        "Besetzungsabgleich listet alle Rollen",
        {x["name"] for x in cast_roles} == {r["name"] for r in roles}
        and all(x["status"] == "ready" for x in cast_roles),
        cast["summary"],
    )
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
    cast = api.get(f"/api/projects/{pid}/casting")
    ok("Skript ohne offene Besetzung", cast["summary"]["script_missing"] == 0, cast["summary"])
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

    # ---- Zusätzliche Audioressourcen: unverändert eingefügt, unabhängig vom Soundstudio ----------
    extra_resources(api, pid, fork["id"], tmp)

    # ---- Schritt 6 (Hörspiel): Soundstudio -----------------------------------------------------
    radio_play(api, pid)

    # Löschen inkl. abgeleiteter Dateien – erst, wenn kein Auftrag mehr rechnet (die Skriptfreigabe im
    # Soundstudio-Teil startet die automatische Vertonungsplanung; Löschen währenddessen ergäbe 409)
    api.wait_all(pid)
    api.req("DELETE", f"/api/projects/{pid}")
    r = api.c.get(f"/api/projects/{pid}")
    ok("Projekt gelöscht", r.status_code == 404)
    print(f"\nAlle {len(REPORT['checks'])} Prüfungen bestanden.")


def _stereo(seed: int, seconds: float) -> bytes:
    """Unverwechselbare Rauschfolge im Exportformat (44,1 kHz, Stereo, 16 Bit), selbst erzeugt."""
    rng = random.Random(seed)
    frames = b"".join(struct.pack("<h", rng.randint(-8000, 8000)) for _ in range(int(44100 * seconds) * 2))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(44100)
        w.writeframes(frames)
    return buf.getvalue()


def extra_resources(api: Api, pid: str, vid: str, tmp: Path) -> None:
    """Intro, Titelmusik, Trenner und Outro hochladen, platzieren und im fertigen Master nachweisen."""
    sources = len(api.get(f"/api/projects/{pid}/sources")["sources"])
    clips = {}
    for n, kind in enumerate(("theme", "intro", "transition", "outro")):
        data = _stereo(100 + n, 0.5 + n / 10)
        up = api.post(
            f"/api/projects/{pid}/uploads",
            {"filename": f"{kind}.wav", "size": len(data), "purpose": "resource", "resource_type": kind},
        )
        api.req("PATCH", f"/api/uploads/{up['id']}", content=data, headers={"Upload-Offset": "0"})
        res = api.post(f"/api/uploads/{up['id']}/complete")
        clips[kind] = (res["id"], data)
    api.wait_all(pid, {"prepare_resource"})
    lib = api.get(f"/api/projects/{pid}/resources")["resources"]
    ok(
        "Audioressourcen geprüft, Intro vor Titelmusik",
        [r["resource_type"] for r in lib] == ["intro", "theme", "transition", "outro"]
        and all(r["status"] == "ready" for r in lib),
        lib,
    )
    ok("Ressourcen sind keine Quellen", len(api.get(f"/api/projects/{pid}/sources")["sources"]) == sources)
    start = {"version_id": vid, "confirm": True, "without_sound": True}
    api.post(f"/api/projects/{pid}/production/start", start, expect=409)
    ok("Produktion ohne Rechtebestätigung der Ressourcen gesperrt", True)
    for rid, _ in clips.values():
        api.post(f"/api/resources/{rid}/rights", {"confirmed": True})
    st = api.post(f"/api/projects/{pid}/production/start", start)
    res = api.wait(st["job"], "Produktion mit Audioressourcen")["result"]
    ok("Audioressourcen: keine Neusynthese", res.get("rendered") == 0 and res.get("inserts") == 4, res)
    det = api.get(f"/api/productions/{st['production_id']}")
    url = next(e["download"] for e in det["exports"] if e["kind"] == "wav_master")
    (tmp / "master.wav").write_bytes(api.c.get(url).content)
    with wave.open(str(tmp / "master.wav")) as w:
        master = w.readframes(w.getnframes())
    at = {}
    for kind, (rid, data) in clips.items():
        with wave.open(io.BytesIO(data)) as w:
            frames = w.readframes(w.getnframes())
        ok(f"{kind}: genau einmal samplegenau im Master", master.count(frames) == 1, master.count(frames))
        at[kind] = master.index(frames)
        got = api.c.get(f"/api/media/resources/{rid}?download=1").content
        ok(f"{kind}: Original unverändert", got == data)
    ok(
        "Reihenfolge im Master",
        sorted(at, key=lambda k: at[k]) == ["intro", "theme", "transition", "outro"],
        at,
    )
    st = api.post(f"/api/projects/{pid}/production/start", {**start, "without_resources": True})
    api.wait(st["job"], "Produktion ohne Audioressourcen")
    det = api.get(f"/api/productions/{st['production_id']}")
    ok("Ausdrücklich ohne Audioressourcen", det["resources"]["skipped"] and not det["resources"]["count"])
    for rid, _ in clips.values():
        api.req("DELETE", f"/api/resources/{rid}?force=true")
    ok("Bibliothek wieder leer", api.get(f"/api/projects/{pid}/resources")["resources"] == [])


def _wav(seconds: float, freq: float) -> bytes:
    """Kleines synthetisches Testgeräusch (selbst erzeugt, keine fremden Inhalte)."""
    rate = 22050
    frames = b"".join(
        struct.pack("<h", int(9000 * math.exp(-4 * (i / rate)) * math.sin(2 * math.pi * freq * i / rate)))
        for i in range(int(rate * seconds))
    )
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(frames)
    return buf.getvalue()


def sound_stats() -> dict[str, Any] | None:
    url = os.environ.get("E2E_SOUND_FAKE_URL")
    if url:
        return httpx.get(url.rstrip("/") + "/_stats", timeout=10, trust_env=False).json()
    cmd = os.environ.get("E2E_SOUND_STATS_CMD")
    if cmd:
        out = subprocess.run(cmd, shell=True, check=True, capture_output=True, text=True)  # noqa: S602 – Testbefehl
        return json.loads(out.stdout)
    return None


def radio_play(api: Api, pid: str) -> None:
    """Hörspiel: Projekttyp, KI-Vertonung, Schutz manueller Änderungen, Online-Freigaben, Anbieter mit
    Ausweichen, Import, Zeitleiste, Szenenvorschau, Freigabe, Mehrspur-Produktion, Credits."""
    csrf = {"X-CSRF-Token": api.csrf}
    cfg = api.get("/api/sound/config")
    if cfg["mode"] != "local":  # wiederholter Lauf gegen denselben Stack: Ausgangszustand herstellen
        cfg = api.req("PUT", "/api/sound/config", json={"mode": "local"})
    ok("Soundstudio: Betriebsart „Nur lokal“", cfg["mode"] == "local", cfg["mode"])
    secret = os.environ.get("E2E_FREESOUND_KEY", "test-freesound-key")
    ok("Soundstudio: Schlüssel nie in Antworten", secret not in json.dumps(cfg), cfg["freesound"])
    ov = api.get(f"/api/projects/{pid}/sound")
    ok(
        "Hörbuch: Soundstudio standardmäßig aus",
        ov["project_kind"] == "audiobook" and ov["settings"]["enabled"] is False,
        ov["settings"],
    )
    api.req("PATCH", f"/api/projects/{pid}", json={"kind": "radio_play"})
    ov = api.get(f"/api/projects/{pid}/sound")
    ok("Hörspiel: Soundstudio aktiv", ov["project_kind"] == "radio_play" and ov["settings"]["enabled"])
    proj = api.get(f"/api/projects/{pid}")
    titles = [st["title"] for st in proj.get("steps", [])]
    ok("Sieben Schritte mit Soundstudio", len(titles) == 7 and titles[5] == "Soundstudio", titles)

    # Skriptfassung mit tatsächlichem und nur erinnertem Geräusch
    base_vid = ov["version"]["id"]
    fork = api.post(f"/api/script-versions/{base_vid}/fork")
    b_thunder, b_knock, b_memory = fork["blocks"][0], fork["blocks"][1], fork["blocks"][2]
    api.req(
        "PATCH", f"/api/blocks/{b_thunder['id']}", json={"text": "Draußen krachte ein Donner über dem Hafen."}
    )
    api.req(
        "PATCH",
        f"/api/blocks/{b_memory['id']}",
        json={"text": "Sie erinnerte sich an das Gewitter von damals."},
    )
    appr = api.post(f"/api/script-versions/{fork['id']}/approve")
    vid = fork["id"]
    ok(
        "Automatische Planung nach Skriptfreigabe (lokale Text-KI)",
        (appr.get("sound_job") or {}).get("kind") == "sound_design",
        appr.get("sound_job"),
    )
    r = api.c.post(
        f"/api/projects/{pid}/production/start", json={"version_id": vid, "confirm": True}, headers=csrf
    )
    ok("Produktion ohne freigegebenen Vertonungsplan gesperrt", r.status_code == 409, r.text)

    # KI-Vertonung (lokal über die Text-KI-Architektur) – nach der Freigabe automatisch gestartet
    params = {"version_id": vid, "only_missing": True}
    tp = api.post(
        f"/api/projects/{pid}/textai/plan?store_plan=false", {"job_kind": "sound_design", "params": params}
    )
    ok("Text-KI-Plan für „Vertonung planen“ (lokal)", tp["external"] is False and tp["subtasks"], tp)
    job = api.wait(appr["sound_job"], "Vertonung planen (automatisch)")
    plan_id = job["result"]["plan_id"]
    # Automatikablauf: danach wird gesucht (ohne Online-Freigabe nur lokal)
    follow = job["result"].get("follow_job_id")
    ok("Automatik sucht nach der Planung", bool(follow), job["result"])
    api.wait(api.get(f"/api/jobs/{follow}"), "Geräusche suchen (automatisch, lokal)")
    r = api.c.post(
        f"/api/projects/{pid}/sound/analyze", json={"version_id": vid, "method": "ai"}, headers=csrf
    )
    ok("Bereits analysierte Szenen werden nicht erneut übertragen", r.status_code == 409, r.text)
    pt = api.get(f"/api/projects/{pid}/textai")
    ok(
        "Projekt-KI zeigt die zuletzt genutzte Verbindung für „Vertonung planen“",
        "sound_design" in (pt.get("last_used") or {}),
        list(pt.get("last_used") or {}),
    )
    plan = api.get(f"/api/sound/plans/{plan_id}")
    live = [e for e in plan["events"] if e["state"] != "discarded"]
    queries = [e["query_en"] for e in live]
    ok("KI plant den tatsächlichen Donner", "thunder rumble" in queries, queries)
    ok("Erinnertes Gewitter wird nicht vertont", "thunder storm" not in queries, queries)
    ok(
        "Verworfenes mit Begründung protokolliert",
        "thunder storm" in json.dumps(plan["analysis"]["dropped"]),
        plan["analysis"]["dropped"],
    )
    ok(
        "Atmosphäre als durchgehende Fläche",
        any(e["event_type"] == "ambience" and e["end_block_sid"] for e in live),
        [(e["event_type"], e["anchor"]) for e in live],
    )
    ok("KI vergibt keine Geräuschdateien", all(e["library_asset_id"] is None for e in live))

    thunder = next(e for e in live if e["query_en"] == "thunder rumble")
    api.req(
        "PATCH", f"/api/sound/events/{thunder['id']}", json={"gain_db": -3.0, "pan": -0.4, "fade_out_ms": 300}
    )
    api.wait(
        api.post(
            f"/api/projects/{pid}/sound/analyze", {"version_id": vid, "method": "ai", "only_missing": False}
        ),
        "Neuanalyse",
    )
    plan = api.get(f"/api/sound/plans/{plan_id}")
    t2 = next((e for e in plan["events"] if e["id"] == thunder["id"]), None)
    ok(
        "Manuell bearbeitetes Ereignis übersteht Neuanalyse",
        t2 is not None and t2["gain_db"] == -3.0 and t2["manual"],
        t2,
    )

    # Eigene Geräusche: Rechtebestätigung wird serverseitig erzwungen
    form = {
        "title": "Klopfen (eigene Aufnahme)",
        "license_code": "own",
        "kind": "foley",
        "tags": "knock,door",
    }
    files = {"file": ("klopfen.wav", _wav(0.8, 320.0), "audio/wav")}
    r = api.c.post(
        "/api/sound/library/upload", data={**form, "rights_confirmed": "false"}, files=files, headers=csrf
    )
    ok("Upload ohne Rechtebestätigung abgelehnt", r.status_code == 403, r.text)
    own = api.req(
        "POST",
        "/api/sound/library/upload",
        data={**form, "rights_confirmed": "true", "visibility": "shared"},
        files={"file": ("klopfen.wav", _wav(0.8, 320.0), "audio/wav")},
    )
    ok(
        "Eigenes Geräusch geprüft und gespeichert",
        own["status"] == "ok" and own["license_code"] == "own",
        own,
    )

    # Online-Zugriffe: global, Konto und Projekt
    s = api.post("/api/sound/search", {"project_id": pid, "query_en": "seagull call", "online": True})
    ok("„Nur lokal“ sperrt Online-Suchen", not s["online"]["allowed"], s["online"])
    api.req(
        "PUT",
        "/api/sound/config",
        json={"mode": "hybrid", "freesound": {"enabled": True}, "openverse": {"enabled": True}},
    )
    s = api.post("/api/sound/search", {"project_id": pid, "query_en": "seagull call", "online": True})
    ok(
        "Ohne Projektfreigabe keine Online-Suche",
        not s["online"]["allowed"] and "Projekt" in s["online"]["reason"],
    )
    ok("Übertragungshinweis vorhanden", "Geräuschsuchbegriffe" in s["online"]["transfer_notice"])
    t = api.post("/api/sound/providers/freesound/test")
    ok("Freesound-Verbindungstest (Testserver)", t.get("ok") is True, t)
    api.post(f"/api/projects/{pid}/sound/online-consent", {"confirm": True})

    api.wait(api.post(f"/api/sound/plans/{plan_id}/search", {"online": True}), "Geräusche suchen")
    plan = api.get(f"/api/sound/plans/{plan_id}")
    with_c = [e for e in plan["events"] if e["state"] != "discarded" and e["candidates"]]
    ok("Kandidaten gefunden", len(with_c) >= 2, [(e["query_en"], e["state"]) for e in plan["events"]])
    dumped = json.dumps(plan)
    ok("Keine Anbieter-Dateiadressen im Browser", "preview_url" not in dumped and "/files/" not in dumped)
    ok(
        "NC-Lizenzen bei Standardrichtlinie ausgeschlossen",
        all(c["license_code"] not in ("by-nc", "by-nc-sa") for e in with_c for c in e["candidates"]),
    )
    fb = api.post("/api/sound/search", {"project_id": pid, "query_en": "seagull call fsdown", "online": True})
    ok(
        "Ausweichen auf Openverse bei Freesound-Ausfall",
        fb["used_provider"] == "openverse" and "Freesound" in (fb["fallback_reason"] or ""),
        {k: fb[k] for k in ("used_provider", "fallback_reason", "log")},
    )
    c0 = fb["candidates"][0]
    r = api.c.get(f"/api/sound/preview/{c0['provider']}/{c0['item_id']}?project_id={pid}")
    ok(
        "Vorschau über den Server",
        r.status_code == 200 and r.headers["content-type"].startswith("audio/"),
        r.status_code,
    )
    stats = sound_stats()
    if stats is not None:
        sent = stats["queries"]["freesound"] + stats["queries"]["openverse"]
        ok("An Anbieter gingen nur englische Suchbegriffe", all(q.isascii() for q in sent) and sent, sent)
        names = set(stats["param_names"]["freesound"]) | set(stats["param_names"]["openverse"])
        allowed = {
            "query",
            "fields",
            "page_size",
            "sort",
            "filter",
            "q",
            "filter_dead",
            "mature",
            "category",
            "license",
        }
        ok("Keine weiteren Parameter an Anbieter", names <= allowed, sorted(names))
    else:
        print("  (Anbieter-Statistik übersprungen: E2E_SOUND_FAKE_URL/E2E_SOUND_STATS_CMD nicht gesetzt)")

    # Übernehmen: beste zulässige Treffer laden, prüfen, importieren und zuweisen
    res = api.post(
        f"/api/sound/plans/{plan_id}/bulk", {"event_ids": [e["id"] for e in with_c], "action": "accept_best"}
    )
    if res.get("job"):
        api.wait(res["job"], "Geräusche übernehmen")
    plan = api.get(f"/api/sound/plans/{plan_id}")
    assigned = [e for e in plan["events"] if e["state"] == "assigned"]
    ok(
        "Geräusche importiert und zugewiesen",
        len(assigned) >= 2,
        [(e["query_en"], e["state"]) for e in plan["events"]],
    )
    ok(
        "Herkunft und Lizenz je Geräusch",
        all(e["asset"]["license_code"] and e["asset"]["provider"] for e in assigned),
    )
    ev = api.post(
        f"/api/sound/plans/{plan_id}/events",
        {
            "description": "Klopfen an der Tür",
            "query_en": "knock on wooden door",
            "event_type": "foley",
            "block_sid": b_knock["stable_id"],
            "anchor": "before_block",
        },
    )
    api.post(f"/api/sound/events/{ev['id']}/assign", {"asset_id": own["id"]})
    unused = api.post(
        f"/api/sound/plans/{plan_id}/events",
        {"description": "Nicht verwendet", "query_en": "church bell", "block_sid": b_knock["stable_id"]},
    )
    api.req("DELETE", f"/api/sound/events/{unused['id']}")
    lib = api.get("/api/sound/library")
    r = api.c.request("DELETE", f"/api/sound/library/{own['id']}", headers=csrf)
    ok("Verwendetes Geräusch ist vor dem Löschen geschützt", r.status_code == 409, r.text)

    # Zeitleiste: zuerst geschätzt, nach der Szenenvorschau mit tatsächlichen Zeiten und Einzelspuren
    scene_key = next(
        sc["key"]
        for c in plan["scenes"]
        for sc in c["scenes"]
        if b_knock["stable_id"] in [b["sid"] for b in sc["blocks"]]
    )
    tl = api.get(f"/api/sound/plans/{plan_id}/timeline?scene_key={quote(scene_key)}")
    ok("Zeitleiste (geschätzt) mit Geräuschspur", tl["estimated"] and tl["lanes"]["fx"], tl["lanes"].keys())
    api.wait(api.post(f"/api/sound/plans/{plan_id}/preview", {"scene_key": scene_key}), "Szenenvorschau")
    tl = api.get(f"/api/sound/plans/{plan_id}/timeline?scene_key={quote(scene_key)}")
    tracks = (tl.get("preview") or {}).get("tracks", {})
    ok(
        "Szenenvorschau mit tatsächlichen Zeiten und Einzelspuren",
        not tl["estimated"] and {"mix", "geraeusche"} <= set(tracks),
        tracks,
    )
    rng = api.c.get(
        f"/api/sound/plans/{plan_id}/preview/{tl['preview']['key']}/mix", headers={"Range": "bytes=0-99"}
    )
    ok("Vorschau-Spur mit Range-Anfrage", rng.status_code == 206 and len(rng.content) == 100, rng.status_code)
    dl = api.c.get(f"/api/sound/plans/{plan_id}/preview/{tl['preview']['key']}/mix?download=1")
    ok(
        "Szenenvorschau als MP3 herunterladbar",
        dl.status_code == 200
        and "attachment" in dl.headers.get("content-disposition", "")
        and ".mp3" in dl.headers.get("content-disposition", ""),
        dl.headers.get("content-disposition"),
    )
    stem = Path(tempfile.mkdtemp()) / "geraeusche.mp3"
    stem.write_bytes(
        api.c.get(f"/api/sound/plans/{plan_id}/preview/{tl['preview']['key']}/geraeusche").content
    )
    vd = subprocess.run(
        ["ffmpeg", "-nostdin", "-hide_banner", "-i", str(stem), "-af", "volumedetect", "-f", "null", "-"],
        capture_output=True,
        text=True,
        check=True,
    ).stderr
    peak = float(vd.split("max_volume:")[1].split("dB")[0]) if "max_volume:" in vd else -999.0
    ok("Geräuschspur im FFmpeg-Mix hörbar", peak > -40.0, peak)

    # Freigabe: ungelöste optionale Ereignisse nur nach ausdrücklicher Bestätigung
    pr = api.get(f"/api/sound/plans/{plan_id}/problems")
    ok("Keine blockierenden Probleme", pr["blocking"] == [], pr["blocking"])
    if pr["unresolved"]:
        r = api.c.post(f"/api/sound/plans/{plan_id}/approve", json={}, headers=csrf)
        ok("Freigabe mit ungelösten Ereignissen verlangt Bestätigung", r.status_code == 409, r.text)
    appr = api.post(f"/api/sound/plans/{plan_id}/approve", {"skip_unresolved": True})
    ok("Vertonungsplan freigegeben", appr["status"] == "approved", appr)

    # Produktion mit Mehrspur-Mischung und Credits
    st = api.post(f"/api/projects/{pid}/production/start", {"version_id": vid, "confirm": True})
    api.wait(st["job"], "Hörspiel-Produktion")
    det = api.get(f"/api/productions/{st['production_id']}")
    kinds = {e["kind"] for e in det["exports"]}
    ok(
        "Exporte M4B/MP3/WAV und Credits",
        {"m4b", "mp3_full", "wav_master", "credits_txt", "credits_json", "licenses_md", "licenses_html"}
        <= kinds,
        sorted(kinds),
    )
    cj = next(e for e in det["exports"] if e["kind"] == "credits_json")
    credits = api.c.get(cj["download"]).json()
    used_ids = {
        e["asset"]["id"]
        for e in api.get(f"/api/sound/plans/{plan_id}")["events"]
        if e.get("asset") and e["state"] == "assigned" and not e["muted"]
    }
    got = {c["asset_id"] for c in credits["sounds"]}
    ok("Credits nur für verwendete Geräusche", got == used_ids and own["id"] in got, (got, used_ids))
    ok(
        "Namensnennung für CC BY vorhanden",
        all(c["attribution"] for c in credits["sounds"] if c["attribution_required"]),
    )
    html = next(e for e in det["exports"] if e["kind"] == "licenses_html")
    r = api.c.get(html["url"])
    ok(
        "Lizenzseite wird nur als Download ausgeliefert",
        "attachment" in r.headers.get("content-disposition", ""),
        r.headers.get("content-disposition"),
    )
    tmp = Path(tempfile.mkdtemp())
    m4b = next(e for e in det["exports"] if e["kind"] == "m4b")
    (tmp / "radio.m4b").write_bytes(api.c.get(m4b["download"]).content)
    info = ffprobe(tmp / "radio.m4b")
    ok(
        "Hörspiel-M4B abspielbar mit Kapiteln",
        float(info["format"]["duration"]) > 5 and len(info.get("chapters", [])) == 2,
    )

    # Skriptänderung am verankerten Block → Ereignis veraltet, Freigabe gesperrt
    fork2 = api.post(f"/api/script-versions/{vid}/fork")
    nb = next(b for b in fork2["blocks"] if b["stable_id"] == b_thunder["stable_id"])
    api.req("PATCH", f"/api/blocks/{nb['id']}", json={"text": "Draußen war es nun ganz still."})
    api.post(f"/api/script-versions/{fork2['id']}/approve")
    p2 = api.post(f"/api/projects/{pid}/sound/plan", {"version_id": fork2["id"]})
    ok("Veraltete Ereignisse erkannt", p2["stale"] >= 1, p2.get("stale"))
    r = api.c.post(f"/api/sound/plans/{p2['id']}/approve", json={"skip_unresolved": True}, headers=csrf)
    ok("Freigabe mit veralteten Ereignissen gesperrt", r.status_code == 409, r.text)
    ok("Bibliothek listet Geräusche", lib["total"] >= 2, lib["total"])
    api.req("PUT", "/api/sound/config", json={"mode": "local"})


if __name__ == "__main__":
    main()
