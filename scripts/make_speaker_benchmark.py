#!/usr/bin/env python3
"""Erzeugt synthetische Mini-Hörspiele mit bekannter Sprecherwahrheit (RTTM) für `speaker-eval`.

Mehrere Folgen teilen sich eine Besetzung; Ton, Musik und Geräusche entstehen vollständig rechnerisch.
Die Sprache stammt aus lokal vorhandenen Piper-Stimmen (sherpa-onnx, Release `tts-models`). Weder Modelle
noch erzeugtes Audio gehören ins Repository.

Die Ergebnisse taugen zum Vergleich von Verfahren, nicht als Aussage über echte Produktionen: synthetische
Stimmen variieren weniger als Schauspieler. Für echte Aufnahmen siehe docs/speaker-recognition-v2.md.

Aufruf (Umgebung mit numpy + sherpa-onnx, z. B. `cd backend && uv run --extra asr python ../scripts/…`):
  make_speaker_benchmark.py --tts-dir <Ordner mit vits-piper-*> --out testdata/generated/sprecher
"""

from __future__ import annotations

import argparse
import json
import subprocess
import wave
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np

SR = 16000
MULTI = "vits-piper-en_US-libritts_r-medium"
EMO = "vits-piper-de_DE-thorsten_emotional-medium"

# Zwei Besetzungen ohne gemeinsame Stimmen: „kalibrierung“ zum Einstellen, „pruefung“ nur zum Messen.
# Eintrag: Name → [(Modellordner, Stimmennummer), …]; mehrere Nummern = Sprechweisen derselben Person.
CASTS: dict[str, dict[str, list[tuple[str, int]]]] = {
    "kalibrierung": {
        "karlsson": [("vits-piper-de_DE-karlsson-low", 0)],
        "eva": [("vits-piper-de_DE-eva_k-x_low", 0)],
        **{f"k{n}": [(MULTI, n)] for n in (12, 77, 143, 208, 291, 355, 420, 512, 601, 733)},
    },
    "pruefung": {
        "thorsten": [(EMO, i) for i in (4, 4, 4, 0, 1, 2, 3, 5, 6, 7)],
        "kerstin": [("vits-piper-de_DE-kerstin-low", 0)],
        "ramona": [("vits-piper-de_DE-ramona-low", 0)],
        "pavoque": [("vits-piper-de_DE-pavoque-low", 0)],
        **{f"p{n}": [(MULTI, n)] for n in (5, 61, 119, 177, 260, 333, 402, 478, 555, 690, 811)},
    },
}

DE = [
    "Der Nebel zog langsam vom Hafen herauf und verschluckte die ersten Laternen.",
    "Hast du das gehört? Da war doch jemand auf der Treppe!",
    "Nein.",
    "Wir müssen das Buch finden, bevor die anderen hier sind.",
    "Ich habe dir schon dreimal gesagt, dass die Tür verschlossen war.",
    "Warte! Geh nicht ohne mich in den Keller.",
    "Am nächsten Morgen lag ein Brief auf dem Küchentisch, und niemand wusste, wer ihn gebracht hatte.",
    "Das glaube ich dir nicht. Du warst gestern Abend gar nicht zu Hause.",
    "Ach, wirklich?",
    "Es gibt nur einen Menschen, der den Schlüssel haben kann, und das ist der alte Kapitän.",
    "Sie lief durch den Regen, vorbei an geschlossenen Läden, bis sie den Bahnhof erreichte.",
    "Komm sofort hierher und erklär mir, was das zu bedeuten hat!",
    "Vielleicht sollten wir einfach die Polizei anrufen und auf Hilfe warten.",
    "Zwanzig Jahre lang hat niemand diesen Raum betreten, und jetzt brennt dort Licht.",
    "Gut, dann machen wir es so.",
    "Unter den Dielen fanden sie eine Kiste aus dunklem Holz, die sorgfältig zugenagelt war.",
]
EN = [
    "The harbour was quiet that evening, and nobody saw the small boat arrive.",
    "Did you hear that? There is somebody on the stairs!",
    "No, never.",
    "We have to find the letter before the others get here.",
    "I told you three times already that the door was locked from the inside.",
    "Wait! Do not go down there without me.",
    "On the next morning an envelope lay on the kitchen table, and nobody knew who had brought it.",
    "I do not believe you. You were not even at home last night.",
    "Oh, really?",
    "There is only one person who could possibly have the key, and that is the old captain.",
    "She ran through the rain, past the closed shops, until she finally reached the station.",
    "Come here at once and explain to me what this is supposed to mean!",
    "Perhaps we should simply call the police and wait for some help.",
    "For twenty years nobody has entered this room, and now a light is burning in there.",
    "Fine, then that is how we do it.",
    "Under the floor they found a box of dark wood that had been carefully nailed shut.",
]

