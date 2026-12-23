"""Messlauf der Sprechererkennung: ``python -m hoerwerk speaker-eval --manifest …`` (siehe Doku).

Rechnet nur lokal, braucht keine Datenbank und schreibt ausschließlich Kennzahlen und Zeitmarken – nie
Audio oder Text. Ein Manifest beschreibt die Folgen, die Pfade gelten relativ zur Manifestdatei::

    {"episodes": [{"id": "folge1", "audio": "folge1.wav", "rttm": "folge1.rttm", "series": "a"}]}

Gleiche Sprechernamen in den RTTM-Dateien einer Serie bedeuten dieselbe Person.
"""

from __future__ import annotations

import argparse
import json
import resource
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from itertools import combinations, product
from pathlib import Path
from statistics import mean
from typing import Any

import numpy as np

from ..services import acoustics as ac
from . import legacy, metrics

WINDOW = 1800.0


def _reader(path: Path) -> tuple[Any, float]:
    import wave

    from .. import audio

    with wave.open(str(path), "rb") as w:
        if w.getframerate() != ac.SR:
            raise SystemExit(f"{path.name}: bitte als WAV mit 16 kHz bereitstellen (siehe Doku).")
        duration = w.getnframes() / w.getframerate()
    return (lambda a, b: audio.read_wav(path, a, b)[0]), duration


def _measure(job: tuple[dict[str, Any], str, bool]) -> dict[str, Any]:
    """Rechenintensiver Teil einer Folge: Passagen und Stimmabdrücke."""
    from ..engines import get_diarizer

    ep, key, old = job
    read, duration = _reader(Path(ep["audio"]))
    dia = get_diarizer(key)
    t = time.monotonic()
    if old:
        found = legacy.analyze(dia, read, duration, WINDOW)
        out: dict[str, Any] = {"clusters": found}
    else:
        turns: list[ac.VoiceTurn] = []
        a = 0.0
        while a < duration:
            b = min(duration, a + WINDOW)
            turns += ac.describe_window(dia, read(a, b), a)
            a = b
        out = {"turns": turns}
    return {
        **out,
        "id": ep["id"],
        "duration": duration,
        "seconds": time.monotonic() - t,
        "peak_mb": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024,
    }


def _hypothesis(m: dict[str, Any], profile: ac.Profile) -> tuple[metrics.Turns, dict[str, Any]]:
    if "clusters" in m:
        cl = m["clusters"]
        return [(a, b, str(k)) for k, c in enumerate(cl) for a, b in c["turns"]], {
            str(k): c for k, c in enumerate(cl)
        }
    g = ac.group_turns(m["turns"], profile, WINDOW)
    hyp = [(t.start, t.end, str(k)) for t, k in zip(m["turns"], g.labels, strict=True) if k is not None]
    voices = {}
    for k, grp in enumerate(g.groups):
        picked = ac.pick_samples([m["turns"][i] for i in grp.turns if not g.uncertain[i]])
        vec = ac.centroid([t.vector for t in picked if t.vector is not None], [t.weight for t in picked])
        voices[str(k)] = {"vec": vec, "seconds": grp.seconds, "picked": picked}
    return hyp, voices


def _links(eps: list[dict[str, Any]], voices: dict[str, dict[str, Any]], p: ac.Profile, old: bool) -> Any:
    """Vorschläge zwischen Folgen: (zuverlässig, alle)."""
    strong, every = [], []
    for a, b in combinations([e["id"] for e in eps], 2):
        for (i, x), (j, y) in product(voices[a].items(), voices[b].items()):
            if old:
                if legacy.similar(x, y):
                    every.append(((a, i), (b, j)))
                continue
            sim = ac._dot(x["vec"], y["vec"])
            if sim >= p.review:
                every.append(((a, i), (b, j)))
                if sim >= p.reliable and min(x["seconds"], y["seconds"]) >= ac.SMALL_GROUP_SECONDS:
                    strong.append(((a, i), (b, j)))
    return strong, every


