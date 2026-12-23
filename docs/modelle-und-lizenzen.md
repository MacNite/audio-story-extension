# Modelle, Abhängigkeiten und Lizenzen

Hörwerk Studio lädt **keine** Modellgewichte beim Bauen der Images und keine während des Sitzungsstarts.
Alle Modelle werden erst nach Bestätigung im Einrichtungsdialog in das Modellverzeichnis (`/models`,
Ollama: eigenes Volume) geladen. Danach arbeitet die Anwendung im Modus „Nur lokal“ offline. Die Images
enthalten nur CPU-Pakete (kein CUDA). Externe Text-KI-Anbieter sind optional und werden nur nach
Einrichtung und Freigabe genutzt ([text-ki.md](text-ki.md)); für sie gelten deren Nutzungs- und
Datenschutzbedingungen sowie die API-Abrechnung des jeweiligen Kontos.

> Prüfen Sie vor einer Weitergabe oder kommerziellen Nutzung der erzeugten Audiodateien die Lizenzen
> der jeweiligen Modelle und Stimmen selbst. Diese Übersicht ist keine Rechtsberatung.

## Sprachmodelle und Stimmen

| Zweck | Modell | Quelle | Lizenz | Ungefähre Größe | Pflicht |
|---|---|---|---|---|---|
| Transkription (Deutsch, Wortzeitstempel) | faster-whisper `small`, CPU INT8 | huggingface.co/Systran/faster-whisper-small | MIT | ~0,5 GB | ja |
| Sprecher-Segmentierung | pyannote segmentation 3.0 (ONNX, sherpa-onnx) | github.com/k2-fsa/sherpa-onnx Releases | MIT | ~7 MB | ja |
| Sprecher-Embeddings | NVIDIA NeMo TitaNet Small (ONNX) | github.com/k2-fsa/sherpa-onnx Releases | CC-BY-4.0 | ~40 MB | ja |
| Embeddings „Ausgewogen“ (empfohlen) | WeSpeaker CAM++ (VoxCeleb, ONNX) | sherpa-onnx Releases | CC-BY-4.0 | ~28 MB | nein |
| Embeddings „Maximale Genauigkeit“ | 3D-Speaker ERes2Net EN (VoxCeleb, ONNX) | sherpa-onnx Releases | Apache-2.0 | ~26 MB | nein |
| Weitere Embeddings (nur per Umgebungsvariable) | TitaNet Large / 3D-Speaker ERes2Net Base | sherpa-onnx Releases | CC-BY-4.0 / Apache-2.0 | 40–100 MB | nein |
| Dialogspur (experimentell) | Spleeter 2 Stems (ONNX, INT8) | sherpa-onnx Releases | MIT | ~49 MB | nein |
| Alternative Segmentierung | Rev Reverb Diarization v1 | sherpa-onnx Releases | **nicht-kommerziell** | ~11 MB | nein (nicht Standard) |
| Stimmen aus Referenz (Klon) | Qwen3-TTS 12Hz 0.6B Base | huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-Base | Apache-2.0 | ~2,5 GB | ja |
| Stimmen aus Beschreibung | Qwen3-TTS 12Hz 1.7B VoiceDesign | huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign | Apache-2.0 | ~4,5 GB | nein |
| Schnelle deutsche Standardstimme | Piper `de_DE-thorsten-medium` (weitere wählbar) | huggingface.co/rhasspy/piper-voices | Stimme: siehe MODEL_CARD der Stimme (Thorsten: CC0) | ~65 MB | nein |
| Text (Rollen, Bibel, Skript) | Ollama `qwen3:4b` (wählbar: 8b, 14b) | ollama.com Registry | Apache-2.0 | ~2,6 GB | nur im Modus „Nur lokal“ bzw. für lokal zugeordnete Aufgaben (in Ollama) |

Größenangaben sind ungefähre Downloadgrößen. Der Einrichtungsdialog zeigt die tatsächlich belegte Größe.

### Warum diese Auswahl

* **faster-whisper small INT8:** gute deutsche Erkennung bei vertretbarer CPU-Last, Wortzeitstempel
  für die Wort-für-Wort-Markierung. Lange Dateien werden in überlappenden Stücken verarbeitet; an den
  Nahtstellen werden doppelte Wörter entfernt.
* **sherpa-onnx für die Sprechertrennung:** läuft vollständig auf der CPU per ONNX Runtime, ohne
  PyTorch und ohne Hugging-Face-Zugangsdaten (die Pyannote-Pipeline selbst erfordert eine
  Lizenzbestätigung und ein Token). Grenzen: überlappende Sprache wird nur markiert, nicht getrennt;
  sehr ähnliche Stimmen können zusammenfallen, sehr variable Stimmen zerfallen. Deshalb gibt es in
  Schritt 3 eine Prüfliste mit Vergleich, Aufteilen, Zeitleiste und Rückgängig
  ([speaker-recognition-v2.md](speaker-recognition-v2.md), dort auch Messwerte und Schwellen je Modell).
  Die Embedding-Modelle sind auf Englisch bzw. gemischten Daten trainiert; Sprecher-Embeddings sind weitgehend sprachunabhängig, die
  Genauigkeit auf Deutsch ist aber nicht separat belegt.