_tts: dict[str, Any] = {}


def tts(root: Path, model: str) -> Any:
    import sherpa_onnx as so

    if model not in _tts:
        d = root / model
        onnx = next(d.glob("*.onnx"))
        vits = so.OfflineTtsVitsModelConfig(model=str(onnx), tokens=str(d / "tokens.txt"))
        _tts[model] = so.OfflineTts(
            so.OfflineTtsConfig(model=so.OfflineTtsModelConfig(vits=vits, num_threads=1))
        )
    return _tts[model]


@lru_cache(maxsize=512)
def phonemes(text: str, lang: str) -> str:
    """sherpa-onnx ≥ 2 bringt keine Lautumschrift mehr mit – espeak-ng übernimmt das."""
    out = subprocess.run(["espeak-ng", "-v", lang, "--ipa", "-q", text], capture_output=True, check=True)
    return ", ".join(line.strip() for line in out.stdout.decode().splitlines() if line.strip()) + "."


def say(root: Path, model: str, sid: int, speed: float, text: str) -> tuple[np.ndarray, int]:
    import sherpa_onnx as so

    cfg = so.GenerationConfig()
    cfg.sid, cfg.speed = sid, speed
    cfg.phoneme_codepoints = [[ord(c) for c in phonemes(text, "de" if "de_DE" in model else "en-us")]]
    g = tts(root, model).generate(text, cfg)
    if not len(g.samples):
        raise SystemExit(f"Keine Sprache erzeugt ({model}).")
    return np.asarray(g.samples, dtype=np.float64), int(g.sample_rate)


