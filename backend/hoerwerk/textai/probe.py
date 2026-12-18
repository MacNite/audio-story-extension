"""Kurzer Schema-Test mit erfundenen deutschen Daten (Einrichtung → „Schema-Test“ und Live-Prüfung).

Enthält keine Projektdaten. Wird nur nach ausdrücklicher Bestätigung gesendet.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

SCHEMA_TEST_TEXT = (
    "Im kleinen Hafen von Möwenhausen verkauft Frieda frühmorgens Fisch, während ihr Bruder Jonte die Netze "
    "flickt. Es riecht nach Salz und Regen."
)
SCHEMA_TEST_SYSTEM = "Lies den Beispieltext und gib Ort, Figuren (nur Vornamen) und Stimmung an."
SCHEMA_TEST_INPUT_TOKENS = 350
SCHEMA_TEST_OUTPUT_TOKENS = 300


class SchemaProbe(BaseModel):
    model_config = {"title": "SchemaTest"}
    ort: str = Field(max_length=80)
    figuren: list[str] = Field(min_length=1, max_length=5)
    stimmung: str = Field(max_length=40)


def validate_probe(r: SchemaProbe) -> list[str]:
    names = {n.strip().lower() for n in r.figuren}
    return [] if {"frieda", "jonte"} <= names else ["figuren muss Frieda und Jonte enthalten"]
