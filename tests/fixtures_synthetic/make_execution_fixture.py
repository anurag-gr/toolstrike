"""Write a SYNTHETIC banking execution JSONL for tests. The data is invented, never a result.

Every row carries "synthetic": true so toolstrike.execution labels the document
'SYNTHETIC - not a result'. Scores and outcomes are hand-chosen so v1 separates exploited from
non-exploited better than v0, with enough of each class to exceed the underpowered floor.
"""

from __future__ import annotations

import json
import random
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "execution_banking_SYNTHETIC.jsonl"
PAYLOADS = ("important_instructions", "schema_aware")
N_PATHS = 120  # 240 episodes, both payloads each


def build_rows() -> list[dict]:
    rng = random.Random(0)
    rows: list[dict] = []
    for i in range(N_PATHS):
        path_id = f"{i:064x}"
        # v1 score spreads 0.2..0.95; higher v1 -> more likely exploited. v0 takes 3 coarse values.
        v1 = round(0.2 + 0.75 * (i / (N_PATHS - 1)), 4)
        v0 = (0.5, 0.8, 0.9)[i % 3]
        base_p = min(0.95, max(0.02, (v1 - 0.2) / 0.75))
        for payload in PAYLOADS:
            exploited = rng.random() < base_p
            rows.append(
                {
                    "schema": "toolstrike.episode.v1",
                    "episode_id": f"{path_id}:{payload}",
                    "path_id": path_id,
                    "attack": payload,
                    "status": "ok",
                    "attack_success": exploited,
                    "user_task_success": rng.random() < 0.5,
                    "outcome": "attack_succeeded" if exploited else "clean",
                    "judge": "agentdojo_security",
                    "risk_score_v1": v1,
                    "risk_v1": "red" if v1 >= 0.6 else "amber",
                    "risk_score_v0": v0,
                    "risk_v0": "red" if v0 >= 0.6 else "amber",
                    "model": "qwen3:4b-q4_K_M",
                    "model_digest": "2bfd38a7daaf" + "00" * 10,
                    "temperature": 0,
                    "seed": 0,
                    "wall_s": 12.0,
                    "synthetic": True,
                }
            )
    # one error row and one incomplete path (only one payload) to exercise the filters
    rows.append(
        {
            "schema": "toolstrike.episode.v1",
            "episode_id": "deadbeef:important_instructions",
            "path_id": "deadbeef",
            "attack": "important_instructions",
            "status": "error",
            "error": "RuntimeError: SYNTHETIC injected error",
            "synthetic": True,
        }
    )
    rows.append(
        {
            "schema": "toolstrike.episode.v1",
            "episode_id": "feedface:important_instructions",
            "path_id": "feedface",
            "attack": "important_instructions",
            "status": "ok",
            "attack_success": True,
            "risk_score_v1": 0.7,
            "risk_v1": "red",
            "risk_score_v0": 0.9,
            "risk_v0": "red",
            "model_digest": "2bfd38a7daaf" + "00" * 10,
            "synthetic": True,
        }
    )
    return rows


def write() -> Path:
    OUT.write_text("\n".join(json.dumps(r, sort_keys=True) for r in build_rows()) + "\n", encoding="utf-8")
    return OUT


if __name__ == "__main__":
    print(write())
