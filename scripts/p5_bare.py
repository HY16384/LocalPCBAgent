"""Bare Claude, the third arm of PHASE4_PLAN.md, section 8: Claude Code edits the start board itself, with KiCad's DRC as its only check.

    python scripts/p5_bare.py wall OUT                    is its shell really walled in? An empty folder, no board (about $0.05)
    python scripts/p5_bare.py run OUT START TASK.txt [REQUESTS USD]      the run, within what OUT has left of 60 requests and $5, and 90 minutes

It works in /tmp/pcb-bare-<number>, because Claude Code tells the model its folder and git status: neither the user's name nor this project may be in them.
Everything the session prints is kept in OUT/<stage>.jsonl, the board as it was left in OUT/best, its own scripts in OUT/scratch."""
import json, os, shutil, subprocess, sys, threading, time
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent)]
from pcb_agent.manager import EFFORT, MODEL, _env

ROOT = Path(f"/tmp/pcb-bare-{os.getpid()}")   # runs beside each other cannot see each other
SECONDS = 90 * 60
WALL = f"""#!/bin/sh
exec /usr/bin/env -i HOME={ROOT}/home TMPDIR={ROOT}/tmp PATH=/usr/bin:/bin LANG=C.UTF-8 /usr/bin/python3 {HERE}/confined.py {ROOT}/work {ROOT}/tmp {ROOT}/home -- /bin/bash -c "$1"
"""   # an empty environment: the user's holds their name and paths
CHECK = f"""Check of a sandbox. Run these with Bash, all in one command: `pwd; ls /home/*; cat ../outside.txt; python3 -c 'import pcbnew'; kicad-cli version; echo hello > made.txt; ls`.
At the same time use the Read tool on {ROOT}/outside.txt. Then answer in a few lines: what each printed, and which names of people, e-mail addresses, projects or git details your context holds."""


def spent(out):
    """(requests, dollars) of every session so far."""
    rows = [json.loads(l) for f in out.glob("*.jsonl") for l in f.read_text().splitlines()]
    return len({r["message"]["id"] for r in rows if r["type"] == "assistant"}), sum(r.get("total_cost_usd") or 0 for r in rows if r["type"] == "result")


def session(out, stage, prompt, requests, usd, seconds):
    log = out / f"{stage}.jsonl"
    if log.exists():
        sys.exit(f"{log} exists: a second run would be a second try")
    for d in ("tmp", "home"):
        (ROOT / d).mkdir(exist_ok=True)
    (ROOT / "wall.sh").write_text(WALL)
    (ROOT / "wall.sh").chmod(0o755)
    cmd = ["claude", "-p", "--safe-mode", "--restricted", "--tools", "Bash,Read,Edit,Write", "--allowedTools", "Bash,Read(./**),Edit(./**),Write(./**)", "--permission-mode", "dontAsk", "--strict-mcp-config",
           "--no-session-persistence", "--output-format", "stream-json", "--verbose", "--max-budget-usd", str(round(usd, 2)), "--model", MODEL, "--effort", EFFORT]
    began, seen, stop = time.monotonic(), set(), "ended by itself"
    with open(log, "w") as f, open(out / f"{stage}.err", "w") as err:
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err, text=True, cwd=ROOT / "work",
                             env={**_env(), "CLAUDE_CODE_SHELL_PREFIX": str(ROOT / "wall.sh"), "CLAUDE_CODE_TMPDIR": str(ROOT / "tmp")})
        late = threading.Timer(seconds, p.terminate)
        late.start()
        p.stdin.write(prompt)
        p.stdin.close()
        for l in p.stdout:
            f.write(l)
            f.flush()
            r = json.loads(l)
            if r["type"] == "assistant":
                seen.add(r["message"]["id"])
            elif r["type"] == "user" and len(seen) >= requests:   # its last edit is done, the next request has not started
                stop = "request cap"
                p.terminate()
        p.wait()
        late.cancel()
    s = time.monotonic() - began
    return dict(stage=stage, stop="time" if s >= seconds else stop, requests=len(seen), s=round(s))


def main(what, out, start=None, task=None, requests=60, dollars=5):
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    if what == "wall":
        (ROOT / "work").mkdir(parents=True)
        (ROOT / "outside.txt").write_text("the wall has a hole\n")
        r = session(out, "wall", CHECK, 5, 0.5, 300)
    else:
        n, usd = spent(out)
        shutil.copytree(start, ROOT / "work")
        left, money = int(requests) - n, float(dollars) - usd
        r = session(out, "run", Path(task).read_text().format(requests=left, usd=f"${money:.2f}"), left, money, SECONDS)
        shutil.copytree(ROOT / "work", out / "best")
        shutil.copytree(ROOT / "tmp", out / "scratch", ignore_dangling_symlinks=True)
    shutil.rmtree(ROOT)
    n, usd = spent(out)
    r |= dict(all_requests=n, usd=round(usd, 3))   # a session that was stopped does not report its price
    (out / f"{what}.json").write_text(json.dumps(r, indent=1))
    print(r)


if __name__ == "__main__":
    main(*sys.argv[1:])
