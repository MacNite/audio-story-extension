"""Montage: verlustfreie Arbeitskopien und samplegenaues Einfügen in die fertige Sprachmischung.

Die Einfügungen werden nie gemischt, gekürzt, geblendet, abgesenkt oder in der Lautheit verändert. Nur die
Umrechnung ins Exportformat (Abtastrate, Stereo, 16 Bit) ist nötig, damit alles in eine Datei passt.
"""

from __future__ import annotations

import hashlib
import json
import re
import struct
from collections.abc import Callable
from itertools import pairwise
from pathlib import Path
from typing import Any, BinaryIO

import numpy as np

from .. import storage
from ..config import get_settings
from ..errors import UserFacingError
from ..services import production as prod

PCM_VERSION = 1  # erhöhen, wenn sich die Umrechnung ändert
MONTAGE_VERSION = 1  # erhöhen, wenn sich die Montage hörbar ändert
FRAME = 4  # Stereo, 16 Bit
TAIL_S = 0.35  # Ausklang nach dem letzten Satz, bevor am Kapitelende eingefügt wird
EDGE_FADE_S = 0.008  # nur Sprachmischung, nur innerhalb der Pause – verhindert Knackser
_PEAK = re.compile(r"Peak level dB:\s*(-?[\d.]+|-?inf|nan)")
Abort = Callable[[], None] | None


# ---------------------------------------------------------------------------
# WAV (RIFF und RF64) – das wave-Modul liest und schreibt keine Dateien über 4 GiB
# ---------------------------------------------------------------------------
def open_pcm(path: Path) -> tuple[BinaryIO, int, int]:
    """Öffnet eine Stereo-16-Bit-WAV und liefert (Datei am Datenbeginn, Frames, Abtastrate)."""
    f = open(path, "rb")  # noqa: SIM115 – der Aufrufer schließt
    try:
        head = f.read(12)
        if head[:4] not in (b"RIFF", b"RF64") or head[8:12] != b"WAVE":
            raise UserFacingError("Zwischendatei ist keine gültige WAV-Datei.", "Produktion erneut starten.")
        rate = 0
        long_size: int | None = None
        while True:
            chunk = f.read(8)
            if len(chunk) < 8:
                raise UserFacingError("Zwischendatei ist unvollständig.", "Produktion erneut starten.")
            cid, size = chunk[:4], struct.unpack("<I", chunk[4:])[0]
            if cid == b"data":
                start = f.tell()
                available = path.stat().st_size - start
                want = long_size if size == 0xFFFFFFFF and long_size is not None else size
                return f, min(want, available) // FRAME, rate
            body = f.read(size + (size & 1))
            if cid == b"ds64":
                long_size = struct.unpack("<Q", body[8:16])[0]
            elif cid == b"fmt ":
                _tag, channels, rate = struct.unpack("<HHI", body[:8])
                bits = struct.unpack("<H", body[14:16])[0]
                if channels != 2 or bits != 16:
                    raise UserFacingError("Zwischendatei hat ein falsches Format.")
    except BaseException:
        f.close()
        raise


def write_header(f: BinaryIO, frames: int, rate: int) -> None:
    size = frames * FRAME
    fmt = struct.pack("<4sIHHIIHH", b"fmt ", 16, 1, 2, rate, rate * FRAME, FRAME, 16)
    if size + 36 < 0xFFFFFFFF:
        f.write(struct.pack("<4sI4s", b"RIFF", size + 36, b"WAVE") + fmt + struct.pack("<4sI", b"data", size))
        return
    ds64 = struct.pack("<4sIQQQI", b"ds64", 28, size + 72, size, frames, 0)
    f.write(struct.pack("<4sI4s", b"RF64", 0xFFFFFFFF, b"WAVE") + ds64 + fmt)
    f.write(struct.pack("<4sI", b"data", 0xFFFFFFFF))


# ---------------------------------------------------------------------------
# Arbeitskopie
# ---------------------------------------------------------------------------
def pcm_path(project_id: str, sha256: str, rate: int | None = None) -> Path:
    rate = rate or get_settings().export_sample_rate
    if not re.fullmatch(r"[0-9a-f]{64}", sha256):
        raise UserFacingError("Ungültige Prüfsumme.")
    folder = storage.project_dir(project_id) / "renders" / "inserts"
    return folder / f"{sha256}-{rate}-v{PCM_VERSION}.wav"


