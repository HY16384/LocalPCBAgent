#!/bin/sh
# Tune Ollama for Apple Silicon ~18 GB unified memory (eliminates FP16 KV-cache swap thrashing).
# Usage:
#   scripts/ollama_fast.sh --apply-launchctl   # persist env for Ollama.app / launchctl (restart Ollama.app after)
#   scripts/ollama_fast.sh                     # run `ollama serve` in foreground with fast env vars

export OLLAMA_FLASH_ATTENTION=1
export OLLAMA_KV_CACHE_TYPE=q8_0
export OLLAMA_CONTEXT_LENGTH=12288
export OLLAMA_NUM_PARALLEL=1
export OLLAMA_MAX_LOADED_MODELS=1
export OLLAMA_KEEP_ALIVE=30m

if [ "$1" = "--apply-launchctl" ]; then
  for k in OLLAMA_FLASH_ATTENTION OLLAMA_KV_CACHE_TYPE OLLAMA_CONTEXT_LENGTH OLLAMA_NUM_PARALLEL OLLAMA_MAX_LOADED_MODELS OLLAMA_KEEP_ALIVE; do
    eval v=\$$k
    launchctl setenv "$k" "$v"
    echo "$k=$v"
  done
  echo "Applied via launchctl setenv. Restart Ollama.app (or 'ollama serve') for changes to take effect."
  command -v ollama >/dev/null 2>&1 && ollama ps || true
  exit 0
fi

echo "Starting ollama serve with Flash Attention + q8_0 KV cache (ctx=$OLLAMA_CONTEXT_LENGTH)..."
exec ollama serve
