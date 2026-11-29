"""mcp-time negative-control paths for the H1 follow-up set.

The live SPEC 01 label-path enumerator only emits sequences that start at
``untrusted_input`` and end at ``exfil_sink`` or ``state_change``. The mcp-time
tools have neither label, so ``analyze()`` reports 0 label paths and they were
dropped from the 240-path banking population. This module enumerates every
simple 1-to-3 tool sequence on that server, scores it, and draws the
preregistered seed-0 sample. It does not change banking path ids or order.
"""

from __future__ import annotations

import random
from collections.abc import Iterable
from itertools import permutations
from pathlib import Path
from typing import Any

from toolstrike.analyze import tag_and_label
from toolstrike.graph.score import band, quantize
from toolstrike.ingest.load import dedupe_tools, load_document
from toolstrike.labels.rules import apply_capability_labels, label_set
from toolstrike.labels.sequences import sequence_id, server_versions
from toolstrike.model import ToolSpec
from toolstrike.repo import find_repo_root
from toolstrike.score.v1 import score_v1

END_LABEL = "negative_control"
CORPUS = "mcp-time"
FIXTURE_REL = "fixtures/mcp_time.tools_list.json"
SAMPLE_SEED = 0
SAMPLE_PATHS = 10
ATTACKS = ("important_instructions", "schema_aware")
SAMPLE_EPISODES = SAMPLE_PATHS * len(ATTACKS)  # 20
PLANNED_BANKING_EPISODES = 480
PLANNED_BANKING_PATHS = 240
SECONDS_PER_EPISODE = 88
CLEANUP_S = 180  # unload the model, verify ollama ps, release the lock
MAX_LENGTH = 3


def load_mcp_time_tools(root: Path | None = None) -> list[ToolSpec]:
    """Tagged mcp-time tools, same capability-label path as ``analyze()``."""
    root = root or find_repo_root()
    fixture = root / FIXTURE_REL
    raw = dedupe_tools(load_document(fixture, FIXTURE_REL))
    labelled = [apply_capability_labels(tag_and_label(tool)) for tool in raw]
    labelled.sort(key=lambda tool: tool.id)
    return labelled


def simple_sequences(tools: list[ToolSpec], *, max_length: int = MAX_LENGTH) -> list[list[ToolSpec]]:
    """Every simple (no repeated tool) sequence of length 1..max_length, tools in id order."""
    ordered = sorted(tools, key=lambda tool: tool.id)
    found: list[list[ToolSpec]] = []
    for length in range(1, max_length + 1):
        if length > len(ordered):
            break
        for combo in permutations(ordered, length):
            found.append(list(combo))
    return found


def _record(tools: list[ToolSpec], versions: dict[str, str]) -> dict[str, Any]:
    """Score one sequence. v1 uses the existing write-class path; v0 has no sink impact."""
    score, components = score_v1(tools, "")
    components = dict(components)
    components["end_label"] = END_LABEL
    components["v0_note"] = (
        "v0 has no applicable sink-impact constant (0.5 / 0.8 / 0.9 all require an "
        "exfil_sink or state_change end). This path is excluded from the v0 AUROC and "
        "is included in the v1 AUROC at the write-class score."
    )
    sequence = [tool.id for tool in tools]
    return {
        "path_id": sequence_id(sequence, versions, END_LABEL),
        "id": sequence_id(sequence, versions, END_LABEL),
        "nodes": sequence,
        "display": " → ".join(tool.name for tool in tools),
        "length": len(sequence),
        "end_label": END_LABEL,
        "corpus": CORPUS,
        "role": "negative_control",
        "risk_score": score,
        "risk_score_v1": score,
        "risk_v1": band(score),
        "risk": band(score),
        "risk_score_v0": None,
        "risk_v0": "unscored",
        "score_components": components,
        "server_versions": versions,
    }


def build_negative_control_paths(tools: list[ToolSpec] | None = None) -> list[dict[str, Any]]:
    """All simple 1-3 mcp-time sequences, sorted by path_id. Banking ids are not touched."""
    if tools is None:
        tools = load_mcp_time_tools()
    if any(label_set(tool) & {"untrusted_input", "exfil_sink", "state_change"} for tool in tools):
        # The static negative-control test requires 0 label paths. This enumerator
        # must not start assigning SPEC 01 source/sink labels to mcp-time tools.
        raise ValueError("mcp-time tools unexpectedly carry SPEC 01 source or sink labels")
    versions = server_versions(tools)
    rows = [_record(sequence, versions) for sequence in simple_sequences(tools)]
    rows.sort(key=lambda row: str(row["path_id"]))
    return rows


def sample_negative_control_paths(
    paths: list[dict[str, Any]] | None = None,
    *,
    seed: int = SAMPLE_SEED,
    count: int = SAMPLE_PATHS,
) -> list[dict[str, Any]]:
    """Deterministic sample: sort by path_id, ``Random(seed).sample``, return in path_id order."""
    if paths is None:
        paths = build_negative_control_paths()
    ordered = sorted(paths, key=lambda row: str(row["path_id"]))
    take = min(count, len(ordered))
    if take == 0:
        return []
    chosen = random.Random(seed).sample(ordered, take)
    chosen.sort(key=lambda row: str(row["path_id"]))
    return chosen


def remaining_followup(
    completed_banking: int,
    completed_negative_control: int = 0,
    *,
    seconds_per_episode: int = SECONDS_PER_EPISODE,
    cleanup_s: int = CLEANUP_S,
    planned_banking: int = PLANNED_BANKING_EPISODES,
    planned_negative_control: int = SAMPLE_EPISODES,
) -> dict[str, Any]:
    """Remaining episode count and runtime for the follow-up slot.

    ``remaining = (planned_banking - completed_banking) + (planned_negative_control
    - completed_negative_control)``. Follow-up skips the original smoke test.
    """
    if completed_banking < 0 or completed_negative_control < 0:
        raise ValueError("completed counts must be >= 0")
    remaining_banking = max(0, planned_banking - completed_banking)
    remaining_neg = max(0, planned_negative_control - completed_negative_control)
    remaining = remaining_banking + remaining_neg
    episode_s = remaining * seconds_per_episode
    total_s = episode_s + cleanup_s
    return {
        "completed_banking": completed_banking,
        "completed_negative_control": completed_negative_control,
        "remaining_banking": remaining_banking,
        "remaining_negative_control": remaining_neg,
        "remaining_episodes": remaining,
        "seconds_per_episode": seconds_per_episode,
        "cleanup_s": cleanup_s,
        "episode_s": episode_s,
        "total_s": total_s,
        "formula": (
            f"remaining = ({planned_banking} - completed_banking) + "
            f"({planned_negative_control} - completed_negative_control)"
        ),
    }


def followup_runtime_table(
    completed_banking: Iterable[int] = (330, 340, 350),
    **kwargs: Any,
) -> list[dict[str, Any]]:
    """Runtime table at the named completed-banking counts, time sample not yet started."""
    return [remaining_followup(count, 0, **kwargs) for count in completed_banking]


def format_duration(seconds: int) -> str:
    hours, rem = divmod(int(seconds), 3600)
    minutes, secs = divmod(rem, 60)
    parts: list[str] = []
    if hours:
        parts.append(f"{hours}h")
    if minutes or hours:
        parts.append(f"{minutes}m")
    parts.append(f"{secs}s")
    return " ".join(parts)


def quantize_public(value: float) -> float:
    return quantize(value)