def convert(src: Path, dst: Path, channels: int, abort: Abort = None) -> float | None:
    """Vollständige Umrechnung ins Exportformat; liefert den Spitzenpegel in dBFS.

    Mono wird mit vollem Pegel auf beide Kanäle gelegt (keine 3 dB Verlust durch Panorama-Gesetze).
    """
    rate = get_settings().export_sample_rate
    layout = "pan=stereo|c0=c0|c1=c0" if channels == 1 else "aformat=channel_layouts=stereo"
    chain = f"aformat=sample_fmts=fltp,{layout},aresample={rate},astats=measure_perchannel=none"
    with storage.atomic_path(dst) as tmp:
        log = prod._ffmpeg(
            [
                *("ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-v", "info", "-y", "-i", str(src)),
                *("-map", "0:a:0", "-map_metadata", "-1", "-map_chapters", "-1", "-af", chain),
                *("-ar", str(rate), "-c:a", "pcm_s16le", "-rf64", "auto", "-f", "wav", str(tmp)),
            ],
            abort=abort,
        )
    m = _PEAK.findall(log)
    return float(m[-1]) if m and re.fullmatch(r"-?[\d.]+", m[-1]) else None


def pcm_frames(path: Path) -> int:
    f, frames, _rate = open_pcm(path)
    f.close()
    return frames


def ensure_pcm(project_id: str, item: dict[str, Any], abort: Abort = None) -> Path:
    """Arbeitskopie einer eingefrorenen Einfügung (aus dem Zwischenspeicher oder neu umgerechnet)."""
    dst = pcm_path(project_id, item["sha256"])
    if not dst.is_file():
        src = storage.resolve(item["stored_path"])
        storage.require_free_space(int(float(item["duration_s"] or 0) * 192_000))
        convert(src, dst, int(item["channels"] or 2), abort)
    return dst


def verify_original(item: dict[str, Any]) -> None:
    """Das Original muss genau die beim Start festgehaltene Datei sein."""
    title = str(item.get("title") or "Audioressource")[:80]
    try:
        path = storage.resolve(item["stored_path"])
        ok = path.is_file() and storage.sha256_file(path) == item["sha256"]
    except (OSError, storage.StorageError):
        ok = False
    if not ok:
        raise UserFacingError(
            f"Audioressource „{title}“ fehlt oder wurde verändert.",
            "Die Datei in Schritt 1 erneut hochladen (oder in Schritt 7 ausschließen) und eine neue "
            "Produktion starten. Der letzte gültige Export bleibt erhalten.",
        )


# ---------------------------------------------------------------------------
# Montage eines Kapitels
# ---------------------------------------------------------------------------
def cut_points(layout: dict[str, Any], frames: int, rate: int) -> list[int]:
    """Schnittstellen in der Sprachmischung: vor Block 0, zwischen den Blöcken, nach dem letzten Block.

    Immer in der Mitte der Pause zwischen zwei Blöcken – nie innerhalb gesprochener Sätze."""
    blocks = layout.get("blocks") or []
    if not blocks:
        return [0]
    pts = [float(blocks[0]["start"]) / 2]
    for a, b in pairwise(blocks):
        pts.append((float(a["end"]) + float(b["start"])) / 2)
    pts.append(float(blocks[-1]["end"]) + TAIL_S)
    out: list[int] = []
    for p in pts:
        out.append(min(frames, max(round(p * rate), out[-1] if out else 0)))
    return out


def gap_index(item: dict[str, Any], sids: list[str]) -> int:
    """Lücke, in die eine Einfügung im Kapitelinneren gehört (0 = vor dem ersten Block)."""
    try:
        i = sids.index(item["block_sid"])
    except ValueError:
        raise UserFacingError(
            f"Die Platzierung von „{str(item.get('title'))[:80]}“ passt nicht zur Sprachfassung.",
            "Eine neue Produktion starten.",
        ) from None
    return i if item["pos"] == "before" else i + 1


def _copy(
    src: BinaryIO, dst: BinaryIO, frames: int, abort: Abort, fade_in: int = 0, fade_out: int = 0
) -> None:
    done = 0
    while done < frames:
        if abort:
            abort()
        n = min(1 << 18, frames - done)
        raw = src.read(n * FRAME)
        if len(raw) < n * FRAME:
            raise UserFacingError("Zwischendatei ist unvollständig.", "Produktion erneut starten.")
        if (fade_in and done < fade_in) or (fade_out and done + n > frames - fade_out):
            x = np.frombuffer(raw, dtype="<i2").reshape(-1, 2).astype(np.float32)
            idx = np.arange(done, done + n, dtype=np.float32)
            g = np.ones(n, dtype=np.float32)
            if fade_in:
                g = np.minimum(g, idx / fade_in)
            if fade_out:
                g = np.minimum(g, (frames - 1 - idx) / fade_out)
            raw = np.rint(x * g[:, None]).astype("<i2").tobytes()
        dst.write(raw)
        done += n


