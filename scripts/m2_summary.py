"""Summarise model runs: score, how valid the tool calls were, and where the time went.  m2_summary.py RUN..."""
import collections, json, statistics, sys
from pathlib import Path
for run in map(Path, sys.argv[1:]):
    log = [json.loads(l) for l in (run / "log.jsonl").read_text().splitlines()]
    turns, tx = [r for r in log if r["type"] in ("edit", "control")], [r for r in log if r["type"] == "transaction"]
    end = next((r for r in log if r["type"] == "finish"), {})
    total = lambda k: sum(r.get(k, 0) for r in turns)
    bad = collections.Counter(r["result"]["reason"][:50] for r in turns if r["type"] == "edit" and not r["result"]["ok"])
    print(run.name, "| start", log[0]["score"], "best", end.get("best"), end.get("stop"), "| tx", len(tx), dict(collections.Counter(t["verdict"] for t in tx)),
          "| tools", dict(collections.Counter(r["tool"] for r in turns)), "| requests", total("requests"), "invalid", total("invalid_replies"), "empty", total("empty_transactions"), "server errors", total("server_errors"),
          "| s/turn %.1f" % (statistics.median(r["model_ms"] for r in turns) / 1000 if turns else 0), "| s: model %d krt %d drc %d render %d of %d" % (
              *(total(k) / 1000 for k in ("model_ms", "krt_ms")), sum(t.get("drc_ms", 0) for t in tx) / 1000, total("render_ms") / 1000, end.get("seconds", 0)),
          "| rejected", dict(bad))