def _score(eps: list[dict[str, Any]], measured: dict[str, dict[str, Any]], p: ac.Profile) -> dict[str, Any]:
    rows, voices, owners = [], {}, {}
    for ep in eps:
        m = measured[ep["id"]]
        hyp, voices[ep["id"]] = _hypothesis(m, p)
        r = metrics.evaluate(ep["truth"], hyp)
        owners[ep["id"]] = r.pop("owners")
        rows.append(
            {"id": ep["id"], **r, "rtf": m["seconds"] / m["duration"], "peak_mb": m["peak_mb"], "hyp": hyp}
        )
    old = "clusters" in next(iter(measured.values()))
    series: dict[str, list[dict[str, Any]]] = {}
    for ep in eps:
        series.setdefault(ep.get("series", ""), []).append(ep)
    tot = {"reliable": [0, 0, 0], "all": [0, 0, 0]}
    for group in series.values():
        own = {e["id"]: owners[e["id"]] for e in group}
        for name, links in zip(("reliable", "all"), _links(group, voices, p, old), strict=True):
            q = metrics.link_quality(own, links)
            for k, key in enumerate(("links", "correct", "possible")):
                tot[name][k] += q[key]
    keys = ("der", "miss", "false_alarm", "confusion", "rtf")
    summary: dict[str, Any] = {k: round(mean(r[k] for r in rows), 4) for k in keys}
    summary |= {k: sum(r[k] for r in rows) for k in ("fragments", "lost_speakers", "edits")}
    summary["count_error_abs"] = round(mean(abs(r["count_error"]) for r in rows), 2)
    summary["peak_mb"] = round(max(r["peak_mb"] for r in rows))
    for name, (n, ok, possible) in tot.items():
        summary[f"cross_{name}"] = {
            "links": n,
            "precision": round(ok / n, 3) if n else None,
            "recall": round(ok / possible, 3) if possible else None,
        }
    return {"summary": summary, "episodes": rows, "voices": voices, "owners": owners}


def _sweep(eps: list[dict[str, Any]], measured: dict[str, dict[str, Any]], base: ac.Profile) -> None:
    """Gitter für neue Modelle: Zahl der Handgriffe, dann DER; dazu die Verteilung der Ähnlichkeiten."""
    found = []
    for c, a in product(np.arange(0.35, 0.66, 0.05), (0.2, 0.25, 0.3, 0.35, 0.4)):
        p = replace(base, cluster=round(float(c), 2), absorb=a)
        s = _score(eps, measured, p)["summary"]
        found.append((s["edits"], s["der"], p.cluster, a, s["fragments"], s["lost_speakers"]))
    print("Schwellen: Handgriffe  DER  Gruppieren  Zuschlagen  Zersplittert  Verloren")
    for row in sorted(found)[:8]:
        edits, der, c, a, frag, lost = row
        print(f"  {edits:4d}  {der:.3f}  {c:.2f}  {a:.2f}  {frag}  {lost}")
    p = replace(base, cluster=sorted(found)[0][2], absorb=sorted(found)[0][3])
    r = _score(eps, measured, p)
    same: list[float] = []
    diff: list[float] = []
    pure: list[float] = []
    mixed: list[float] = []
    truth = {e["id"]: e["truth"] for e in eps}
    for a, b in combinations([e["id"] for e in eps], 2):
        for (i, x), (j, y) in product(r["voices"][a].items(), r["voices"][b].items()):
            pa, pb = r["owners"][a].get(i), r["owners"][b].get(j)
            if pa and pb and min(x["seconds"], y["seconds"]) >= ac.SMALL_GROUP_SECONDS:
                (same if pa == pb else diff).append(ac._dot(x["vec"], y["vec"]))
    for eid, vs in r["voices"].items():
        real: dict[str, list[ac.VoiceTurn]] = {}
        for v in vs.values():
            if (t := _halves(v["picked"])) is not None:
                pure.append(t)
            for turn in v["picked"]:
                who = _speaking(truth[eid], turn)
                real.setdefault(who, []).append(turn)
        for x, y in combinations(real.values(), 2):
            if (t := _halves(x[:8] + y[:8])) is not None:
                mixed.append(t)
    for name, vals in (("gleich", same), ("verschieden", diff), ("Hälften rein", pure), ("gemischt", mixed)):
        if vals:
            q = np.percentile(vals, [0, 5, 10, 50, 90, 95, 99, 100]).round(2)
            print(f"  Ähnlichkeit {name:13s} n={len(vals):4d}  min/5/10/50/90/95/99/max {q.tolist()}")


