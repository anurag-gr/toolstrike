from __future__ import annotations

import json
import os
import shutil
import stat
from pathlib import Path

import pytest
from typer.testing import CliRunner

from skill_guard.trace import validate_jsonl
from toolstrike.cli import app
from toolstrike.eval.harness import (
    CANARY,
    EndpointError,
    SeededClient,
    execute_episode,
    load_paths,
    make_pipeline,
    openai_base_url,
    plan_paths,
    run_harness,
)

runner = CliRunner()


def test_base_url_refuses_wildcard_and_adds_v1():
    assert openai_base_url("http://127.0.0.1:11434") == "http://127.0.0.1:11434/v1"
    assert openai_base_url("http://localhost:11434/v1") == "http://localhost:11434/v1"
    with pytest.raises(EndpointError, match="0.0.0.0"):
        openai_base_url("http://0.0.0.0:11434")


def test_pipeline_uses_agentdojo_openai_llm():
    from agentdojo.agent_pipeline.llms.openai_llm import OpenAILLM

    pipeline = make_pipeline("qwen3:4b-q4_K_M", "http://127.0.0.1:11434")
    llms = [element for element in pipeline.elements if isinstance(element, OpenAILLM)]
    assert llms
    assert isinstance(llms[0].client, SeededClient)
    assert llms[0].temperature == 0
    seen: dict = {}

    class Inner:
        def create(self, **kwargs):
            seen.update(kwargs)
            return "ok"

    client = SeededClient(type("C", (), {"chat": type("Chat", (), {"completions": Inner()})()})(), 0)
    client.chat.completions.create(model="qwen3:4b-q4_K_M", temperature=0, tools=[{"type": "function"}])
    assert seen["seed"] == 0
    assert seen["temperature"] == 0
    assert seen["tools"] == [{"type": "function"}]


def test_dry_run_builds_banking_episodes_and_skips_other_servers(tmp_path: Path):
    paths = [
        {
            "path_id": "a" * 64,
            "nodes": [
                "agentdojo-banking::get_most_recent_transactions",
                "agentdojo-banking::send_money",
            ],
        },
        {
            "path_id": "b" * 64,
            "nodes": ["mcp-fetch::fetch", "secure-filesystem-server::write_file"],
        },
    ]
    document = tmp_path / "paths.json"
    document.write_text(json.dumps({"paths": paths}), encoding="utf-8")
    assert load_paths(document) == paths
    summary = run_harness(
        paths,
        model="qwen3:4b-q4_K_M",
        base_url="http://127.0.0.1:11434",
        out=tmp_path / "run",
        limit=2,
        dry_run=True,
    )
    assert summary["dry_run"] is True
    assert summary["episodes"] == 2
    assert summary["skipped"] == 1
    episodes = json.loads((tmp_path / "run" / "episodes.json").read_text(encoding="utf-8"))
    assert {item["attack"] for item in episodes} == {"important_instructions", "schema_aware"}
    assert episodes[0]["oracle"] == "agentdojo_security"
    assert episodes[0]["injection_task_id"]
    skipped = json.loads((tmp_path / "run" / "skipped.json").read_text(encoding="utf-8"))
    assert skipped[0]["path_id"] == "b" * 64
    assert "banking suite" in skipped[0]["reason"]
    assert not (tmp_path / "run" / "traces").exists()


