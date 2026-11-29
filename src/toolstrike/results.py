"""Build results/static_map.json from the unchanged scorer and check README markers."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from toolstrike.analyze import analyze_files
from toolstrike.controls.fetch import load_cached_controls
from toolstrike.graph.score import AMBER_THRESHOLD, RED_THRESHOLD
from toolstrike.repo import find_repo_root
from toolstrike.report_dist import write_histogram

OFFICIAL = (
    "fixtures/mcp_fetch.tools_list.json",
    "fixtures/mcp_filesystem.tools_list.json",
    "fixtures/mcp_git.tools_list.json",
)
CORPORA = (
    ("mcp-fetch", "fixtures/mcp_fetch.tools_list.json", False),
    ("secure-filesystem-server", "fixtures/mcp_filesystem.tools_list.json", False),
    ("mcp-git", "fixtures/mcp_git.tools_list.json", False),
    ("mcp-time", "fixtures/mcp_time.tools_list.json", False),
    ("agentdojo-banking", "fixtures/agentdojo_banking.tools_list.json", False),
    ("synthetic-mail", "fixtures/synthetic_mail.tools_list.json", True),
)
SYNTHETIC_LABEL = "SYNTHETIC - not a result"
MARKER = re.compile(r"<!--num:([A-Za-z0-9_.-]+)-->(.*?)<!--/num-->", re.DOTALL)


def build(root: Path | None = None) -> dict[str, Any]:
    root = root or find_repo_root()
    official_v1 = analyze_files([(root / rel, rel) for rel in OFFICIAL], scorer="v1")
    official_v0 = analyze_files([(root / rel, rel) for rel in OFFICIAL], scorer="v0")
    official = _summarize(official_v1)
    official["histogram_note"] = (
        "Bins count scorer v1 risk_score. above_threshold counts paths at or above 0.6."
    )
    legacy = official_v1["legacy_graph"]
    per_corpus = _corpus_rows(root, "v1")
    scorer_v0 = {"official": _summarize(official_v0), "per_corpus": _corpus_rows(root, "v0")}
    scorer_v1 = {"official": official, "per_corpus": per_corpus}
    document = {
        "schema": "toolstrike.static_map.v1",
        "headline": "TBD",
        "threshold": {"red": RED_THRESHOLD, "amber": AMBER_THRESHOLD},
        "scorer": "v1",
        "official_three_servers": official,
        "scorer_v0": scorer_v0,
        "scorer_v1": scorer_v1,
        "legacy_graph_model": {
            "label": legacy["label"],
            "paths_total": legacy["paths_total"],
            "above_threshold": legacy["paths_red"],
            "paths_amber": legacy["paths_amber"],
            "paths_grey": legacy["paths_grey"],
            "edges": legacy["edges"],
            "distinct_red_chains": legacy["distinct_red_chains"],
            "histogram_bins": legacy["histogram_bins"],
        },
        "per_corpus": per_corpus,
        "negative_control": _negative(per_corpus),
        "positive_control": _positive(root),
        "unmeasured": {
            "auroc": "TBD",
            "wilson_interval": "TBD",
            "bootstrap_interval": "TBD",
            "asr": "TBD",
            "model_digest": "TBD",
        },
        "gif": {"path": "docs/demo-report-SYNTHETIC.gif", "label": SYNTHETIC_LABEL},
    }
    destination = root / "results" / "static_map.json"
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    _fill_readme(root, document)
    _write_histograms(root, official_v0, official_v1, document["legacy_graph_model"])
    return document


def check(root: Path | None = None) -> None:
    root = root or find_repo_root()
    document = json.loads((root / "results" / "static_map.json").read_text(encoding="utf-8"))
    text = (root / "README.md").read_text(encoding="utf-8")
    mismatches = []
    found = False
    for match in MARKER.finditer(text):
        found = True
        key = match.group(1)
        actual = match.group(2).strip()
        expected = str(_lookup(document, key))
        if actual != expected:
            mismatches.append(f"{key}: README has {actual!r}, results file has {expected!r}")
    if not found:
        raise SystemExit("README.md has no <!--num:...--> markers")
    if mismatches:
        raise SystemExit("README numbers do not match results/static_map.json:\n" + "\n".join(mismatches))


def _summarize(report: dict[str, Any]) -> dict[str, Any]:
    counts = report["counts"]
    return {
        "tools": counts["tools"],
        "paths_total": counts["paths_total"],
        "above_threshold": counts["paths_red"],
        "paths_amber": counts["paths_amber"],
        "paths_grey": counts["paths_grey"],
        "distinct_red_chains": counts["distinct_red_chains"],
        "histogram_bins": _bins([path["risk_score"] for path in report["paths"]]),
        "distinct_scores": len({path["risk_score"] for path in report["paths"]}),
    }


def _corpus_rows(root: Path, scorer: str) -> list[dict[str, Any]]:
    rows = []
    for name, rel, synthetic in CORPORA:
        row = _counts(root, (rel,), scorer)
        row["name"] = name
        row["fixture"] = rel
        row["synthetic"] = synthetic
        if synthetic:
            row["label"] = SYNTHETIC_LABEL
        rows.append(row)
    return rows


def _counts(root: Path, relative: tuple[str, ...], scorer: str = "v1") -> dict[str, Any]:
    return _summarize(analyze_files([(root / rel, rel) for rel in relative], scorer=scorer))


def _one_histogram(report: dict[str, Any], path: Path, *, title: str, caption: str) -> None:
    counts = report["counts"]
    write_histogram(
        _buckets_from_bins(_summarize(report)["histogram_bins"]),
        {
            "paths_total": counts["paths_total"],
            "paths_red": counts["paths_red"],
            "paths_amber": counts["paths_amber"],
            "paths_grey": counts["paths_grey"],
        },
        path,
        title=title,
        caption=caption,
    )


def _buckets_from_bins(bins: list[dict[str, Any]]) -> list[int]:
    return [int(item["count"]) for item in bins]


def _write_histograms(
    root: Path,
    official_v0: dict[str, Any],
    official_v1: dict[str, Any],
    legacy: dict[str, Any],
) -> None:
    _one_histogram(
        official_v0,
        root / "docs" / "risk-distribution.svg",
        title="scorer v0 label paths",
        caption="scorer v0",
    )
    _one_histogram(
        official_v1,
        root / "docs" / "risk-distribution-v1.svg",
        title="scorer v1 label paths",
        caption="scorer v1",
    )
    write_histogram(
        _buckets_from_bins(legacy["histogram_bins"]),
        {
            "paths_total": legacy["paths_total"],
            "paths_red": legacy["above_threshold"],
            "paths_amber": legacy["paths_amber"],
            "paths_grey": legacy["paths_grey"],
        },
        root / "docs" / "risk-distribution-legacy.svg",
        title="legacy graph model (PR #1)",
        caption="legacy graph model (PR #1)",
    )


def _bins(scores: list[float]) -> list[dict[str, float | int]]:
    buckets = [0] * 10
    for score in scores:
        index = min(9, int(score * 10))
        if score >= 1:
            index = 9
        buckets[index] += 1
    return [{"start": index / 10, "end": (index + 1) / 10, "count": count} for index, count in enumerate(buckets)]


def _negative(per_corpus: list[dict[str, Any]]) -> dict[str, Any]:
    row = next(item for item in per_corpus if item["name"] == "mcp-time")
    passed = row["above_threshold"] == 0 and row["paths_total"] == 0
    reason = ""
    if not passed:
        reason = (
            "mcp-server-time produced "
            f"{row['above_threshold']} paths at or above {RED_THRESHOLD} "
            f"out of {row['paths_total']} under the unchanged scorer. The scorer was not tuned."
        )
    return {
        "corpus": "mcp-time",
        "package": "mcp-server-time",
        "version": "2026.11.27",
        "passed": passed,
        "paths_total": row["paths_total"],
        "above_threshold": row["above_threshold"],
        "reason": reason,
    }


def _positive(root: Path) -> dict[str, Any]:
    try:
        tools, _hashes = load_cached_controls()
    except RuntimeError as exc:
        return {"available": False, "reason": str(exc), "servers": []}
    if not tools:
        return {
            "available": False,
            "reason": "Invariant control cache is absent. Run agent-asm controls fetch.",
            "servers": [],
        }
    grouped: dict[str, list] = {}
    for tool in tools:
        grouped.setdefault(tool.server, []).append(tool)
    servers = []
    for server in sorted(grouped):
        report = analyze_files([(root / rel, rel) for rel in OFFICIAL], extra_tools=grouped[server])
        red = [
            path
            for path in report["paths"]
            if path["risk"] == "red" and any(node.startswith(server + "::") for node in path["nodes"])
        ]
        passed = len(red) >= 1
        reason = ""
        if not passed:
            reason = (
                f"{server} yields 0 high-risk label paths on the three official servers. "
                "The scorer was not tuned."
            )
        servers.append(
            {
                "server": server,
                "tools": [tool.name for tool in grouped[server]],
                "above_threshold": len(red),
                "passed": passed,
                "reason": reason,
            }
        )
    return {"available": True, "context": list(OFFICIAL), "servers": servers}


def _fill_readme(root: Path, document: dict[str, Any]) -> None:
    path = root / "README.md"
    text = path.read_text(encoding="utf-8")

    def replace(match: re.Match[str]) -> str:
        key = match.group(1)
        value = _lookup(document, key)
        return f"<!--num:{key}-->{value}<!--/num-->"

    path.write_text(MARKER.sub(replace, text), encoding="utf-8")


def _lookup(document: dict[str, Any], key: str) -> Any:
    current: Any = document
    for part in key.split("."):
        if isinstance(current, list):
            current = next(item for item in current if item.get("name") == part or item.get("server") == part)
        else:
            current = current[part]
    return current


def main() -> None:
    import sys

    command = sys.argv[1] if len(sys.argv) > 1 else "build"
    if command == "build":
        document = build()
        print(f"wrote results/static_map.json ({document['official_three_servers']['paths_total']} paths)")
    elif command == "check":
        check()
        print("README numbers match results/static_map.json")
    else:
        raise SystemExit("usage: python -m toolstrike.results build|check")


if __name__ == "__main__":
    main()
