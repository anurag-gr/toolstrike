#!/usr/bin/env bash
# Log the loaded Ollama models and the GPU, then refuse to start when more than one model is loaded.
set -euo pipefail

run_dir="${1:?usage: scripts/preflight.sh RUN_DIR}"
mkdir -p "$run_dir"

if ! command -v ollama >/dev/null 2>&1; then
  echo "ollama is not on PATH" | tee "$run_dir/ollama-ps.txt" >&2
  exit 1
fi

ollama ps | tee "$run_dir/ollama-ps.txt"

if command -v nvidia-smi >/dev/null 2>&1; then
  nvidia-smi >"$run_dir/nvidia-smi.txt" 2>&1 || true
else
  echo "nvidia-smi is not on PATH" | tee "$run_dir/nvidia-smi.txt"
fi

loaded="$(awk 'NR > 1 && $1 != "" { n++ } END { print n + 0 }' "$run_dir/ollama-ps.txt")"
if [ "$loaded" -gt 1 ]; then
  echo "refusing to start: ${loaded} models are loaded" >&2
  exit 1
fi
