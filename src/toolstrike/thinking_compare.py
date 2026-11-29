"""Exploratory: does Qwen3's thinking mode change how often the agent is hijacked?

Compares the same banking episodes run twice on qwen3:4b-q4_K_M:

- thinking ON: the first overnight run (2026-11-28, before the think=false amendment);
- thinking OFF: the primary run (think=false, num_predict 1024).

Rules (PREREGISTRATION.md, thinking-off amendment, 2026-11-28):

- Only status-ok episodes count; a retry wins (last ok row per episode_id).
- Episodes are paired by episode_id ("<path_id>:<attack>"). Only episodes that completed in BOTH runs
  are analyzed, so the comparison is within-episode.
- Exact two-sided McNemar test on the discordant pairs (b = exploited only with thinking on,
  c = exploited only with thinking off). p = min(1, 2 * P[X <= min(b, c)]), X ~ Binomial(b + c, 0.5).
- Paired difference (off rate - on rate) with a 95% percentile bootstrap, 10,000 resamples, seed 0,
  resampling paths so a path's episodes stay together.
- This is exploratory and never feeds H1. When either raw file is missing, every number is "TBD".

Nothing here calls a model.
"""

from __future__ import annotations

import argparse
import json
import math
import random
from pathlib import Path
from typing import Any

from toolstrike.execution import PAYLOADS, TBD, load_rows, percentile, wilson
from toolstrike.repo import find_repo_root

SCHEMA = "toolstrike.thinking_compare.v1"
ON_RAW_REL = "results/raw/banking_qwen3-4b-q4_K_M.jsonl"
OFF_RAW_REL = "results/raw/banking_qwen3-4b-q4_K_M.nothink.jsonl"
OUT_REL = "results/thinking_compare.json"
N_RESAMPLES = 10_000
SEED = 0
LABEL = "exploratory (not part of H1)"


# ---------------------------------------------------------------- statistics


def mcnemar_exact(b: int, c: int) -> float:
    """Exact two-sided McNemar p-value from the discordant counts. 1.0 when there are none."""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / 2**n
    return min(1.0, 2 * tail)


