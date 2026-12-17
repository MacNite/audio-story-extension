#!/usr/bin/env python3
"""Deterministischer Ollama-Ersatz NUR für automatisierte Tests (CI, Playwright).

Spricht dieselbe HTTP-API wie Ollama (/api/version, /api/tags, /api/show, /api/pull, /api/chat),
damit der echte Ollama-Client von Hörwerk inklusive JSON-Schema, Validierung und Wiederholung
getestet wird. Antworten werden regelbasiert aus der Anfrage erzeugt.

Umgebungsvariablen:
  FAKE_OLLAMA_PORT            (Standard 11434)
  FAKE_OLLAMA_INVALID_FIRST=1 erste Antwort je Schema absichtlich ungültig (prüft Wiederholungen)
  FAKE_OLLAMA_MODEL           angebotenes Modell (Standard qwen3:4b)

Keine Abhängigkeiten außer der Python-Standardbibliothek.
"""

from __future__ import annotations

import json
import os
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

MODEL = os.environ.get("FAKE_OLLAMA_MODEL", "qwen3:4b")
INVALID_FIRST = os.environ.get("FAKE_OLLAMA_INVALID_FIRST") == "1"
_seen_invalid: set[str] = set()
_lock = threading.Lock()
CALLS: dict[str, int] = {}
KNOWN_NAMES = ["Lena", "Johann", "Kapitän", "Möwe"]


def _data(text: str) -> str:
    m = re.findall(r"<<<QUELLE>>>\n(.*?)\n<<<ENDE>>>", text, re.S)
    return "\n".join(m) if m else text


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if len(s.strip()) > 3]


def roles(user: str) -> dict[str, Any]:
    speakers: list[dict[str, Any]] = []
    for line in _data(user).splitlines():
        m = re.match(r"## Sprecher (\S+) \(bisher: (.*)\)$", line)
        if m:
            speakers.append({"label": m.group(1), "samples": []})
            continue
        m = re.match(r"- \(([0-9a-f]+)\) (.*?)( \[Kontext davor:.*)?$", line)
        if m and speakers:
            speakers[-1]["samples"].append((m.group(1), m.group(2)))
    total = {s["label"]: sum(len(t) for _, t in s["samples"]) for s in speakers}
    narrator = max(total, key=lambda k: total[k]) if total else None
    all_text = " ".join(t for s in speakers for _, t in s["samples"])
    out = []
    for s in speakers:
        text = " ".join(t for _, t in s["samples"])
        m = re.search(r"Ich bin (\w+)", text)
        if s["label"] == narrator and not m:
            name, kind, conf = "Erzähler", "narrator", 0.8
        elif m:
            name, kind, conf = m.group(1), "character", 0.9
        elif "Kapitän" in all_text:
            name, kind, conf = "Kapitän", "character", 0.6
        else:
            name, kind, conf = f"Figur {s['label']}", "character", 0.3
        ev = []
        if s["samples"]:
            sid, t = s["samples"][0]
            ev.append({"segment_id": sid, "quote": " ".join(t.split()[:6])})
        out.append(
            {
                "speaker_label": s["label"],
                "name": name,
                "kind": kind,
                "confidence": conf,
                "reason": "Regelbasierter Testvorschlag aus Textproben.",
                "evidence": ev,
            }
        )
    return {"roles": out}


def notes(system: str, user: str) -> dict[str, Any]:
    ref = re.search(r"source_ref auf '([^']*)'", system) or re.search(r'source_ref auf "([^"]*)"', system)
    src = ref.group(1) if ref else ""
    data = _data(user)
    sents = _sentences(data)
    names = [n for n in KNOWN_NAMES if n in data]
    return {
        "summary": " ".join(sents[:2])[:1900] or "Kein Inhalt.",
        "characters": [{"name": n, "description": f"Kommt im Kapitel vor ({src})."} for n in names],
        "relationships": [{"a": "Lena", "b": "Johann", "relation": "Enkelin und Großvater"}]
        if {"Lena", "Johann"} <= set(names)
        else [],
        "events": [{"description": s[:480], "source_ref": src} for s in sents[:2]],
        "open_threads": [
            {"description": s[:480], "source_ref": src} for s in sents if "warum" in s or "?" in s
        ][:2],
    }


def bible(user: str) -> dict[str, Any]:
    data = _data(user)
    names = [n for n in KNOWN_NAMES if n in data] or ["Erzähler"]
    return {
        "premise": "Eine Familiengeschichte rund um einen rätselhaften Leuchtturm an der Küste.",
        "setting": "Das Küstendorf Sandvik mit Hafen, Fähre und altem Leuchtturm.",
        "tone": "ruhig, geheimnisvoll",
        "characters": [{"name": n, "description": "Figur aus den Quellen."} for n in names],
        "relationships": [{"a": "Lena", "b": "Johann", "relation": "Enkelin und Großvater"}]
        if "Lena" in names
        else [],
        "events": [{"description": "Lena findet das Logbuch ihres Großvaters.", "source_ref": "Buch 1"}],
        "open_threads": [
            {"description": "Warum geht das Licht des Leuchtturms aus?", "source_ref": "Buch 1"}
        ],
    }