def resample(x: np.ndarray, a: int, b: int) -> np.ndarray:
    if a == b or x.size == 0:
        return x
    # Bandbegrenzung im Frequenzbereich, damit beim Herunterrechnen nichts gespiegelt wird
    spec = np.fft.rfft(x)
    n = round(x.size * b / a)
    out = np.zeros(n // 2 + 1, dtype=complex)
    k = min(out.size, spec.size)
    out[:k] = spec[:k]
    return np.fft.irfft(out, n) * (n / x.size)


def band(x: np.ndarray, lo: float, hi: float) -> np.ndarray:
    spec = np.fft.rfft(x)
    f = np.fft.rfftfreq(x.size, 1 / SR)
    spec[(f < lo) | (f > hi)] = 0
    return np.fft.irfft(spec, x.size)


def convolve(x: np.ndarray, h: np.ndarray) -> np.ndarray:
    n = x.size + h.size
    return np.fft.irfft(np.fft.rfft(x, n) * np.fft.rfft(h, n), n)[: x.size]


def treat(x: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """Aufnahmesituation: Raum, Telefon, Abstand – wie in Produktionen üblich."""
    kind = rng.choice(["trocken", "raum", "telefon"], p=[0.65, 0.25, 0.10])
    if kind == "raum":
        t = np.arange(int(0.35 * SR)) / SR
        h = rng.standard_normal(t.size) * np.exp(-t / rng.uniform(0.04, 0.09)) * 0.05
        h[0] = 1.0
        x = convolve(x, h)
    elif kind == "telefon":
        x = np.tanh(3 * band(x, 350, 3300)) / 3
    rms = float(np.sqrt(np.mean(x**2))) or 1.0
    return x / rms * 10 ** (rng.uniform(-26, -19) / 20)


def music(n: int, rng: np.random.Generator) -> np.ndarray:
    t = np.arange(n) / SR
    out = np.zeros(n)
    root = rng.uniform(98, 196)
    bar = rng.uniform(1.6, 2.8)
    for i in range(int(t[-1] / bar) + 1):
        a, b = int(i * bar * SR), min(n, int((i + 1) * bar * SR))
        tt = t[a:b] - t[a]
        env = np.minimum(1, tt / 0.08) * np.exp(-tt / bar)
        base = root * 2 ** (rng.choice([0, 3, 5, 7, 8]) / 12)
        for ratio in (1, 1.2, 1.5, 2, 3):
            for harm in range(1, 5):
                out[a:b] += env * np.sin(2 * np.pi * base * ratio * harm * tt) / harm**1.5
    return out / (np.sqrt(np.mean(out**2)) or 1)


def effects(n: int, rng: np.random.Generator) -> np.ndarray:
    out = band(rng.standard_normal(n), 60, rng.uniform(500, 3000))  # Wind/Regen
    out *= 0.4 + 0.3 * np.sin(2 * np.pi * np.arange(n) / SR / rng.uniform(4, 9))
    for _ in range(int(n / SR / 4)):  # Schläge, Schritte, Türen
        a = int(rng.integers(0, max(1, n - SR)))
        m = int(rng.uniform(0.05, 0.4) * SR)
        out[a : a + m] += rng.uniform(1, 4) * rng.standard_normal(m) * np.exp(-np.arange(m) / m * 6)
    return out / (np.sqrt(np.mean(out**2)) or 1)


def write_wav(path: Path, x: np.ndarray) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())


def episode(root: str, out: str, cast_name: str, index: int, minutes: float, seed: int) -> list[dict]:
    rng = np.random.default_rng([seed, index, len(cast_name)])
    cast = CASTS[cast_name]
    names = list(cast)
    # Feste Hauptbesetzung in allen Folgen, dazu wechselnde Nebenrollen mit nur wenigen Sätzen
    main, side = names[:4], names[4:]
    guests = [str(x) for x in rng.choice(side, size=min(5, len(side)), replace=False)]
    weights = {main[0]: 0.34, **dict.fromkeys(main[1:], 0.14), **dict.fromkeys(guests, 0.048)}
    who = list(weights)
    p = np.array([weights[w] for w in who])
    n = int(minutes * 60 * SR)
    speech = np.zeros(n)
    rows: list[tuple[float, float, str]] = []
    t, prev = 0.8, ""
    while t < minutes * 60 - 12:
        name = str(rng.choice(who, p=p / p.sum()))
        if name == prev and rng.random() < 0.7:
            continue
        model, sid = cast[name][int(rng.integers(len(cast[name])))]
        texts = DE if "de_DE" in model else EN
        text = " ".join(texts[int(i)] for i in rng.integers(0, len(texts), size=int(rng.integers(1, 3))))
        raw, rate = say(Path(root), model, sid, float(rng.uniform(0.9, 1.15)), text)
        x = treat(resample(raw, rate, SR), rng)
        # Ränder ohne Sprache abschneiden, damit die RTTM-Zeiten stimmen
        loud = np.flatnonzero(np.abs(x) > 0.02 * np.abs(x).max())
        x = x[loud[0] : loud[-1] + 1]
        if rows and prev != name and rng.random() < 0.08:  # Ins-Wort-Fallen
            t = max(rows[-1][0] + 0.3, rows[-1][1] - float(rng.uniform(0.4, 1.4)))
        a = int(t * SR)
        x = x[: n - a]
        speech[a : a + x.size] += x
        rows.append((t, t + x.size / SR, name))
        t = max(r[1] for r in rows[-2:]) + float(rng.choice([0.15, 0.4, 0.9, 2.5], p=[0.3, 0.4, 0.2, 0.1]))
        prev = name
    # Szenenweise Musik/Geräusche mit wechselndem Abstand zur Sprache
    bed = np.zeros(n)
    a = 0
    while a < n:
        b = min(n, a + int(rng.uniform(20, 60) * SR))
        kind = rng.choice(["still", "musik", "effekte", "beides"], p=[0.25, 0.3, 0.25, 0.2])
        level = 10 ** ((-22 - rng.uniform(4, 18)) / 20)
        if b - a > SR and kind in ("musik", "beides"):
            bed[a:b] += level * music(b - a, rng)
        if b - a > SR and kind in ("effekte", "beides"):
            bed[a:b] += level * effects(b - a, rng)
        a = b
    noise = 10 ** (-65 / 20) * rng.standard_normal(n)
    entries = []
    for cond, mix in (("trocken", speech + noise), ("mischung", speech + bed + noise)):
        eid = f"{cast_name}-{cond}-{index + 1}"
        write_wav(Path(out) / f"{eid}.wav", mix)
        (Path(out) / f"{eid}.rttm").write_text(
            "".join(f"SPEAKER {eid} 1 {a:.3f} {b - a:.3f} <NA> <NA> {who} <NA> <NA>\n" for a, b, who in rows)
        )
        entries.append(
            {
                "id": eid,
                "audio": f"{eid}.wav",
                "rttm": f"{eid}.rttm",
                "series": f"{cast_name}-{cond}",
                "expected_speakers": len({r[2] for r in rows}),
            }
        )
    return entries


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tts-dir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--episodes", type=int, default=3)
    ap.add_argument("--minutes", type=float, default=8.0)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--workers", type=int, default=2)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    with ProcessPoolExecutor(a.workers) as pool:
        futs = [
            pool.submit(episode, a.tts_dir, a.out, c, i, a.minutes, a.seed)
            for c in CASTS
            for i in range(a.episodes)
        ]
        entries = [e for f in futs for e in f.result()]
    for c in CASTS:
        items = [e for e in entries if e["id"].startswith(c)]
        (out / f"{c}.json").write_text(json.dumps({"episodes": items}, ensure_ascii=False, indent=1))
        print(f"{c}: {len(items)} Dateien")


if __name__ == "__main__":
    main()
