"""Experimentelle Trennung von Dialog und Musik/Geräuschen (Spleeter 2 Stems über sherpa-onnx, nur CPU).

Arbeitet abschnittsweise über FFmpeg-Pipes: Der Speicherbedarf hängt nicht von der Dateilänge ab und die
Zeitachse bleibt mit dem Original identisch. Ausgabe ist eine 16-kHz-Mono-Datei nur für die Analyse.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import numpy as np

from .. import audio
from ..config import get_settings
from ..errors import EngineUnavailable, UserFacingError
from .base import ProgressCb
from .catalog import SEPARATION, spec_installed

SR = 44100
BODY = 20 * SR  # je Schritt neu ausgegebener Abschnitt
PAD = SR  # Zusammenhang an beiden Seiten, wird verworfen


def _separator() -> Any:
    if not spec_installed(SEPARATION)[0]:
        raise EngineUnavailable(
            "Das Modell für die Dialogspur ist nicht installiert.",
            f"Lade in der Einrichtung „{SEPARATION.label}“ oder analysiere ohne Dialogspur.",
        )
    try:
        import sherpa_onnx as so
    except ImportError as exc:
        raise EngineUnavailable(
            "sherpa-onnx ist in diesem Container nicht installiert.",
            "Die Dialogspur entsteht im Container „worker-asr“.",
        ) from exc
    vocals, rest = (str(get_settings().sherpa_dir / f) for f in SEPARATION.files)
    return so.OfflineSourceSeparation(
        so.OfflineSourceSeparationConfig(
            model=so.OfflineSourceSeparationModelConfig(
                spleeter=so.OfflineSourceSeparationSpleeterModelConfig(vocals=vocals, accompaniment=rest),
                num_threads=get_settings().cpu_threads,
            )
        )
    )


def separate_file(source: Path, target: Path, *, progress: ProgressCb | None = None) -> None:
    if get_settings().test_mode:
        audio.make_analysis(source, target)  # Testmodus: gleiche Zeitachse, keine Trennung
        if progress:
            progress(1.0)
        return
    engine = _separator()
    total = max(1.0, float(audio.probe(source)["duration"])) * SR
    base = ["ffmpeg", "-nostdin", "-v", "error"]
    raw = ["-f", "f32le", "-ar", str(SR)]
    reader = subprocess.Popen(
        [*base, "-i", str(source), "-map", "0:a:0", "-ac", "2", *raw, "-"], stdout=subprocess.PIPE
    )
    writer = subprocess.Popen(
        [
            *base,
            "-y",
            *raw,
            "-ac",
            "1",
            "-i",
            "-",
            "-ar",
            "16000",
            "-c:a",
            "pcm_s16le",
            "-f",
            "wav",
            str(target),
        ],
        stdin=subprocess.PIPE,
    )
    assert reader.stdout and writer.stdin
    try:
        # Puffer = [Zusammenhang davor | neuer Abschnitt | Zusammenhang danach]
        buf = np.zeros((PAD, 2), dtype=np.float32)
        done, more = 0, True
        while more:
            want = PAD + BODY + PAD - len(buf)
            data = reader.stdout.read(want * 8)
            fresh = np.frombuffer(data[: len(data) // 8 * 8], dtype=np.float32).reshape(-1, 2)
            more = len(fresh) == want
            buf = np.concatenate([buf, fresh])
            end = PAD + BODY if more else len(buf)
            if end <= PAD:
                break
            out = np.zeros(len(buf), dtype=np.float32)
            stems = engine.process(SR, np.ascontiguousarray(buf.T)).stems
            voice = np.asarray(stems[0].data, dtype=np.float32).mean(axis=0)
            n = min(len(voice), len(out))
            out[:n] = voice[:n]
            writer.stdin.write(np.nan_to_num(out[PAD:end]).tobytes())
            done += end - PAD
            buf = buf[BODY:]
            if progress:
                progress(min(1.0, done / total))
        writer.stdin.close()
        if reader.wait(60) or writer.wait(600):
            raise UserFacingError(
                "Die Dialogspur konnte nicht erzeugt werden.",
                "Prüfe die Quelldatei oder analysiere ohne Dialogspur.",
            )
    finally:
        for p in (reader, writer):
            if p.poll() is None:
                p.kill()
                p.wait()
