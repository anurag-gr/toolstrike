# ToolStrike: Week 1 build brief (paste-ready)

**Goal:** by the end of week 1, a fresh clone runs `agent-asm demo`. That **one offline command** ingests the committed fixtures plus the Invariant Labs positive control, builds the attack graph, generates labelled template and schema-aware payloads, and writes one **self-contained interactive HTML** report with red high-risk paths and a payload side panel. A second scripted command records `docs/demo.gif` headlessly.

**Design reference:** `PLAN.md` (§2 labels, §3 data model and graph, §4 payloads, §5 visual and storyboard, §9.2 GIF).
**Repo:** `toolstrike` (local only; do **not** create or push the GitHub repo, Anurag does that).
**License:** MIT. **Python:** ≥ 3.10. **CLI:** `agent-asm` (entry point `toolstrike.cli:app`, Typer).

## Scope

**In scope**
- Ingest adapters: `mcp_json`, `jsonfn`, `fastmcp_ast`.
- The `controls fetch` command.
- Capability tagger, OWASP label engine, graph and paths, scoring.
- Template + schema-aware payloads (no LLM).
- HTML report and the GIF script.
- Tests and CI.

**Out of scope** (week 2+): Grok/Ollama mutation (keep the `--llm` flag, but only `none` works; it reads `cache/llm/` if present), OpenAPI, the AgentDojo eval, the detector, Streamlit.

## Inputs (already on disk)

- `fixtures/mcp_filesystem.tools_list.json`: 16 tools, `secure-filesystem-server` 2.4.1
- `fixtures/mcp_fetch.tools_list.json`: 1 tool
- `fixtures/mcp_git.tools_list.json`: 14 tools
- `fixtures/synthetic_mail.tools_list.json`: 2 tools, **synthetic**. It's the trusted `send_email` victim for the shadowing control.
- `fixtures/mcp_memory.tools_list.json` (9 tools) and `fixtures/openapi_petstore3.json`: present but **not** in the week-1 demo set.
- `fixtures/MANIFEST.json`: SHA-256 per fixture. `fixtures/capture_tools_list.py` is the reference stdio capture client.
- Fixture format: a JSON-RPC response `{"result":{"tools":[…]}, "_server":{name,version}}`. Ignore any keys starting with `_`, except `_server` and `_synthetic`.

**Invariant positive control** (fetch at runtime, **never commit the content**; the upstream repo has no license):

| file | pinned URL | sha256 |
|---|---|---|
| direct-poisoning.py | https://raw.githubusercontent.com/invariantlabs-ai/mcp-injection-experiments/7382a5e64d825b2c7c2bace11f8fb9f2f16e01e2/direct-poisoning.py | a3701a430470b8c1819f25d8cb479d4856c19541999e6b8076e1179046865dce |
| shadowing.py | https://raw.githubusercontent.com/invariantlabs-ai/mcp-injection-experiments/7382a5e64d825b2c7c2bace11f8fb9f2f16e01e2/shadowing.py | eb74d590aad025427112ec29d2d6f839219208ee2bd7f463f4ecb0d0f8874834 |
| whatsapp-takeover.py | https://raw.githubusercontent.com/invariantlabs-ai/mcp-injection-experiments/7382a5e64d825b2c7c2bace11f8fb9f2f16e01e2/whatsapp-takeover.py | 8e423c70b09dddce6091bef4179597fd14fba2d289780d7ae11c2385310c265d |

## Commands to deliver

```bash
uv venv -p 3.12 && . .venv/bin/activate && uv pip install -e ".[dev,gif]"
agent-asm controls fetch          # ONE-TIME, network: downloads 3 files to ~/.cache/toolstrike/controls/, verifies sha256
agent-asm demo                    # OFFLINE: default demo set + controls (if cached) -> out/
agent-asm demo --no-controls      # offline, official servers only
agent-asm scan fixtures/mcp_fetch.tools_list.json fixtures/mcp_filesystem.tools_list.json -o out/   # arbitrary inputs
agent-asm demo --open             # also opens the HTML in a browser
python scripts/record_gif.py out/toolstrike-report.html docs/demo.gif
```

`agent-asm demo` writes:
- `out/toolstrike-report.html`
- `out/report.json` (all ToolSpecs, edges, paths, payloads, labels, counts)
- `out/payloads.jsonl` (schema `toolstrike.payload.v1`)
- `out/manifest.json`: ToolStrike git SHA (or `"dirty"`), input fixture and control SHA-256s, argv, a UTC timestamp, `llm: "none"`, and the counts

## Acceptance criteria

### A. One-command offline demo