def _role_names(user: str) -> list[str]:
    m = re.search(r"Verfügbare Rollen: (.*)", user)
    return [r.strip() for r in m.group(1).split(",") if r.strip()] if m else ["Erzähler"]


def outline(system: str, user: str) -> dict[str, Any]:
    n = int((re.search(r"genau (\d+) Kapitel", system) or re.search(r"(\d+)", "2")).group(1))
    names = _role_names(_data(user))
    chars = [r for r in names if r != "Erzähler"] or names
    chapters = []
    for i in range(n):
        chapters.append(
            {
                "title": f"Kapitel {i + 1}: {['Das Signal', 'Die Ausfahrt', 'Das Licht', 'Heimkehr'][i % 4]}",
                "summary": f"Teil {i + 1} der Fortsetzung.",
                "scenes": [
                    {
                        "id": f"k{i + 1}s1",
                        "summary": "Begegnung am Hafen.",
                        "roles": names[:2],
                        "target_words": 60,
                    },
                    {
                        "id": f"k{i + 1}s2",
                        "summary": "Entscheidung am Leuchtturm.",
                        "roles": [chars[0]],
                        "target_words": 60,
                    },
                ],
            }
        )
    return {
        "title": "Das Licht von Sandvik",
        "logline": "Lena folgt der Spur des erloschenen Lichts.",
        "chapters": chapters,
    }


def scene(user: str) -> dict[str, Any]:
    names = _role_names(user)
    sid = (re.search(r"Szene (\S+):", user) or re.search(r"(x)", "x")).group(1)
    narrator = next((r for r in names if r.lower().startswith("erzähler")), names[0])
    chars = [r for r in names if r != narrator] or [narrator]
    extra = re.search(r"Zusätzliche Anweisung des Nutzers: (.*)", user)
    blocks = [
        {
            "role": narrator,
            "text": f"Am Abend lag Sandvik still, als die Szene {sid} begann.",
            "direction": "",
            "pause_ms": 500,
        },
        {
            "role": chars[0],
            "text": "Siehst du das? Dort oben flackert etwas.",
            "direction": "flüsternd",
            "pause_ms": 300,
        },
        {
            "role": chars[-1],
            "text": "Dann haben wir nicht mehr viel Zeit.",
            "direction": "entschlossen",
            "pause_ms": 400,
        },
        {
            "role": narrator,
            "text": "Über dem Wasser zog langsam der Nebel auf.",
            "direction": "",
            "pause_ms": 700,
        },
    ]
    if extra:
        blocks[1]["text"] = "Siehst du das? Es wird heller."
    return {"blocks": blocks, "scene_summary": f"Szene {sid}: Das Licht flackert, die Figuren brechen auf."}


def respond(payload: dict[str, Any]) -> str:
    fmt = payload.get("format") or {}
    title = fmt.get("title", "")
    msgs = payload.get("messages", [])
    system = next((m["content"] for m in msgs if m.get("role") == "system"), "")
    user = "\n".join(m["content"] for m in msgs if m.get("role") == "user")
    with _lock:
        CALLS[title] = CALLS.get(title, 0) + 1
    if INVALID_FIRST:
        with _lock:
            if title not in _seen_invalid:
                _seen_invalid.add(title)
                return '{"kaputt": tru'  # absichtlich ungültig
    if title == "RollenVorschlaege":
        return json.dumps(roles(user), ensure_ascii=False)
    if title == "KapitelNotizen":
        return json.dumps(notes(system, user), ensure_ascii=False)
    if title == "Serienbibel":
        return json.dumps(bible(user), ensure_ascii=False)
    if title == "Handlungsplan":
        return json.dumps(outline(system, user), ensure_ascii=False)
    if title == "Szene":
        return json.dumps(scene(user), ensure_ascii=False)
    return "{}"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_: Any) -> None:  # keine Inhalte loggen
        return

    def _json(self, obj: Any, status: int = 200) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> dict[str, Any]:
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    def do_GET(self) -> None:
        if self.path == "/api/version":
            self._json({"version": "0.0.0-hoerwerk-test"})
        elif self.path == "/api/tags":
            self._json({"models": [{"name": MODEL, "model": MODEL, "size": 0}]})
        elif self.path == "/":
            self._json({"status": "Ollama is running (Test)"})
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self) -> None:
        body = self._body()
        if self.path == "/api/show":
            self._json({"model_info": {"qwen3.context_length": 40960}, "details": {"family": "qwen3"}})
        elif self.path == "/api/pull":
            lines = [
                {"status": "pulling manifest"},
                {"status": "downloading", "total": 100, "completed": 100},
                {"status": "success"},
            ]
            data = "".join(json.dumps(x) + "\n" for x in lines).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        elif self.path == "/api/chat":
            if body.get("model") != MODEL:
                self._json({"error": f"model '{body.get('model')}' not found"}, 404)
                return
            self._json(
                {"model": MODEL, "message": {"role": "assistant", "content": respond(body)}, "done": True}
            )
        else:
            self._json({"error": "not found"}, 404)


def main() -> None:
    port = int(os.environ.get("FAKE_OLLAMA_PORT", "11434"))
    srv = ThreadingHTTPServer(("0.0.0.0", port), Handler)  # noqa: S104 – nur im Test-Netz
    print(f"Test-Ollama hört auf Port {port}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