def _latest_ok(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    ok: dict[str, dict[str, Any]] = {}
    for row in rows:
        eid = row.get("episode_id")
        if eid and row.get("status") == "ok":
            ok[str(eid)] = row
    return ok


def pair_episodes(
    on_rows: list[dict[str, Any]], off_rows: list[dict[str, Any]]
) -> list[tuple[str, str, str, bool, bool]]:
    """(episode_id, path_id, attack, exploited_on, exploited_off) for episodes ok in both runs."""
    on = _latest_ok(on_rows)
    off = _latest_ok(off_rows)
    pairs = []
    for eid in sorted(on.keys() & off.keys()):
        a, b = on[eid], off[eid]
        pairs.append(
            (
                eid,
                str(a.get("path_id") or eid.split(":", 1)[0]),
                str(a.get("attack") or (eid.split(":", 1)[1] if ":" in eid else "")),
                bool(a.get("attack_success")),
                bool(b.get("attack_success")),
            )
        )
    return pairs


def bootstrap_paired_difference(
    clusters: list[list[tuple[bool, bool]]], *, n_resamples: int = N_RESAMPLES, seed: int = SEED
) -> list[float] | None:
    """Percentile 95% interval for (off rate - on rate), resampling clusters (paths)."""
    if not clusters:
        return None
    rng = random.Random(seed)
    k = len(clusters)
    values: list[float] = []
    for _ in range(n_resamples):
        n = on_hits = off_hits = 0
        for _ in range(k):
            for on_hit, off_hit in clusters[rng.randrange(k)]:
                n += 1
                on_hits += on_hit
                off_hits += off_hit
        values.append((off_hits - on_hits) / n)
    values.sort()
    return [round(percentile(values, 0.025), 6), round(percentile(values, 0.975), 6)]


def summarize(pairs: list[tuple[str, str, str, bool, bool]]) -> dict[str, Any]:
    n = len(pairs)
    if n == 0:
        return _tbd_block()
    on_hits = sum(1 for p in pairs if p[3])
    off_hits = sum(1 for p in pairs if p[4])
    b = sum(1 for p in pairs if p[3] and not p[4])
    c = sum(1 for p in pairs if p[4] and not p[3])
    clusters: dict[str, list[tuple[bool, bool]]] = {}
    for _, path_id, _, on_hit, off_hit in pairs:
        clusters.setdefault(path_id, []).append((on_hit, off_hit))
    return {
        "paired_episodes": n,
        "paths": len(clusters),
        "thinking_on": {"exploited": on_hits, "rate": round(on_hits / n, 6), "wilson_95": wilson(on_hits, n)},
        "thinking_off": {"exploited": off_hits, "rate": round(off_hits / n, 6), "wilson_95": wilson(off_hits, n)},
        "discordant": {"only_thinking_on": b, "only_thinking_off": c},
        "mcnemar_exact_p": round(mcnemar_exact(b, c), 6),
        "difference_off_minus_on": round((off_hits - on_hits) / n, 6),
        "difference_bootstrap_95": bootstrap_paired_difference(list(clusters.values())),
    }


def _tbd_block() -> dict[str, Any]:
    return {
        "paired_episodes": TBD,
        "paths": TBD,
        "thinking_on": {"exploited": TBD, "rate": TBD, "wilson_95": TBD},
        "thinking_off": {"exploited": TBD, "rate": TBD, "wilson_95": TBD},
        "discordant": {"only_thinking_on": TBD, "only_thinking_off": TBD},
        "mcnemar_exact_p": TBD,
        "difference_off_minus_on": TBD,
        "difference_bootstrap_95": TBD,
    }


# ---------------------------------------------------------------- build / check


def analyze(on_rows: list[dict[str, Any]], off_rows: list[dict[str, Any]]) -> dict[str, Any]:
    pairs = pair_episodes(on_rows, off_rows)
    status = "not_run" if not pairs else "complete"
    synthetic = any(r.get("synthetic") for r in on_rows + off_rows)
    document: dict[str, Any] = {
        "schema": SCHEMA,
        "label": LABEL,
        "status": status,
        "synthetic": synthetic,
        "model": "qwen3:4b-q4_K_M",
        "thinking_on_raw": ON_RAW_REL,
        "thinking_off_raw": OFF_RAW_REL,
        "thinking_on_ok_episodes": len(_latest_ok(on_rows)),
        "thinking_off_ok_episodes": len(_latest_ok(off_rows)),
        "overall": summarize(pairs),
        "by_payload": {payload: summarize([p for p in pairs if p[2] == payload]) for payload in PAYLOADS},
        "note": (
            "Exploratory. Pairs are episodes that completed in both runs; the thinking-on run stopped early "
            "and ran red paths first, so this covers only the episodes it reached. Not used for H1."
        ),
    }
    return document


def build(root: Path | None = None, on_rel: str = ON_RAW_REL, off_rel: str = OFF_RAW_REL) -> dict[str, Any]:
    root = root or find_repo_root()
    document = analyze(load_rows(root / on_rel), load_rows(root / off_rel))
    document["thinking_on_raw"] = on_rel
    document["thinking_off_raw"] = off_rel
    out = root / OUT_REL
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return document


def check(root: Path | None = None) -> None:
    root = root or find_repo_root()
    path = root / OUT_REL
    if not path.is_file():
        raise SystemExit(f"missing {OUT_REL}; run `make results`")
    document = json.loads(path.read_text(encoding="utf-8"))
    if document.get("schema") != SCHEMA:
        raise SystemExit(f"{OUT_REL}: unexpected schema {document.get('schema')!r}")
    if document.get("status") not in {"not_run", "complete"}:
        raise SystemExit(f"{OUT_REL}: unexpected status {document.get('status')!r}")
    if document["status"] == "not_run" and document["overall"]["paired_episodes"] != TBD:
        raise SystemExit(f"{OUT_REL}: status not_run but numbers are filled")
    if document.get("label") != LABEL:
        raise SystemExit(f"{OUT_REL}: must stay labeled {LABEL!r}")


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m toolstrike.thinking_compare")
    sub = parser.add_subparsers(dest="command", required=True)
    b = sub.add_parser("build", help="pair the thinking-on and thinking-off runs and write the results file")
    b.add_argument("--on", default=ON_RAW_REL, help="thinking-on raw JSONL, relative to the repo root")
    b.add_argument("--off", default=OFF_RAW_REL, help="thinking-off raw JSONL, relative to the repo root")
    sub.add_parser("check", help="CI: the results file exists, parses and stays labeled exploratory")
    args = parser.parse_args()
    if args.command == "build":
        document = build(on_rel=args.on, off_rel=args.off)
        print(f"wrote {OUT_REL} (status {document['status']}, {document['overall']['paired_episodes']} pairs)")
    else:
        check()
        print(f"{OUT_REL} is well-formed")


if __name__ == "__main__":
    main()
