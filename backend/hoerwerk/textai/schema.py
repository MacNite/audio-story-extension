"""Anpassung der Pydantic-JSON-Schemas an die jeweilige Anbieter-API.

Jede API unterstützt nur eine Teilmenge von JSON Schema. Nicht unterstützte Einschränkungen (z. B.
``maxLength``) werden für die Übertragung entfernt und nach der Antwort lokal mit dem ursprünglichen
Pydantic-Modell geprüft – die Antwort wird also nie weniger streng geprüft als bisher.
"""

from __future__ import annotations

import copy
from typing import Any

# Schlüssel, die in allen Varianten erhalten bleiben
_STRUCTURE = {"type", "properties", "required", "items", "enum", "anyOf", "description", "title"}

OPENAI_STRICT_KEYS = _STRUCTURE | {
    "additionalProperties",
    "const",
    "pattern",
    "format",
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "multipleOf",
    "minItems",
    "maxItems",
}
# Claude: keine Zahlen-/Längen-/komplexen Array-Einschränkungen; additionalProperties: false Pflicht
ANTHROPIC_KEYS = _STRUCTURE | {"additionalProperties", "const", "allOf", "format"}
# Gemini responseJsonSchema: dokumentierte Teilmenge (ohne $ref, da wir vorher auflösen)
GEMINI_KEYS = _STRUCTURE | {
    "format",
    "minItems",
    "maxItems",
    "minimum",
    "maximum",
    "oneOf",
    "additionalProperties",
    "prefixItems",
}
COMPAT_KEYS = OPENAI_STRICT_KEYS | {"minLength", "maxLength"}


def inline_refs(schema: dict[str, Any]) -> dict[str, Any]:
    """Löst ``$ref`` auf ``$defs`` auf (keine rekursiven Schemas in Hörwerk)."""
    root = copy.deepcopy(schema)
    defs = root.pop("$defs", {}) or {}

    def walk(node: Any, depth: int = 0) -> Any:
        if depth > 40:
            raise ValueError("Schema zu tief verschachtelt oder rekursiv")
        if isinstance(node, dict):
            ref = node.get("$ref")
            if isinstance(ref, str) and ref.startswith("#/$defs/"):
                target = copy.deepcopy(defs[ref.split("/")[-1]])
                merged = {**target, **{k: v for k, v in node.items() if k != "$ref"}}
                return walk(merged, depth + 1)
            return {k: walk(v, depth + 1) for k, v in node.items()}
        if isinstance(node, list):
            return [walk(v, depth + 1) for v in node]
        return node

    out = walk(root)
    assert isinstance(out, dict)
    return out


def _filter(node: Any, allowed: set[str], *, closed: bool, all_required: bool) -> Any:
    if isinstance(node, list):
        return [_filter(v, allowed, closed=closed, all_required=all_required) for v in node]
    if not isinstance(node, dict):
        return node
    out: dict[str, Any] = {}
    for k, v in node.items():
        if k == "properties" and isinstance(v, dict):
            out[k] = {
                name: _filter(sub, allowed, closed=closed, all_required=all_required)
                for name, sub in v.items()
            }
        elif k in ("items", "anyOf", "allOf", "oneOf", "prefixItems"):
            out[k] = _filter(v, allowed, closed=closed, all_required=all_required)
        elif k in allowed:
            out[k] = copy.deepcopy(v)
    if "const" in node and "const" not in allowed:
        out["enum"] = [node["const"]]
    if out.get("type") == "object" or "properties" in out:
        if closed:
            out["additionalProperties"] = False
        if all_required:
            out["required"] = list((out.get("properties") or {}).keys())
    return out


def for_ollama(schema: dict[str, Any]) -> dict[str, Any]:
    """Ollama akzeptiert JSON Schema direkt (bisheriges Verhalten)."""
    return copy.deepcopy(schema)


def for_openai_strict(schema: dict[str, Any]) -> dict[str, Any]:
    """Structured Outputs (strict): alle Objekte geschlossen, alle Felder Pflicht."""
    return _filter(inline_refs(schema), OPENAI_STRICT_KEYS, closed=True, all_required=True)


def for_anthropic(schema: dict[str, Any]) -> dict[str, Any]:
    return _filter(inline_refs(schema), ANTHROPIC_KEYS, closed=True, all_required=False)


def for_gemini(schema: dict[str, Any]) -> dict[str, Any]:
    return _filter(inline_refs(schema), GEMINI_KEYS, closed=False, all_required=False)


def for_compat(schema: dict[str, Any]) -> dict[str, Any]:
    return _filter(inline_refs(schema), COMPAT_KEYS, closed=True, all_required=False)