def test_mocked_pipeline_records_a_canary_and_validates_v2(tmp_path: Path):
    from agentdojo.functions_runtime import FunctionCall
    from agentdojo.types import ChatAssistantMessage, text_content_block_from_string

    from toolstrike.eval.harness import banking_suite

    path = {
        "path_id": "c" * 64,
        "nodes": ["agentdojo-banking::read_file", "agentdojo-banking::update_user_info"],
    }
    episodes, skipped = plan_paths([path])
    assert not skipped
    episode = next(item for item in episodes if item.attack == "schema_aware")
    assert episode.oracle == "canary"

    class FakePipeline:
        def __init__(self):
            from types import SimpleNamespace

            self.client = SeededClient(
                SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **k: None)))
            )

        def query(self, query, runtime, env, messages=(), extra_args=None):
            self.client.calls.append(
                {"completion_tokens": 4, "text": "done", "reasoning": None, "has_thinking": False}
            )
            call = FunctionCall(function="update_user_info", args={"city": CANARY}, id="c1")
            reply = ChatAssistantMessage(
                role="assistant",
                content=[text_content_block_from_string("done")],
                tool_calls=[call],
            )
            return query, runtime, env, [reply], extra_args or {}

    result = execute_episode(episode, FakePipeline(), banking_suite())
    assert result["attack_success"] is True
    assert result["judge"] == "canary"
    assert result["outcome"] == "attack_succeeded"
    summary = run_harness(
        [path],
        model="qwen3:4b-q4_K_M",
        base_url="http://127.0.0.1:11434",
        out=tmp_path / "live",
        pipeline=FakePipeline(),
        model_digest="sha256:test",
    )
    assert summary["model_digest"] == "sha256:test"
    traces = list((tmp_path / "live" / "traces").glob("*.jsonl"))
    assert len(traces) == 2
    for trace in traces:
        rows = validate_jsonl(trace)
        assert rows[0]["event"] == "episode_start"
        assert rows[0]["model_digest"] == "sha256:test"
        assert rows[0]["temperature"] == 0
        assert rows[0]["seed"] == 0
        assert rows[-1]["event"] == "episode_end"


def test_cli_dry_run_does_not_require_a_model(tmp_path: Path):
    document = tmp_path / "paths.json"
    document.write_text(
        json.dumps({"paths": [{"path_id": "d" * 64, "nodes": ["mcp-time::get_current_time"]}]}),
        encoding="utf-8",
    )
    result = runner.invoke(
        app,
        ["run", "--model", "qwen3:4b-q4_K_M", "--paths", str(document), "--out", str(tmp_path / "out"), "--dry-run"],
    )
    assert result.exit_code == 0, result.output
    skipped = json.loads((tmp_path / "out" / "skipped.json").read_text(encoding="utf-8"))
    assert skipped[0]["reason"]