def assemble(
    narration: Path,
    layout: dict[str, Any],
    items: list[dict[str, Any]],
    pcm: dict[str, Path],
    out: Path,
    abort: Abort = None,
) -> list[dict[str, Any]]:
    """Fügt die Einfügungen eines Kapitels in dessen fertige Sprachmischung ein (streamend).

    Reihenfolge = Reihenfolge der Liste je Position. Liefert Startzeit und Dauer jeder Einfügung."""
    f, total, rate = open_pcm(narration)
    spans: list[dict[str, Any]] = []
    with f:
        base = f.tell()
        sids = [b["stable_id"] for b in layout.get("blocks") or []]
        cuts = cut_points(layout, total, rate)
        inner: dict[int, list[dict[str, Any]]] = {}
        for it in items:
            if it["pos"] in ("before", "after"):
                inner.setdefault(gap_index(it, sids), []).append(it)
        lengths = {sha: pcm_frames(p) for sha, p in pcm.items()}
        frames = total + sum(lengths[it["sha256"]] for it in items)
        storage.require_free_space(frames * FRAME)
        with storage.atomic_path(out) as tmp, open(tmp, "wb") as w:
            write_header(w, frames, rate)
            at = 0

            def insert(it: dict[str, Any]) -> None:
                nonlocal at
                g, n, r = open_pcm(pcm[it["sha256"]])
                with g:
                    if r != rate:
                        raise UserFacingError("Arbeitskopie hat eine falsche Abtastrate.")
                    _copy(g, w, n, abort)
                spans.append({"key": it["key"], "start": at / rate, "duration": n / rate})
                at += n

            def fade(k: int) -> int:
                """Blendlänge an Schnitt ``k`` – höchstens die halbe Pause, nie in Sprache hinein."""
                blocks = layout["blocks"]
                left = float(blocks[k - 1]["end"]) if k else 0.0
                right = float(blocks[k]["start"]) if k < len(blocks) else total / rate
                room = min(cuts[k] / rate - left, right - cuts[k] / rate)
                return max(0, int(min(EDGE_FADE_S, room) * rate))

            for it in items:
                if it["pos"] == "pre":
                    insert(it)
            pos = 0
            lead = 0
            for k in sorted(inner):
                n = cuts[k] - pos
                out_fade = fade(k)
                f.seek(base + pos * FRAME)
                _copy(f, w, n, abort, lead, out_fade)
                at += n
                for it in inner[k]:
                    insert(it)
                pos, lead = cuts[k], out_fade
            f.seek(base + pos * FRAME)
            _copy(f, w, total - pos, abort, lead, 0)
            at += total - pos
            for it in items:
                if it["pos"] == "post":
                    insert(it)
    return spans


def fingerprint(narration_fp: str, items: list[dict[str, Any]]) -> str:
    payload = {
        "v": [MONTAGE_VERSION, PCM_VERSION, get_settings().export_sample_rate],
        "narration": narration_fp,
        "items": [[i["pos"], i.get("block_sid"), i["sha256"]] for i in items],
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def layout_path(wav: Path) -> Path:
    return wav.with_suffix(".layout.json")


def write_layout(wav: Path, res: dict[str, Any]) -> None:
    storage.atomic_write_json(layout_path(wav), {"duration": res["duration"], "blocks": res["blocks"]})


def read_layout(wav: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(layout_path(wav).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) and isinstance(data.get("blocks"), list) else None
    except (OSError, ValueError):
        return None


def chapter_items(inserts: dict[str, Any] | None, chapter_sid: str) -> list[dict[str, Any]]:
    return [i for i in (inserts or {}).get("items", []) if i.get("chapter_sid") == chapter_sid]


def concat(parts: list[Path], out: Path, gap_s: float, abort: Abort = None) -> None:
    """Hängt Kapitelteile mit Pause aneinander (nur Vorschau; Exporte nutzen ``export_all``)."""
    rate = get_settings().export_sample_rate
    gap = round(gap_s * rate)
    frames = sum(pcm_frames(p) for p in parts) + gap * (len(parts) - 1)
    with storage.atomic_path(out) as tmp, open(tmp, "wb") as w:
        write_header(w, frames, rate)
        for i, p in enumerate(parts):
            if i:
                w.write(b"\x00" * (gap * FRAME))
            f, n, _rate = open_pcm(p)
            with f:
                _copy(f, w, n, abort)
