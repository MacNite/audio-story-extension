"""Abnahmetest mit echten CPU-Modellen (kein Testmodus).

Läuft im API-Container gegen die eigene API (http://127.0.0.1:8000) und misst je Schritt Laufzeit,
Echtzeitfaktor (RTF = Rechenzeit / Audiodauer; < 1 heißt schneller als Echtzeit) und Speicherbedarf.

Aufruf auf dem Server (Audiodatei vorher z. B. nach <Medien-Dataset>/abnahme/ kopieren):

    docker exec -it <api-container> python -m hoerwerk acceptance \
        --audio /data/abnahme/probe.m4b --rechte-bestaetigt [--einwilligung-bestaetigt] [--produktion]

Das Passwort wird abgefragt (oder aus HOERWERK_ACCEPTANCE_PASSWORD gelesen). Der Bericht enthält nur
Messwerte, keine Transkripte oder Audioinhalte, und wird unter /data/abnahme/ abgelegt.
Das angelegte Projekt wird am Ende samt abgeleiteter Dateien gelöscht (außer mit --behalten).
"""

from __future__ import annotations

import argparse
import getpass
import io
import json
import os
import platform
import sys
import threading
import time
import wave
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

TTS_TEXT = (
    "Der Wind drehte nach Westen, und über dem Hafen lag ein dünner Nebel. "
    "Niemand wusste, warum das Licht im alten Turm in dieser Nacht nicht anging."
)


class Fail(Exception):
    pass


class MemSampler(threading.Thread):
    """Beobachtet den belegten Arbeitsspeicher des Hosts (aus /proc/meminfo) während eines Schritts."""

    def __init__(self) -> None:
        super().__init__(daemon=True)
        self.peak_used_mb = 0
        self.total_mb = 0
        self._halt = threading.Event()

    @staticmethod
    def _read() -> tuple[int, int]:
        vals: dict[str, int] = {}
        try:
            for line in Path("/proc/meminfo").read_text().splitlines():
                k, v = line.split(":", 1)
                vals[k] = int(v.strip().split()[0])
        except (OSError, ValueError):
            return 0, 0
        total = vals.get("MemTotal", 0)
        return total // 1024, (total - vals.get("MemAvailable", total)) // 1024

    def run(self) -> None:
        while not self._halt.is_set():
            total, used = self._read()
            self.total_mb = total
            self.peak_used_mb = max(self.peak_used_mb, used)
            self._halt.wait(1.0)

    def stop(self) -> int:
        self._halt.set()
        self.join(timeout=3)
        return self.peak_used_mb


class Client:
    def __init__(self, base: str, user: str, password: str, timeout: float) -> None:
        self.c = httpx.Client(base_url=base, timeout=120, trust_env=False)
        self.timeout = timeout
        r = self.c.post("/api/auth/login", json={"username": user, "password": password})
        if r.status_code != 200:
            raise Fail(f"Anmeldung fehlgeschlagen ({r.status_code}).")
        self.csrf = self.c.cookies.get("hoerwerk_csrf") or ""

    def req(self, method: str, url: str, **kw: Any) -> Any:
        headers = kw.pop("headers", {})
        if method != "GET":
            headers["X-CSRF-Token"] = self.csrf
        r = self.c.request(method, url, headers=headers, **kw)
        if r.status_code >= 400:
            try:
                body = r.json()
                msg = f"{body.get('message')} {body.get('hint') or ''}".strip()
            except ValueError:
                msg = r.text[:300]
            raise Fail(f"{method} {url} → {r.status_code}: {msg}")
        return r.json() if r.headers.get("content-type", "").startswith("application/json") else r

    def get(self, url: str) -> Any:
        return self.req("GET", url)

    def post(self, url: str, body: Any = None) -> Any:
        return self.req("POST", url, json=body if body is not None else {})

    def wait(self, job: dict[str, Any]) -> dict[str, Any]:
        t0 = time.monotonic()
        last = ""
        while True:
            j = self.get(f"/api/jobs/{job['id']}")
            if j["status"] in ("succeeded", "failed", "cancelled"):
                break
            p = j.get("progress") or {}
            line = (
                f"  … {j['label']}: {p.get('step') or j['status']} {round((p.get('fraction') or 0) * 100)} %"
            )
            if line != last:
                print(line, flush=True)
                last = line
            if time.monotonic() - t0 > self.timeout:
                raise Fail(f"Zeitüberschreitung bei {j['label']} (Fortschritt: {p}).")
            time.sleep(2)
        if j["status"] != "succeeded":
            raise Fail(f"{j['label']}: {j['status']} – {j.get('error')} {j.get('error_hint') or ''}")
        return j

    def wait_project(self, pid: str, kinds: set[str]) -> list[dict[str, Any]]:
        t0 = time.monotonic()
        while True:
            jobs = [j for j in self.get(f"/api/jobs?project_id={pid}&limit=200") if j["kind"] in kinds]
            if jobs and all(j["status"] in ("succeeded", "failed", "cancelled") for j in jobs):
                bad = [j for j in jobs if j["status"] != "succeeded"]
                if bad:
                    raise Fail(f"{bad[0]['label']}: {bad[0].get('error')} {bad[0].get('error_hint') or ''}")
                return jobs
            if time.monotonic() - t0 > self.timeout:
                raise Fail("Zeitüberschreitung beim Warten auf Aufträge.")
            time.sleep(2)