* **Qwen3-TTS:** offene Gewichte (Apache-2.0), Deutsch, Stimmnachbildung aus Referenz-Audio + exaktem
  Referenztext und Stimmdesign aus Beschreibung. Ein gewählter Designvorschlag wird mitsamt exaktem Text
  als Referenz gespeichert und für alle weiteren Sätze mit dem Base-Modell genutzt, damit die Stimme
  stabil bleibt. Auf CPU ist die Synthese deutlich langsamer als Echtzeit; die Laufzeit wird per
  Probesynthese gemessen, nicht geschätzt.
* **Piper:** sehr schnelle, kleine Stimmen für Entwürfe und Nebenrollen. Es wird nie still eine andere
  Engine verwendet: Die gewählte Engine steht an jeder Stimme, und fehlende Engines werden angezeigt.
* **Ollama mit Qwen3:** strukturierte JSON-Ausgaben nach Schema, Validierung mit Pydantic und begrenzte
  Wiederholungen bei ungültigen Antworten. Dieselben Schemata und Prüfungen gelten für externe
  Text-KI-Anbieter (OpenAI Responses API, Anthropic Messages API, Google Gemini API,
  OpenAI-kompatible Server); deren Modelle werden nicht heruntergeladen. Ollama-Cloud-Modelle sind
  gesperrt.

## Geräusche, Atmosphären und Musik (Soundstudio)

Das optionale Soundstudio bringt **keine** Geräuschdateien mit. Dateien stammen aus der eigenen
Bibliothek (Upload mit Rechtebestätigung) oder – nur nach Einrichtung und Freigabe – von Freesound
(freesound.org, API v2 mit eigenem API-Schlüssel) und Openverse (api.openverse.org, Audio-Suche). Für
beide gelten deren Nutzungsbedingungen und Anfragegrenzen; Hörwerk nutzt nur die dokumentierten
Schnittstellen und drosselt Anfragen selbst. Lizenzen werden je Datei gespeichert und geprüft:

| Lizenz | Verwendung |
|---|---|
| CC0, Public Domain (PDM) | frei, automatisch übernehmbar |
| CC BY | mit Namensnennung (Credits), automatisch übernehmbar |
| CC BY-SA | mit Namensnennung, wenn im Projekt zugelassen (Standard an) |
| CC BY-NC, CC BY-NC-SA | nie automatisch; manuell nur in nicht kommerziellen Projekten mit „NC zulassen“ |
| ND-Varianten | gesperrt (die Mischung ist eine Bearbeitung) |
| eigene Datei | nur mit Rechtebestätigung beim Upload |
| andere/unbekannt | nie ungeprüft; „andere“ nur nach ausdrücklicher Lizenzbestätigung in der Bibliothek |

Jede Produktion mit Geräuschen erhält `credits.txt`, `credits.json`, `lizenzen.md` und `lizenzen.html` –
nur für Dateien, die tatsächlich in der Mischung vorkommen. Einzelheiten: [soundstudio.md](soundstudio.md).

## Software-Abhängigkeiten mit Lizenz-Hinweisen

| Paket | Image | Lizenz | Hinweis |
|---|---|---|---|
| FastAPI, Pydantic, SQLAlchemy, Alembic, Celery, httpx | api, worker-* | MIT / BSD | |
| faster-whisper, CTranslate2 | worker-asr | MIT | CPU-Build |
| sherpa-onnx, onnxruntime | worker-asr | Apache-2.0 / MIT | |
| PyTorch (CPU-Wheels), torchaudio | worker-tts | BSD-3-Clause | aus dem offiziellen CPU-Index, kein CUDA |
| qwen-tts, transformers, accelerate | worker-tts | Apache-2.0 | |
| **piper-tts** | worker-tts | **GPL-3.0-or-later** | eigenständiges Image; bei Weitergabe des Images gelten die GPL-Pflichten |
| FFmpeg (Ubuntu-Paket) | alle Backend-Images | LGPL/GPL (Build-abhängig) | Ubuntu-Build mit libmp3lame |
| React, Vite, Tailwind CSS, Radix UI, Lucide, WaveSurfer.js | web | MIT / ISC / BSD | |
| Inter, Fraunces (fontsource) | web | SIL Open Font License 1.1 | lokal eingebunden, kein CDN |
| nginx (nginx-unprivileged) | web | BSD-2-Clause | |
| PostgreSQL, Valkey, Ollama | eigene Images | PostgreSQL / BSD-3 / MIT | unveränderte offizielle Images |

Versionen sind in `backend/uv.lock` und `frontend/package-lock.json` festgeschrieben.

## Lizenz dieses Repositorys

Das Repository enthält noch **keine LICENSE-Datei**. Die Wahl der Lizenz ist eine Entscheidung der
Eigentümerin/des Eigentümers. Hinweis: Das TTS-Image bündelt `piper-tts` (GPL-3.0-or-later).
