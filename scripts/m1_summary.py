"""Summarise runs/m1/compare: scores, verdicts, rejections and where the time went."""
import collections, json
from pathlib import Path
for run in sorted((Path(__file__).resolve().parent.parent / "runs/m1/compare").iterdir()):
    log = [json.loads(l) for l in (run / "log.jsonl").read_text().splitlines()]
    tx, ed = [r for r in log if r["type"] == "transaction"], [r for r in log if r["type"] == "edit"]
    end = next((r for r in log if r["type"] == "finish"), None)
    why = collections.Counter(r["result"]["reason"].split(":")[0][:45] for r in ed if not r["result"]["ok"])
    print(run.name, "| start", log[0]["score"], "best", end and end["best"], end and end["stop"], "| tx", len(tx), dict(collections.Counter(t["verdict"] for t in tx)),
          "| edits", len(ed), "rejected", sum(why.values()), dict(why), "| s: krt %d drc %d of %d" % (*(sum(t.get(k, 0) for t in tx) / 1000 for k in ("krt_ms", "drc_ms")), end["seconds"] if end else 0))