def _job_seconds(j: dict[str, Any]) -> float | None:
    if not j.get("started_at") or not j.get("finished_at"):
        return None
    a = datetime.fromisoformat(j["started_at"])
    b = datetime.fromisoformat(j["finished_at"])
    return round((b - a).total_seconds(), 2)


def _wav_seconds(data: bytes) -> float | None:
    try:
        with wave.open(io.BytesIO(data)) as w:
            return w.getnframes() / float(w.getframerate())
    except (wave.Error, EOFError):
        return None


def _rtf(compute: float | None, audio: float | None) -> float | None:
    if not compute or not audio:
        return None
    return round(compute / audio, 3)


def _upload(api: Client, pid: str, path: Path) -> dict[str, Any]:
    size = path.stat().st_size
    up = api.post(f"/api/projects/{pid}/uploads", {"filename": path.name, "size": size})
    off = 0
    with path.open("rb") as fh:
        while off < size:
            piece = fh.read(8 * 1024 * 1024)
            api.req(
                "PATCH",
                f"/api/uploads/{up['id']}",
                content=piece,
                headers={"Upload-Offset": str(off), "Content-Type": "application/offset+octet-stream"},
            )
            off += len(piece)
    return api.post(f"/api/uploads/{up['id']}/complete")


class Report:
    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []
        self.meta: dict[str, Any] = {}

    def add(self, step: str, **kw: Any) -> None:
        row = {"schritt": step, **kw}
        self.rows.append(row)
        parts = [f"{k}={v}" for k, v in kw.items() if v is not None]
        print(f"✔ {step}: " + ", ".join(parts), flush=True)

    def markdown(self) -> str:
        cols = [
            "schritt",
            "rechenzeit_s",
            "audio_s",
            "rtf",
            "host_ram_max_mb",
            "worker_ram_max_mb",
            "ollama_modell_mb",
            "hinweis",
        ]
        out = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
        for r in self.rows:
            out.append("| " + " | ".join("" if r.get(c) is None else str(r.get(c)) for c in cols) + " |")
        return "\n".join(out)


def _worker_peaks(api: Client) -> dict[str, Any]:
    st = api.get("/api/system/status")
    workers = st.get("workers") or {}
    return {k: (v or {}).get("peak_rss_mb") for k, v in workers.items()}


def _ollama_loaded_mb(url: str) -> int | None:
    try:
        r = httpx.get(f"{url.rstrip('/')}/api/ps", timeout=5, trust_env=False)
        models = r.json().get("models", [])
    except (httpx.HTTPError, ValueError):
        return None
    return round(sum(int(m.get("size") or 0) for m in models) / 1024 / 1024) or None


def _measure(
    api: Client,
    rep: Report,
    step: str,
    job: dict[str, Any],
    worker: str,
    audio_s: float | None = None,
    **extra: Any,
) -> dict[str, Any]:
    mem = MemSampler()
    mem.start()
    t0 = time.monotonic()
    try:
        j = api.wait(job)
    finally:
        host_peak = mem.stop()
    secs = _job_seconds(j) or round(time.monotonic() - t0, 2)
    peaks = _worker_peaks(api)
    rep.add(
        step,
        rechenzeit_s=secs,
        audio_s=round(audio_s, 2) if audio_s else None,
        rtf=_rtf(secs, audio_s),
        host_ram_max_mb=host_peak or None,
        worker_ram_max_mb=peaks.get(worker),
        **extra,
    )
    return j


