#!/usr/bin/env python3
"""Deterministischer Text-KI-Ersatz NUR für automatisierte Tests (CI, Playwright).

Spricht dieselben HTTP-Formate wie die echten Dienste, damit die echten Adapter von Hörwerk
inklusive JSON-Schema, Validierung und Wiederholung getestet werden:

* Ollama:            /api/version, /api/tags, /api/show, /api/pull, /api/chat
* OpenAI Responses:  POST /v1/responses, GET /v1/models
* Anthropic:         POST /v1/messages, GET /v1/models
* Gemini:            POST /v1beta/models/<modell>:generateContent, GET /v1beta/models
* OpenAI-kompatibel: POST /v1/chat/completions, GET /v1/models

Antworten werden regelbasiert aus der Anfrage erzeugt. Es werden keine Inhalte geloggt; ``GET /_stats``
liefert nur Zählerstände je Pfad (für Tests, die prüfen, dass im lokalen Betrieb kein Cloud-Pfad
angesprochen wurde).

Umgebungsvariablen:
  FAKE_OLLAMA_PORT            (Standard 11434)
  FAKE_OLLAMA_INVALID_FIRST=1 erste Antwort je Schema absichtlich ungültig (prüft Wiederholungen)
  FAKE_OLLAMA_MODEL           angebotenes Modell (Standard qwen3:4b)
  FAKE_CLOUD_MODEL            angebotenes Modell der Cloud-Formate (Standard test-cloud-modell)
  FAKE_CLOUD_KEY              erwarteter Testschlüssel der Cloud-Formate (leer = keine Prüfung)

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
CLOUD_MODEL = os.environ.get("FAKE_CLOUD_MODEL", "test-cloud-modell")
CLOUD_KEY = os.environ.get("FAKE_CLOUD_KEY", "")
INVALID_FIRST = os.environ.get("FAKE_OLLAMA_INVALID_FIRST") == "1"
_seen_invalid: set[str] = set()
_lock = threading.Lock()
CALLS: dict[str, int] = {}
PATHS: dict[str, int] = {}
KNOWN_NAMES = ["Lena", "Johann", "Kapitän", "Möwe"]


def _allowed(system: str) -> list[str] | None:
    """Abschließende Rollenliste („Nur vorhandene Rollen verwenden“) – sonst None."""
    m = re.search(r"Zulässige Rollen \(abschließend\): (.*?)\. (?:Es gibt|Nur diese)", system)
    return [r.strip() for r in m.group(1).split(";")] if m else None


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
        m = re.match(r"- \(([0-9A-Za-z_-]+)\) (.*?)( \[Kontext (?:davor|danach):.*)?$", line)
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
    limit = _allowed(system)
    names = [n for n in KNOWN_NAMES if n in data and (limit is None or n in limit)]

    # Wie ein echtes Modell: zusammenfassen statt wörtlich zitieren (nur kurze Anfänge übernehmen)
    def gist(s: str) -> str:
        return " ".join(s.split()[:5]) + " …"

    return {
        "summary": ("Das Kapitel handelt von: " + "; ".join(gist(x) for x in sents[:2]))[:1900]
        if sents
        else "Kein Inhalt.",
        "characters": [{"name": n, "description": f"Kommt im Kapitel vor ({src})."} for n in names],
        "relationships": [{"a": "Lena", "b": "Johann", "relation": "Enkelin und Großvater"}]
        if {"Lena", "Johann"} <= set(names)
        else [],
        "events": [{"description": "Ereignis: " + gist(x), "source_ref": src} for x in sents[:2]],
        "open_threads": [
            {"description": "Offen: " + gist(x), "source_ref": src} for x in sents if "warum" in x or "?" in x
        ][:2],
    }


def bible(system: str, user: str) -> dict[str, Any]:
    data = _data(user)
    limit = _allowed(system)
    names = [n for n in KNOWN_NAMES if n in data and (limit is None or n in limit)]
    names = names or (limit[:1] if limit else ["Erzähler"])
    return {
        "premise": "Eine Familiengeschichte rund um einen rätselhaften Leuchtturm an der Küste.",
        "setting": "Das Küstendorf Sandvik mit Hafen, Fähre und altem Leuchtturm.",
        "tone": "ruhig, geheimnisvoll",
        "characters": [{"name": n, "description": "Figur aus den Quellen."} for n in names],
        "relationships": [{"a": "Lena", "b": "Johann", "relation": "Enkelin und Großvater"}]
        if "Lena" in names and (limit is None or "Johann" in limit)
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
    result: dict[str, Any] = {
        "title": "Das Licht von Sandvik",
        "logline": "Lena folgt der Spur des erloschenen Lichts.",
        "chapters": chapters,
    }
    # Nur wenn die Vorlage es verlangt: eine neue Figur (Rückkopplung zur Besetzung testen). Das geschieht
    # auch entgegen einer Rollenbegrenzung – so prüfen Tests, dass der Server die Antwort ablehnt.
    if "neue figur" in user.lower() and "Greta Holm" not in names:
        result["new_characters"] = [
            {"name": "Greta Holm", "description": "Hafenmeisterin, um die sechzig, resolut, raue Stimme."}
        ]
        chapters[0]["scenes"][0]["roles"] = [*names[:2], "Greta Holm"]
    return result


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


# Geräuschwörter → (Typ, englischer Suchbegriff, Kategorie). Nur für Tests, bewusst klein gehalten.
SOUND_WORDS: list[tuple[str, str, str, str]] = [
    ("donner", "effect", "thunder rumble", "weather"),
    ("gewitter", "effect", "thunder storm", "weather"),
    ("tür", "effect", "wooden door creak", "door"),
    ("klopf", "foley", "knock on wooden door", "door"),
    ("schritte", "foley", "footsteps wooden floor", "footsteps"),
    ("möwe", "effect", "seagull call", "animals"),
    ("nebelhorn", "effect", "distant foghorn", "harbor"),
    ("glocke", "effect", "church bell", "bells"),
    ("regen", "ambience", "rain on roof", "weather"),
    ("wind", "ambience", "wind howling", "weather"),
    ("wasser", "ambience", "calm sea waves", "water"),
    ("hafen", "ambience", "harbor ambience", "harbor"),
    ("meer", "ambience", "calm sea waves", "water"),
]
MEMORY_WORDS = ("erinnerte", "erinnerung", "damals", "früher", "träumte")


def sound_plan(user: str) -> dict[str, Any]:
    """Antwort für „Vertonungsplan“: Zeilen ``Bn | Rolle | Text | Regie: …`` auswerten."""
    lines = [ln for ln in _data(user).splitlines() if re.match(r"^B\d+ \| ", ln)]
    refs = [ln.split(" | ", 1)[0] for ln in lines]
    events: list[dict[str, Any]] = []
    ambience_done = False
    for ln in lines:
        parts = ln.split(" | ")
        ref, text = parts[0], parts[2] if len(parts) > 2 else ""
        direction = parts[3][len("Regie: ") :] if len(parts) > 3 and parts[3].startswith("Regie: ") else ""
        for sent in _sentences(text) + ([direction] if direction else []):
            low = sent.lower()
            for word, etype, query, cat in SOUND_WORDS:
                if word not in low:
                    continue
                remembered = any(m in low for m in MEMORY_WORDS)
                if etype == "ambience":
                    if ambience_done or remembered:
                        continue
                    ambience_done = True
                    events.append(
                        {
                            "block": refs[0],
                            "end_block": refs[-1],
                            "type": "ambience",
                            "reality": "actual",
                            "description_de": f"Atmosphäre: {word.capitalize()}",
                            "query_en": query,
                            "alternatives_en": [query.split()[-1] + " ambience"],
                            "category": cat,
                            "occurrence": "continuous",
                            "anchor": "scene_start",
                            "priority": "normal",
                            "confidence": 0.8,
                            "rationale": "Ort der Szene",
                            "quote": sent[:180],
                        }
                    )
                    continue
                events.append(
                    {
                        "block": ref,
                        "type": etype,
                        "reality": "remembered" if remembered else "actual",
                        "description_de": f"Geräusch: {word.capitalize()}",
                        "query_en": query,
                        "alternatives_en": [query.split()[0]],
                        "category": cat,
                        "occurrence": "once",
                        "anchor": "after_block",
                        "priority": "normal",
                        "confidence": 0.85,
                        "rationale": "Im Text hörbar" if not remembered else "Nur erinnert",
                        "quote": sent[:180],
                    }
                )
    return {"events": events[:12], "silent_scene": not events}


def voice_briefs(user: str) -> dict[str, Any]:
    """Antwort für „Stimmbeschreibungen“: Zeilen ``F1 | Name | Art | Beschreibung`` auswerten."""
    briefs = []
    for ln in _data(user).splitlines():
        parts = [x.strip() for x in ln.split(" | ")]
        if len(parts) < 4 or not re.match(r"^F\d+$", parts[0]):
            continue
        ref, name, kind, desc = parts[0], parts[1], parts[2], parts[3]
        if kind == "Erzähler":
            instruct = "Ruhige, warme Erzählstimme mittleren Alters, gleichmäßiges Tempo, klare Aussprache."
            sample = "Es war ein stiller Abend, und über dem Hafen lag ein feiner Nebel."
        else:
            low = desc.lower()
            who = (
                "Weibliche"
                if any(w in low for w in ("frau", "meisterin", "mädchen", "enkelin"))
                else "Männliche"
            )
            age = "ältere" if any(w in low for w in ("sechzig", "alt", "großvater")) else "junge"
            instruct = f"{who}, {age} Stimme, lebendig und deutlich, leicht norddeutsch gefärbt."
            sample = f"Ich bin {name.split()[0]}, und heute Nacht finden wir heraus, was hier vor sich geht."
        briefs.append({"ref": ref, "instruct": instruct, "sample": sample})
    return {"briefs": briefs}


def answer(title: str, system: str, user: str) -> str:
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
        return json.dumps(bible(system, user), ensure_ascii=False)
    if title == "Handlungsplan":
        return json.dumps(outline(system, user), ensure_ascii=False)
    if title == "Szene":
        return json.dumps(scene(user), ensure_ascii=False)
    if title == "Vertonungsplan":
        return json.dumps(sound_plan(user), ensure_ascii=False)
    if title == "Stimmbeschreibungen":
        return json.dumps(voice_briefs(user), ensure_ascii=False)
    if title == "SchemaTest":
        return json.dumps({"ort": "Möwenhausen", "figuren": ["Frieda", "Jonte"], "stimmung": "heiter"})
    return "{}"


def respond(payload: dict[str, Any]) -> str:
    fmt = payload.get("format") or {}
    title = fmt.get("title", "") if isinstance(fmt, dict) else ""
    msgs = payload.get("messages", [])
    system = next((m["content"] for m in msgs if m.get("role") == "system"), "")
    user = "\n".join(m["content"] for m in msgs if m.get("role") == "user")
    return answer(title, system, user)


def _tokens(text: str) -> int:
    return max(1, len(text) // 4)


def _openai_responses(body: dict[str, Any]) -> dict[str, Any]:
    fmt = (body.get("text") or {}).get("format") or {}
    title = (fmt.get("schema") or {}).get("title") or fmt.get("name", "")
    system = str(body.get("instructions") or "")
    user = "\n".join(str(m.get("content", "")) for m in body.get("input") or [] if m.get("role") == "user")
    text = answer(title, system, user)
    return {
        "id": "resp_test",
        "object": "response",
        "status": "completed",
        "model": body.get("model"),
        "output": [
            {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": text}]}
        ],
        "usage": {"input_tokens": _tokens(system + user), "output_tokens": _tokens(text)},
    }


def _anthropic_messages(body: dict[str, Any]) -> dict[str, Any]:
    fmt = (body.get("output_config") or {}).get("format") or {}
    title = (fmt.get("schema") or {}).get("title", "")
    system = str(body.get("system") or "")
    user = "\n".join(str(m.get("content", "")) for m in body.get("messages") or [] if m.get("role") == "user")
    text = answer(title, system, user)
    return {
        "id": "msg_test",
        "type": "message",
        "role": "assistant",
        "model": body.get("model"),
        "content": [{"type": "text", "text": text}],
        "stop_reason": "end_turn",
        "usage": {"input_tokens": _tokens(system + user), "output_tokens": _tokens(text)},
    }


def _gemini_generate(body: dict[str, Any]) -> dict[str, Any]:
    cfg = body.get("generationConfig") or {}
    title = (cfg.get("responseJsonSchema") or {}).get("title", "")
    system = " ".join(p.get("text", "") for p in (body.get("systemInstruction") or {}).get("parts") or [])
    user = "\n".join(
        p.get("text", "")
        for c in body.get("contents") or []
        if c.get("role", "user") == "user"
        for p in c.get("parts") or []
    )
    text = answer(title, system, user)
    return {
        "candidates": [{"content": {"role": "model", "parts": [{"text": text}]}, "finishReason": "STOP"}],
        "usageMetadata": {"promptTokenCount": _tokens(system + user), "candidatesTokenCount": _tokens(text)},
    }


def _compat_chat(body: dict[str, Any]) -> dict[str, Any]:
    rf = body.get("response_format") or {}
    title = ((rf.get("json_schema") or {}).get("schema") or {}).get("title", "")
    if not title:
        title = (rf.get("json_schema") or {}).get("name", "")
    msgs = body.get("messages") or []
    system = "\n".join(str(m.get("content", "")) for m in msgs if m.get("role") == "system")
    user = "\n".join(str(m.get("content", "")) for m in msgs if m.get("role") == "user")
    text = answer(title, system, user)
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "model": body.get("model"),
        "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": _tokens(system + user), "completion_tokens": _tokens(text)},
    }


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

    def _count(self) -> None:
        path = self.path.split("?", 1)[0]
        with _lock:
            PATHS[path] = PATHS.get(path, 0) + 1

    def _cloud_auth_ok(self) -> bool:
        if not CLOUD_KEY:
            return True
        given = (
            self.headers.get("x-api-key")
            or self.headers.get("x-goog-api-key")
            or (self.headers.get("Authorization") or "").removeprefix("Bearer ")
        )
        if given == CLOUD_KEY:
            return True
        self._json({"error": {"type": "authentication_error", "message": "invalid key"}}, 401)
        return False

    def do_GET(self) -> None:
        if self.path == "/_stats":
            with _lock:
                self._json({"paths": dict(PATHS), "schemas": dict(CALLS)})
            return
        self._count()
        if self.path.startswith("/v1/models"):
            if self._cloud_auth_ok():
                self._json(
                    {
                        "object": "list",
                        "data": [{"id": CLOUD_MODEL, "object": "model", "display_name": CLOUD_MODEL}],
                        "has_more": False,
                    }
                )
        elif self.path.startswith("/v1beta/models"):
            if self._cloud_auth_ok():
                self._json(
                    {
                        "models": [
                            {
                                "name": f"models/{CLOUD_MODEL}",
                                "displayName": CLOUD_MODEL,
                                "inputTokenLimit": 32768,
                                "outputTokenLimit": 8192,
                                "supportedGenerationMethods": ["generateContent"],
                            }
                        ]
                    }
                )
        elif self.path == "/api/version":
            self._json({"version": "0.0.0-hoerwerk-test"})
        elif self.path == "/api/tags":
            self._json({"models": [{"name": MODEL, "model": MODEL, "size": 0}]})
        elif self.path == "/":
            self._json({"status": "Ollama is running (Test)"})
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self) -> None:
        self._count()
        body = self._body()
        cloud = {
            "/v1/responses": _openai_responses,
            "/v1/messages": _anthropic_messages,
            "/v1/chat/completions": _compat_chat,
        }
        if self.path in cloud or self.path.startswith("/v1beta/models/"):
            if not self._cloud_auth_ok():
                return
            if body.get("model", CLOUD_MODEL) != CLOUD_MODEL:
                self._json({"error": {"type": "not_found_error", "message": "model not found"}}, 404)
                return
            if self.path in cloud:
                self._json(cloud[self.path](body))
            elif self.path.endswith(f"/{CLOUD_MODEL}:generateContent"):
                self._json(_gemini_generate(body))
            else:
                self._json({"error": {"code": 404, "message": "model not found"}}, 404)
            return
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