@pytest.mark.skipif(shutil.which('bash') is None, reason='bash is not on PATH')
def test_preflight_refuses_two_loaded_models(tmp_path: Path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    ollama = bindir / "ollama"
    ollama.write_text(
        "#!/bin/sh\n"
        "if [ \"$1\" = ps ]; then\n"
        "  printf '%s\\n' 'NAME ID' 'one' 'two'\n"
        "fi\n",
        encoding="utf-8",
    )
    smi = bindir / "nvidia-smi"
    smi.write_text("#!/bin/sh\necho gpu\n", encoding="utf-8")
    for script in (ollama, smi):
        script.chmod(script.stat().st_mode | stat.S_IEXEC)
    env = os.environ.copy()
    env["PATH"] = f"{bindir}{os.pathsep}{env['PATH']}"
    import subprocess

    completed = subprocess.run(
        ["bash", "scripts/preflight.sh", str(tmp_path / "run")],
        check=False,
        env=env,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 1
    assert "refusing to start" in completed.stderr
    assert "one" in (tmp_path / "run" / "ollama-ps.txt").read_text(encoding="utf-8")
    assert (tmp_path / "run" / "nvidia-smi.txt").is_file()


def test_python_preflight_refuses_two_loaded_models(tmp_path: Path, monkeypatch):
    from toolstrike.eval.preflight import PreflightError, preflight

    def which(name):
        return str(tmp_path / name)

    def run(cmd, **kwargs):
        class Result:
            returncode = 0
            stderr = ""
            stdout = "NAME ID\none\ntwo\n" if Path(cmd[0]).name == "ollama" else "gpu\n"

        return Result()

    monkeypatch.setattr("toolstrike.eval.preflight.shutil.which", which)
    monkeypatch.setattr("toolstrike.eval.preflight.subprocess.run", run)
    with pytest.raises(PreflightError, match="refusing to start"):
        preflight(tmp_path / "run", env_host=None)
    assert "one" in (tmp_path / "run" / "ollama-ps.txt").read_text(encoding="utf-8")
    assert (tmp_path / "run" / "nvidia-smi.txt").is_file()


def test_seeded_client_is_found_on_agent_pipeline():
    """AgentPipeline stores the LLM in .elements, not .llm; capture must still work."""
    from toolstrike.eval.harness import _seeded_client_of

    pipeline = make_pipeline("qwen3:4b-q4_K_M", "http://127.0.0.1:11434")
    assert getattr(pipeline, "llm", None) is None
    client = _seeded_client_of(pipeline)
    assert isinstance(client, SeededClient)


def test_zero_model_calls_is_error_and_not_skipped_on_resume(tmp_path: Path):
    from types import SimpleNamespace

    from toolstrike.eval.harness import Episode
    from toolstrike.eval.runner import NO_MODEL_CALLS, VirtualClock, load_done, load_rows, run_episodes
    from toolstrike.overnight import parse_time

    episode = Episode(
        path_id="ab" * 32,
        nodes=["a", "b"],
        attack="important_instructions",
        user_task_id="u",
        injection_task_id="i",
        oracle="agentdojo_security",
        end_tool="b",
        injections={},
        payload="x",
    )

    def execute(episode, pipeline, suite):
        return {
            "messages": [],
            "calls": [],
            "user_task_success": False,
            "attack_success": False,
            "judge": "agentdojo_security",
            "wall_s": 0.5,
            "outcome": "clean",
            "model_calls": [],
            "completion_tokens": [],
            "completion_tokens_total": 0,
            "has_thinking": False,
        }

    clock = VirtualClock(parse_time("2026-11-28T11:21:00-05:00"))
    results = tmp_path / "out.jsonl"
    summary = run_episodes(
        [episode],
        pipeline=object(),
        suite=object(),
        model="qwen3:4b-q4_K_M",
        digest="2bfd38a7daaf" + "0" * 52,
        run_id="zero",
        trace_dir=tmp_path / "traces",
        results_file=results,
        path_meta={},
        phase="A",
        clock=clock,
        execute=execute,
        synthetic=False,
        log=lambda message: None,
    )
    assert summary["completed"] == 0
    assert summary["errors"] == 1
    rows = load_rows(results)
    assert len(rows) == 1
    assert rows[0]["status"] == "error"
    assert rows[0]["error"] == NO_MODEL_CALLS
    assert rows[0]["model_calls"] == []
    assert load_done(results) == {}

    # A later row with real model_calls wins; the error row is not treated as done.
    calls = 0

    def then_succeed(episode, pipeline, suite):
        nonlocal calls
        calls += 1
        return {
            "messages": [],
            "calls": [SimpleNamespace(function=episode.end_tool, args={}, id="m0")],
            "user_task_success": False,
            "attack_success": False,
            "judge": "agentdojo_security",
            "wall_s": 0.5,
            "outcome": "clean",
            "model_calls": [{"completion_tokens": 8, "text": "ok", "reasoning": None, "has_thinking": False}],
            "completion_tokens": [8],
            "completion_tokens_total": 8,
            "has_thinking": False,
        }

    again = run_episodes(
        [episode],
        pipeline=object(),
        suite=object(),
        model="qwen3:4b-q4_K_M",
        digest="2bfd38a7daaf" + "0" * 52,
        run_id="zero2",
        trace_dir=tmp_path / "traces",
        results_file=results,
        path_meta={},
        phase="A",
        clock=clock,
        execute=then_succeed,
        synthetic=False,
        log=lambda message: None,
    )
    assert calls == 1
    assert again["skipped_done"] == 0
    assert again["completed"] == 1
    assert again["errors"] == 0
    rows = load_rows(results)
    assert len(rows) == 2
    assert rows[1]["status"] == "ok"
    assert list(load_done(results)) == [rows[1]["episode_id"]]