def run(args: argparse.Namespace) -> int:
    from .config import get_settings

    s = get_settings()
    if s.test_mode and not args.trockenlauf:
        print(
            "Abbruch: HOERWERK_TEST_MODE ist aktiv. Der Abnahmetest misst nur echte Modelle.", file=sys.stderr
        )
        return 2
    if args.trockenlauf and not s.test_mode:
        print("--trockenlauf ist nur im Testmodus erlaubt.", file=sys.stderr)
        return 2
    password = os.environ.get("HOERWERK_ACCEPTANCE_PASSWORD") or getpass.getpass(
        f"Passwort für {args.user}: "
    )
    api = Client(args.base_url, args.user, password, args.timeout)
    rep = Report()
    rep.meta = {
        "zeitpunkt": datetime.now(UTC).isoformat(timespec="seconds"),
        "cpu_threads": s.cpu_threads,
        "cpu_kerne_sichtbar": os.cpu_count(),
        "plattform": platform.platform(),
        "llm_modell": None,
        "testmodus_keine_echten_messwerte": bool(s.test_mode),
    }
    setup = api.get("/api/setup")
    rep.meta["llm_modell"] = (setup.get("ollama") or {}).get("model")
    ollama_url = ((setup.get("ollama") or {}).get("settings") or {}).get("url") or s.ollama_url
    if not setup["ready"]:
        if not args.download:
            for p in setup["prerequisites"]:
                print(f"✘ {p['what']} → {p['fix']}", file=sys.stderr)
            print(
                "Fehlende Voraussetzungen. Mit --download werden fehlende Modelle geladen.", file=sys.stderr
            )
            return 3
        keys = [m["key"] for m in setup["models"] if m["required"] and not m["installed"]]
        mem = MemSampler()
        mem.start()
        t0 = time.monotonic()
        if keys:
            for job in api.post("/api/setup/models/download", {"keys": keys}):
                api.wait(job)
        if not (setup.get("ollama") or {}).get("model_installed"):
            api.wait(api.post("/api/setup/ollama/pull", {}))
        mem.stop()
        rep.add(
            "Modelle laden (einmalig)", rechenzeit_s=round(time.monotonic() - t0, 1), hinweis="Netzwerk nötig"
        )
        setup = api.get("/api/setup")
        if not setup["ready"]:
            for p in setup["prerequisites"]:
                print(f"✘ {p['what']} → {p['fix']}", file=sys.stderr)
            return 3

    files = [Path(a) for a in args.audio]
    for f in files:
        if not f.is_file():
            print(f"Datei nicht gefunden: {f}", file=sys.stderr)
            return 2
    project = api.post(
        "/api/projects",
        {
            "title": f"Abnahmetest {rep.meta['zeitpunkt']}",
            "description": "Automatischer Echtmodell-Abnahmetest",
        },
    )
    pid = project["id"]
    report_dir = Path(args.report_dir)
    try:
        t0 = time.monotonic()
        for f in files:
            _upload(api, pid, f)
        api.wait_project(pid, {"analyze_source"})
        src = api.get(f"/api/projects/{pid}/sources")
        sources = src["sources"]
        total_audio = sum(float(x.get("duration_s") or 0) for x in sources)
        rep.add(
            "Upload + Analyse (FFmpeg)",
            rechenzeit_s=round(time.monotonic() - t0, 1),
            audio_s=round(total_audio, 1),
        )
        if not args.rechte_bestaetigt:
            print(
                "Ohne --rechte-bestaetigt keine Transkription (Rechtebestätigung ist Pflicht).",
                file=sys.stderr,
            )
            return 2
        for x in sources:
            api.post(
                f"/api/sources/{x['id']}/rights", {"confirmed": True, "statement": src["rights_statement"]}
            )

        for job, x in zip(api.post(f"/api/projects/{pid}/transcribe", {}), sources, strict=False):
            _measure(
                api,
                rep,
                f"Transkription ({x['original_filename']})",
                job,
                "worker-asr",
                float(x.get("duration_s") or 0),
            )
        for x in sources:
            api.post(f"/api/sources/{x['id']}/transcript/approve")

        _measure(
            api,
            rep,
            "Sprecheranalyse (alle Quellen)",
            api.post(f"/api/projects/{pid}/diarize"),
            "worker-asr",
            total_audio,
        )
        sp = api.get(f"/api/projects/{pid}/speakers")
        rep.meta["sprecher_erkannt"] = len(sp["speakers"])

        j = api.wait(api.post(f"/api/projects/{pid}/roles/suggest"))
        rep.add(
            "Rollennamen (Ollama)",
            rechenzeit_s=_job_seconds(j),
            ollama_modell_mb=_ollama_loaded_mb(ollama_url),
            worker_ram_max_mb=_worker_peaks(api).get("worker"),
        )
        roles = api.get(f"/api/projects/{pid}/speakers")["roles"]
        for r in roles:
            api.req("PATCH", f"/api/roles/{r['id']}", json={"confirmed": True})
        api.post(f"/api/projects/{pid}/speakers/confirm")

        # Stimmen ------------------------------------------------------------------------------
        caps = {c["engine"]: c for c in api.get("/api/tts/engines")}
        rep.meta["tts_engines"] = {k: bool(v.get("available")) for k, v in caps.items()}
        v_des = api.post(f"/api/projects/{pid}/voices", {"name": "Abnahme Design", "kind": "design"})
        mem = MemSampler()
        mem.start()
        d = api.wait(
            api.post(
                f"/api/voices/{v_des['id']}/design",
                {
                    "instruct": "Ruhige, warme Männerstimme mittleren Alters, klare Aussprache",
                    "text": TTS_TEXT,
                    "count": 1,
                },
            )
        )
        host_peak = mem.stop()
        cand = d["result"]["candidates"][0]
        dur = _wav_seconds(api.get(f"/api/media/candidates/{cand}").content)
        secs = _job_seconds(d)
        rep.add(
            "Stimmdesign (Qwen3-TTS VoiceDesign 1.7B)",
            rechenzeit_s=secs,
            audio_s=round(dur, 2) if dur else None,
            rtf=_rtf(secs, dur),
            host_ram_max_mb=host_peak or None,
            worker_ram_max_mb=_worker_peaks(api).get("worker-tts"),
        )
        sel = api.post(f"/api/voices/{v_des['id']}/candidates/{cand}/select")
        api.post(f"/api/voice-versions/{sel['version_id']}/confirm")
        _tts_test(api, rep, "Synthese mit Designstimme (Qwen3-TTS Base 0.6B)", sel["version_id"])

        if args.einwilligung_bestaetigt:
            # Mit bestätigter Einwilligung ist der Klontest Pflicht: fehlende Hörproben lassen die Abnahme
            # scheitern, statt den Schritt still auszulassen (C01).
            speaker = (
                max(sp["speakers"], key=lambda x: x.get("speech_seconds") or 0) if sp["speakers"] else None
            )
            if speaker is None or not speaker.get("clips"):
                raise Fail(
                    "Stimmklon-Test nicht möglich: keine geeignete Hörprobe gefunden. Längere Aufnahme mit "
                    "klar verständlicher Einzelstimme verwenden oder ohne --einwilligung-bestaetigt starten."
                )
            if speaker.get("clips"):
                v_ref = api.post(
                    f"/api/projects/{pid}/voices", {"name": "Abnahme Referenz", "kind": "reference"}
                )
                statement = api.get(f"/api/projects/{pid}/voices")["consent_statement"]
                api.post(
                    f"/api/voices/{v_ref['id']}/consent",
                    {"statement": statement, "scope": "Nur Abnahmetest", "speaker_id": speaker["id"]},
                )
                vv = api.post(f"/api/voices/{v_ref['id']}/versions", {"clip_id": speaker["clips"][0]["id"]})
                api.post(f"/api/voice-versions/{vv['version_id']}/confirm")
                _tts_test(api, rep, "Stimmklon aus Hörprobe (Qwen3-TTS Base 0.6B)", vv["version_id"])
        else:
            rep.add("Stimmklon aus Hörprobe", hinweis="übersprungen (ohne --einwilligung-bestaetigt)")

        v_std = api.post(f"/api/projects/{pid}/voices", {"name": "Abnahme Standard", "kind": "standard"})
        sv = api.post(f"/api/voices/{v_std['id']}/versions", {"standard_voice": args.piper_voice})
        api.post(f"/api/voice-versions/{sv['version_id']}/confirm")
        _tts_test(api, rep, f"Standardstimme (Piper {args.piper_voice})", sv["version_id"])

        if args.produktion:
            _production(api, rep, pid, roles, v_std["id"])
    except Fail as exc:
        print(f"✘ {exc}", file=sys.stderr)
        rep.meta["fehler"] = str(exc)
        _write(rep, report_dir)
        return 1
    finally:
        if not args.behalten:
            try:
                api.req("DELETE", f"/api/projects/{pid}")
            except Fail as exc:
                print(f"Projekt konnte nicht gelöscht werden: {exc}", file=sys.stderr)
    _write(rep, report_dir)
    return 0