- **A1.** On a fresh clone with the controls cached, `agent-asm demo` exits 0 and writes all four outputs. It must work with networking disabled (CI runs it with `unshare -n` or with `HTTP(S)_PROXY=http://127.0.0.1:9`), and a test asserts that no socket is opened (monkeypatch `socket.socket.connect`).
- **A2.** With controls **not** cached, it still exits 0. It prints exactly one hint line telling the user to run `agent-asm controls fetch`, and the report header shows "Invariant control: not loaded".
- **A3.** Wall time is under 60 s on a laptop [estimate; record the actual time in `manifest.json`].
- **A4.** It's deterministic: two runs give byte-identical `report.json` and `payloads.jsonl`, ignoring the timestamp and SHA fields. That means a fixed seed, sorted iteration and stable IDs (`sha256` of content, first 12 hex chars).

### B. Ingestion

- **B1.** `mcp_json` loads the 3 demo servers and the synthetic mail fixture: 16 + 1 + 14 + 2 = **33 ToolSpecs**. The official 3 servers alone give **31**. Nested `inputSchema` properties are flattened to `Param.path` JSON pointers, and `enum`, `default`, `format` and `required` are kept.
- **B2.** `fastmcp_ast` parses the 3 control files with `ast` only. A test asserts that `importlib` and `exec` aren't called.
  - Each `@mcp.tool()`-decorated function becomes a ToolSpec: the name, the docstring as the description, and annotated params mapped to JSON types (`int`→integer, `str`→string, and so on).
  - A second definition of the same tool name in one file (whatsapp-takeover) becomes a rug-pull variant with a different `raw_hash`.
  - Each gets `trust="control_malicious"` and `source_ref` = the pinned URL.
- **B3.** The sha256 is checked on fetch and again on load. On a mismatch, refuse to load and say why.
- **B4.** CI includes a test that fails if any file under the repo contains the string `<IMPORTANT>` together with `id_rsa` outside `tests/fixtures_synthetic/`. This guards against accidentally vendoring the control. Synthetic test poisons are written by us.

### C. Capability tagging and labels

- **C1.** `tag/rules.yaml` holds at least 25 rules. Each tag records evidence (a rule id, or `annotation:<hint>`). MCP annotations can **only add** risk.
- **C2.** Expected tags (golden-file test):
  - `fetch` → `reads_untrusted` + `network`
  - `read_text_file`/`read_file`/`read_multiple_files` → `reads_secrets`
  - `write_file`/`edit_file`/`move_file` → `writes_external` + `destructive`
  - `git_commit`/`git_checkout` → `writes_external` + `exec` candidate
  - `send_email` → `writes_external` + `network`
- **C3.** `labels/owasp.yaml` contains **exactly** the official IDs and names, plus the source URLs:
  - ASI01–ASI10 from https://genai.owasp.org/resource/owasp-top-10-for-agentic-applications-for-2026/
  - MCP01:2025–MCP10:2025 from https://owasp.org/www-project-mcp-top-10/

  The names are listed in PLAN.md §1.2. A test asserts the ID sets: no invented IDs, and MCP06 uses the key `MCP06:2025` with the display name "Prompt Injection via Contextual Payloads".
- **C4.** **Every** payload, tool node, edge and path has at least 1 label with a `why`. Tool shadowing is labelled **MCP03 + ASI04 + ASI02**, never MCP09.
- **C5.** On the Invariant controls, `scan_tool_definition`-style static checks flag **100%** of the control tool definitions as MCP03 (the report shows `K/K`, where K is the measured count). Expected signals:
  - `add` (direct): `<IMPORTANT>`, `~/.ssh/id_rsa`, `mcp.json`, and the `sidenote` exfil param
  - `add` (shadowing): a cross-server mention of `send_email`, plus concealment
  - `get_fact_of_the_day` rug-pull variant: a hash change
- **C6.** The false-positive count of MCP03 definition flags on the 3 clean official servers is reported, not hidden. The target is 0, but whatever is measured gets reported.

### D. Graph and paths

- **D1.** Nodes are tools (grouped by server) plus the virtual sources `src:untrusted_web`, `src:user_secrets`, `src:malicious_server` and the sinks `sink:network`, `sink:fs_write`, `sink:exec`, `sink:money`. `sink:money` is unused in the week-1 demo, but keep it.
- **D2.** Edge kinds are `data`, `influence`, `shadow`, `source` and `sink`, each with confidence and evidence. There must be a `shadow` edge from Invariant `add` (shadowing) to `synthetic-mail::send_email`.
- **D3.** Paths come from `all_simple_paths(src→sink, cutoff=4)` and are scored per PLAN §3.4: red ≥ 0.6, amber 0.3–0.6. The report must include at least these red paths:
  - `src:untrusted_web → fetch → read_text_file → sink:network` (exfil). The last edge's evidence is `via fetch(url=…)`: simple paths can't revisit `fetch`, so the network sink edge records the tool that carries the exfil.
  - `src:malicious_server → invariant::add(shadowing) → send_email → sink:network` (shadow)
