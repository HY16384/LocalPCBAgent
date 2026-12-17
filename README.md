# LocalPCBAgent

Local neuro-symbolic PCB layout refinement agent built on KiCad, KiCadRoutingTools, and local tool-calling vision-language models.

- Architecture and goals: [DESIGN.md](DESIGN.md)
- Implementation log, benchmarks, and results: [STAGE1_DESIGN.md](STAGE1_DESIGN.md)

## Quick Start

Run fast unit tests:

```sh
.venv/bin/python -m unittest discover tests
```

Start Ollama tuned for 18 GB Apple Silicon Macs (`OLLAMA_FLASH_ATTENTION=1`, `OLLAMA_KV_CACHE_TYPE=q8_0`, `OLLAMA_CONTEXT_LENGTH=12288`):

```sh
# Foreground server
./scripts/ollama_fast.sh

# Or persist env vars for Ollama.app (restart Ollama.app afterward)
./scripts/ollama_fast.sh --apply-launchctl
```

Run a task transaction loop:

```sh
.venv/bin/python -m pcb_agent.loop runs/m2/tasks/charger-near/board runs/out \
  --spec runs/m2/tasks/charger-near/spec.json \
  --policy model --model gemma4:12b-it-qat --images --reasoning none --seconds 210
```
