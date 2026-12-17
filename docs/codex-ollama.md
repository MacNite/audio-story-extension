# Optional: Codex CLI mit lokalem Ollama (nur Entwicklung)

Für die Weiterentwicklung kann ein Coding-Agent wie die Codex CLI ein lokales Ollama-Modell verwenden,
sodass kein Quellcode an einen Cloud-Dienst geht. Das ist **ausschließlich** für einen
Entwicklungsrechner gedacht.

> **Nicht im Produktionsstack:** Kein Agent erhält Zugriff auf die Shell des NAS, auf den Docker-Socket
> oder auf die Daten-Datasets. Hörwerk Studio selbst ruft Ollama nur für Textaufgaben mit festen
> JSON-Schemata auf und führt keine vom Modell erzeugten Befehle aus.

## Einrichtung

1. Ollama auf dem Entwicklungsrechner installieren und ein Code-fähiges Modell laden, z. B.
   `ollama pull qwen3:8b` (größere Modelle liefern bessere Ergebnisse, brauchen aber mehr RAM).
2. Codex CLI installieren (`npm install -g @openai/codex`).
3. In `~/.codex/config.toml` einen Ollama-Anbieter eintragen:

```toml
model = "qwen3:8b"
model_provider = "ollama"

[model_providers.ollama]
name = "Ollama"
base_url = "http://localhost:11434/v1"
```

4. Im Repository starten: `codex` – oder ohne Konfigurationsdatei `codex --oss -m qwen3:8b`.
   Die Optionen können sich zwischen Codex-Versionen ändern; maßgeblich ist `codex --help`.

## Hinweise für den Agenten

* Projektregeln stehen in [`CLAUDE.md`](../CLAUDE.md) (gelten sinngemäß für jeden Agenten).
* Keine echten Hörbücher, Transkripte, Stimmprofile, Modellgewichte, Datenbank-Dumps oder
  Zugangsdaten in das öffentliche Repository einchecken.
* Vor einem Commit: `backend`: `uv run ruff check . ../scripts && uv run mypy hoerwerk && uv run pytest`,
  `frontend`: `npm run lint && npm run typecheck && npm test`.