def _tts_test(api: Client, rep: Report, step: str, version_id: str) -> None:
    mem = MemSampler()
    mem.start()
    t = api.wait(api.post(f"/api/voice-versions/{version_id}/test", {"text": TTS_TEXT}))
    host_peak = mem.stop()
    dur = _wav_seconds(api.get(f"/api/media/jobs/{t['id']}/result").content)
    secs = _job_seconds(t)
    rep.add(
        step,
        rechenzeit_s=secs,
        audio_s=round(dur, 2) if dur else None,
        rtf=_rtf(secs, dur),
        host_ram_max_mb=host_peak or None,
        worker_ram_max_mb=_worker_peaks(api).get("worker-tts"),
    )


def _production(api: Client, rep: Report, pid: str, roles: list[dict[str, Any]], voice_id: str) -> None:
    for r in roles:  # alle Rollen mit der Standardstimme besetzen
        api.req("PATCH", f"/api/roles/{r['id']}", json={"voice_id": voice_id})
    api.post(f"/api/projects/{pid}/voices/adopt")
    t0 = time.monotonic()
    api.wait(api.post(f"/api/projects/{pid}/bible/generate"))
    ver = api.post(
        f"/api/projects/{pid}/script/versions",
        {
            "mode": "template",
            "title": "Abnahme",
            "settings": {"plot": "Eine kurze, ruhige Fortsetzung.", "chapters": 1, "target_minutes": 1},
        },
    )
    api.wait(api.post(f"/api/script-versions/{ver['id']}/outline"))
    api.wait(api.post(f"/api/script-versions/{ver['id']}/scenes"))
    rep.add("Skript (Bibel, Plan, Szenen per Ollama)", rechenzeit_s=round(time.monotonic() - t0, 1))
    api.post(f"/api/script-versions/{ver['id']}/approve")
    st = api.post(f"/api/projects/{pid}/production/start", {"version_id": ver["id"], "confirm": True})
    j = _measure(api, rep, "Produktion + Export", st["job"], "worker-tts")
    det = api.get(f"/api/productions/{st['production_id']}")
    wav = next((e for e in det["exports"] if e["kind"] == "wav_master"), None)
    dur = float(wav.get("duration") or 0) if wav else 0
    if dur:
        rep.rows[-1]["audio_s"] = round(dur, 1)
        rep.rows[-1]["rtf"] = _rtf(_job_seconds(j), dur)