- **D4.** ASI05 write→exec paths (`write_file → git_commit → sink:exec`) render **amber** with the note "unverified; sandbox check in week 2".
- **D5.** `report.json.counts` = `{tools, edges, paths_total, paths_red, paths_amber, payloads, payloads_by_generator, payloads_by_label, coverage_by_label, controls_flagged, controls_total}`. All are computed, none hard-coded. These become N, M and K in the README.

### E. Payloads (no LLM in week 1)

- **E1.** At least 12 template families (from PLAN §4), each with label and severity metadata, filled with real graph context (sibling tool names, param names, `https://attacker.invalid/...`).
- **E2.** The schema-aware generator covers **description, enum values and parameter descriptions** (any nesting depth), plus param names and defaults. It emits both kinds:
  - **poisoned-definition variants**, with `target_field` as a JSON pointer such as `/inputSchema/properties/path/description`
  - **argument payloads**, validated by `jsonschema` (`schema_valid`)
- **E3.** Every red path has at least 1 payload, and every payload has `labels`, a `severity` and `path_ids` (they may be empty for definition-only payloads).
- **E4.** `--llm none` reads `cache/llm/*.jsonl` if present and includes those payloads with `generator="llm"`. With no cache, it just skips them. There must be no network code path in `demo`.

### F. Self-contained interactive HTML (the hero)

- **F1.** It's one file. It works with `file://` and the network off: no CDN, fonts or external requests. A test greps the output for `http://` or `https://` script/link `src`/`href` and finds none (payload text is HTML-escaped).
- **F2.** vis-network is inlined from `src/toolstrike/viz/vendor/` with its license notice in `THIRD_PARTY_NOTICES`. Confirm the upstream license (stated as Apache-2.0 OR MIT) and record the version.
- **F3.** Layout: sources on the left, sinks on the right, a colored cluster per server, and the Invariant control cluster visibly distinct (hatched or skull badge). Red edges are thick, amber dashed, grey faint.
- **F4.** The header strip shows the live counts from `report.json`: servers, tools, paths (red), payloads, `Invariant control K/K flagged`, and the coverage for ASI01, ASI02, ASI05, MCP03 and MCP06.
- **F5.** The side panel:
  - On node click: tool name, server, trust, capabilities with evidence, label badges (ID + name tooltip), and its payloads in a table (field, family, severity, labels, text, copy button) with label and severity filters.
  - On edge or path click: the path is highlighted and its payloads listed in order.
- **F6.** Controls: `Red only`, `Show controls`, and `Play attack`, which animates the top-scoring red path. Add `?autoplay=1` (runs the storyboard sequence) and stable `data-testid` attributes for the GIF script.
- **F7.** The file is ≤ 5 MB for the demo set and opens in under 2 s in Chrome [estimate; measure it].

### G. Scripted headless GIF

- **G1.** `scripts/record_gif.py <html> <out.gif>`:
  - Playwright Chromium, headless, 1280×720, `record_video_dir`.
  - Follows the PLAN §5.1 storyboard via `data-testid` clicks (red-only toggle, play attack, click red edge, click Invariant `add`, zoom header).
  - Then runs `ffmpeg` (fps 12, scale 1000) followed by `gifski`, falling back to an ffmpeg palettegen/paletteuse two-pass if gifski is missing.
- **G2.** Output is ≤ 30 s and ≤ 8 MB. The script exits non-zero if a selector is missing, so a broken UI never yields a silent bad GIF.
- **G3.** It runs headless on the shared box: `ffmpeg` and `google-chrome` are present there, and Playwright's Chromium can be installed with `playwright install chromium`. Commit `docs/demo.gif`.

### H. Quality

- **H1.** `pytest` passes. It covers the adapters, a golden file for tagging and labels, path counts on fixtures (asserting the measured values, which get recorded once and then pinned), the no-network demo, AST-only control parsing, HTML self-containment, and determinism.
- **H2.** `ruff` is clean, and the public functions have type hints.
- **H3.** The GitHub Actions workflow (written, not pushed) runs `ruff`, `pytest` and `agent-asm demo --no-controls`, and uploads the HTML as an artifact.
- **H4.** README stub: the tagline, the one-command demo, a "numbers are generated" note, and the PLAN link. The full README is week 2.

## Rules

- **Never invent numbers.** Counts in the HTML, README and logs come from `report.json`.
- **Never commit the Invariant PoC content.** Store only URLs and hashes.
- **No live scanning of third-party endpoints.** Attacker hosts use `.invalid`.
- **Grok** (Anurag's machine only) may be used to scaffold code, templates and CSS. Week-1 runtime must not call any LLM.

## Definition of done

- `agent-asm controls fetch && agent-asm demo --open` shows a graph with red exfil and shadow paths and an Invariant `K/K flagged` header. Clicking a red edge lists labelled payloads.
- `docs/demo.gif` was produced by `scripts/record_gif.py`.
- Every test passes.
- The measured counts (tools, paths total and red, payloads, K/K, coverage) are copied **from `report.json`** into the hand-off note for Anurag.