def _speaking(truth: metrics.Turns, turn: ac.VoiceTurn) -> str:
    """Wer in dieser Passage laut Wahrheit am längsten spricht."""
    return max(truth, key=lambda q: min(q[1], turn.end) - max(q[0], turn.start))[2]


def _halves(turns: list[ac.VoiceTurn]) -> float | None:
    vec = [t.vector for t in turns if t.vector is not None]
    if len(vec) < 4:
        return None
    r = ac.two_way(vec, [t.weight for t in turns if t.vector is not None])
    return r[2] if r and min(len(r[0]), len(r[1])) >= 2 else None


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="hoerwerk speaker-eval", description=__doc__)
    ap.add_argument("--manifest", type=Path, required=True)
    ap.add_argument("--models", default="wespeaker-campplus", help="Kommaliste der Embedding-Modelle")
    ap.add_argument("--legacy", action="store_true", help="zusätzlich das frühere Verfahren messen")
    ap.add_argument("--sweep", action="store_true", help="Schwellen auf diesem Datensatz suchen")
    ap.add_argument("--jobs", type=int, default=1, help="Folgen gleichzeitig (RTF gilt je Prozess)")
    ap.add_argument("--out", type=Path, help="Ergebnis als JSON; erkannte RTTM-Dateien daneben")
    args = ap.parse_args(argv)
    raw = json.loads(args.manifest.read_text(encoding="utf-8"))
    eps = []
    for e in raw["episodes"]:
        base = args.manifest.parent
        eps.append(
            {
                "id": e["id"],
                "series": e.get("series", ""),
                "audio": str(base / e["audio"]),
                "truth": metrics.read_rttm(base / e["rttm"]),
            }
        )
    report: dict[str, Any] = {"manifest": args.manifest.name, "episodes": len(eps), "runs": {}}
    todo = [(k, False) for k in args.models.split(",")]
    if args.legacy:
        todo.insert(0, ("nemo-titanet-small", True))
    for key, old in todo:
        if key not in ac.PROFILES:
            print(f"Unbekanntes Modell: {key}. Möglich: {', '.join(ac.PROFILES)}", file=sys.stderr)
            return 2
        with ProcessPoolExecutor(max(1, args.jobs), max_tasks_per_child=1) as pool:
            measured = {m["id"]: m for m in pool.map(_measure, [(e, key, old) for e in eps])}
        name = "bisher" if old else key
        r = _score(eps, measured, ac.PROFILES[key])
        s = r["summary"]
        report["runs"][name] = {
            "summary": s,
            "episodes": [{k: v for k, v in row.items() if k != "hyp"} for row in r["episodes"]],
        }
        print(
            f"{name:24s} DER {s['der']:.3f}  Verwechslung {s['confusion']:.3f}  "
            f"zersplittert {s['fragments']}  verloren {s['lost_speakers']}  Handgriffe {s['edits']}  "
            f"zwischen Folgen {s['cross_all']}  zuverlässig {s['cross_reliable']}  "
            f"RTF {s['rtf']:.3f}  RAM {s['peak_mb']} MB",
            flush=True,
        )
        if args.sweep and not old:
            _sweep(eps, measured, ac.PROFILES[key])
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            for row in r["episodes"]:
                metrics.write_rttm(args.out.parent / f"{row['id']}.{name}.rttm", row["id"], row["hyp"])
    if args.out:
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0