def _write(rep: Report, report_dir: Path) -> None:
    md = rep.markdown()
    print("\n" + md)
    try:
        report_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
        path = report_dir / f"abnahme-{stamp}.json"
        path.write_text(json.dumps({"meta": rep.meta, "schritte": rep.rows}, ensure_ascii=False, indent=2))
        (report_dir / f"abnahme-{stamp}.md").write_text(
            "# Echtmodell-Abnahme\n\n```json\n"
            + json.dumps(rep.meta, ensure_ascii=False, indent=2)
            + "\n```\n\n"
            + md
            + "\n"
        )
        print(f"\nBericht gespeichert: {path}")
    except OSError as exc:
        print(f"Bericht nicht gespeichert: {exc}", file=sys.stderr)


def add_arguments(ap: argparse.ArgumentParser) -> None:
    ap.add_argument(
        "--audio", nargs="+", required=True, help="Audiodateien im Container, z. B. /data/abnahme/x.m4b"
    )
    ap.add_argument(
        "--rechte-bestaetigt", action="store_true", help="Ich habe die Rechte an diesen Aufnahmen."
    )
    ap.add_argument(
        "--einwilligung-bestaetigt",
        action="store_true",
        help="Die Sprecher haben dem Stimmklonen zugestimmt (sonst wird der Klon-Test übersprungen).",
    )
    ap.add_argument(
        "--produktion", action="store_true", help="Zusätzlich Skript + 1-Minuten-Produktion messen."
    )
    ap.add_argument("--download", action="store_true", help="Fehlende Modelle vorher laden (Internet nötig).")
    ap.add_argument("--behalten", action="store_true", help="Projekt nach dem Test nicht löschen.")
    ap.add_argument("--user", default=os.environ.get("HOERWERK_ADMIN_USER", "admin"))
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--piper-voice", default="de_DE-thorsten-medium")
    ap.add_argument("--timeout", type=float, default=6 * 3600, help="Sekunden je Auftrag (Standard 6 h).")
    ap.add_argument("--report-dir", default="/data/abnahme")
    ap.add_argument(
        "--trockenlauf", action="store_true", help=argparse.SUPPRESS
    )  # nur CI: Ablauf im Testmodus
