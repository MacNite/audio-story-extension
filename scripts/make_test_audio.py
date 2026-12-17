#!/usr/bin/env python3
"""Erzeugt zwei kurze deutsche Testquellen aus eigenen Texten mit synthetischen Stimmen (espeak-ng).

* Buch A „Der Leuchtturm von Sandvik“ – M4B mit zwei Kapiteln, Stimmen: Erzähler, Lena
* Buch B „Nebel über Sandvik“       – MP3 ohne Kapitel, Stimmen: Erzähler (dieselbe Stimme), Kapitän

Die tatsächlichen Äußerungen inkl. Zeitstempeln werden als Metadaten-Tag
`hoerwerk_test_transcript` eingebettet. Nur der Testmodus von Hörwerk liest diesen Tag
(deterministische Test-Transkription). Es werden keine fremden Aufnahmen verwendet.

Aufruf:  python3 scripts/make_test_audio.py [Zielordner]   (Standard: testdata/generated)
Benötigt: espeak-ng, ffmpeg
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

SR = 22050
VOICES = {
    "Erzähler": ["-v", "de+m3", "-p", "35", "-s", "150"],
    "Lena": ["-v", "de+f2", "-p", "75", "-s", "155"],
    "Kapitän": ["-v", "de+m1", "-p", "5", "-s", "135"],
}

BOOK_A = {
    "title": "Der Leuchtturm von Sandvik",
    "file": "buch-a-leuchtturm.m4b",
    "chapters": [
        (
            "Kapitel 1: Die Ankunft",
            [
                (
                    "Erzähler",
                    "Als Lena an einem windigen Morgen in Sandvik ankam, lag der alte Leuchtturm noch im Nebel.",
                ),
                ("Lena", "Hier also hat mein Großvater gelebt. Es riecht nach Salz und nach Regen."),
                (
                    "Erzähler",
                    "Sie stieg die steinerne Treppe hinauf und fand eine Tür, die nur angelehnt war.",
                ),
                ("Lena", "Hallo? Ist hier jemand? Ich bin Lena, die Enkelin von Johann."),
            ],
        ),
        (
            "Kapitel 2: Das Logbuch",
            [
                (
                    "Erzähler",
                    "Im obersten Raum lag ein ledernes Logbuch auf dem Tisch, aufgeschlagen bei einem Datum im Herbst.",
                ),
                ("Lena", "Achtzehnter Oktober. Das Licht ist wieder ausgegangen, und niemand weiß, warum."),
                (
                    "Erzähler",
                    "Draußen schlug eine Möwe gegen das Glas, und Lena klappte das Buch erschrocken zu.",
                ),
            ],
        ),
    ],
}

BOOK_B = {
    "title": "Nebel über Sandvik",
    "file": "buch-b-nebel.mp3",
    "chapters": [
        (
            "Nebel über Sandvik",
            [
                (
                    "Erzähler",
                    "Drei Wochen später kehrte der Kapitän der Fähre zum ersten Mal seit Jahren in den Hafen zurück.",
                ),
                (
                    "Kapitän",
                    "Ich habe Johann gekannt. Er hat nie über das Licht gesprochen, nicht ein einziges Mal.",
                ),
                ("Erzähler", "Der Kapitän sah lange zum Leuchtturm hinüber, als erwarte er ein Zeichen."),
                ("Kapitän", "Wenn das Licht heute Nacht brennt, dann fahren wir hinaus. Nicht vorher."),
            ],
        ),
    ],
}

GAP_S = 0.7


def run(cmd: list[str]) -> None:
    subprocess.run(cmd, check=True, capture_output=True)


def say(text: str, voice: str, out: Path) -> None:
    run(["espeak-ng", *VOICES[voice], "-w", str(out), text])
    # einheitlich 22,05 kHz mono
    tmp = out.with_suffix(".r.wav")
    run(["ffmpeg", "-v", "error", "-y", "-i", str(out), "-ar", str(SR), "-ac", "1", str(tmp)])
    tmp.replace(out)


def wav_seconds(p: Path) -> float:
    with wave.open(str(p)) as w:
        return w.getnframes() / w.getframerate()


def build(book: dict, outdir: Path, work: Path) -> Path:
    parts: list[Path] = []
    utterances = []
    chapters = []
    t = 0.0
    silence = work / "silence.wav"
    if not silence.exists():
        run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                f"anullsrc=r={SR}:cl=mono",
                "-t",
                str(GAP_S),
                str(silence),
            ]
        )
    n = 0
    for ch_title, lines in book["chapters"]:
        ch_start = t
        for speaker, text in lines:
            n += 1
            p = work / f"{book['file']}-{n:03d}.wav"
            say(text, speaker, p)
            d = wav_seconds(p)
            utterances.append(
                {
                    "start": round(t, 3),
                    "end": round(t + d, 3),
                    "text": text,
                    "speaker": speaker,
                    "uncertain": [1] if n == 2 else [],
                }
            )
            parts += [p, silence]
            t += d + GAP_S
        chapters.append((ch_title, ch_start, t))
    listing = work / f"{book['file']}.txt"
    listing.write_text("".join(f"file '{p.as_posix()}'\n" for p in parts))
    joined = work / f"{book['file']}.wav"
    run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(listing),
            "-c",
            "copy",
            str(joined),
        ]
    )
    meta = work / f"{book['file']}.ffmeta"
    lines = [
        ";FFMETADATA1",
        f"title={book['title']}",
        "artist=Hörwerk Testdaten (synthetisch)",
        "comment=Synthetische Testsprache aus eigenen Texten",
    ]
    if len(chapters) > 1:
        for title, a, b in chapters:
            lines += [
                "[CHAPTER]",
                "TIMEBASE=1/1000",
                f"START={int(a * 1000)}",
                f"END={int(b * 1000)}",
                f"title={title}",
            ]
    meta.write_text("\n".join(lines) + "\n")
    transcript = json.dumps({"utterances": utterances}, ensure_ascii=False)
    out = outdir / book["file"]
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-y",
        "-i",
        str(joined),
        "-i",
        str(meta),
        "-map",
        "0:a",
        "-map_metadata",
        "1",
        "-metadata",
        f"hoerwerk_test_transcript={transcript}",
    ]
    if out.suffix == ".m4b":
        cmd += ["-c:a", "aac", "-b:a", "64k", "-movflags", "+use_metadata_tags", "-f", "mp4"]
    else:
        cmd += ["-c:a", "libmp3lame", "-b:a", "64k", "-id3v2_version", "3"]
    run([*cmd, str(out)])
    (outdir / (book["file"] + ".json")).write_text(
        json.dumps(
            {"title": book["title"], "chapters": [c[0] for c in chapters], "utterances": utterances},
            ensure_ascii=False,
            indent=1,
        )
    )
    return out


def main() -> None:
    for tool in ("espeak-ng", "ffmpeg"):
        if shutil.which(tool) is None:
            sys.exit(f"{tool} fehlt (z. B. `sudo apt-get install -y espeak-ng ffmpeg`).")
    outdir = Path(sys.argv[1] if len(sys.argv) > 1 else "testdata/generated")
    outdir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as td:
        for book in (BOOK_A, BOOK_B):
            print(build(book, outdir, Path(td)))
    # Hörprobe mit schlechter Qualität für Warnungstests (übersteuert)
    clip = outdir / "stoerung.wav"
    run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=220:duration=3",
            "-af",
            "volume=30dB",
            "-ar",
            str(SR),
            str(clip),
        ]
    )
    print(clip)


if __name__ == "__main__":
    main()
