"""Phase 1, step 4: the critic on the engine's finished boards of the model arm (runs/c5m-neck).

    c5_critic.py ping                      can the model see a picture without tools? One call, with a made-up picture and no board data
    c5_critic.py show TASK --seed 0        writes the first round's request and pictures; free
    c5_critic.py run TASK --seed 0         up to --rounds of critic and engine, --seconds each. Sends pictures of the board: needs the user's permission
Calls count in the ledger of c5_gate.py, with the same cap.
"""
import argparse, json, random, sys, tempfile
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
from c5_gate import OUT, ROOT, TASKS, look
from pcb_agent import critic, manager
from pcb_agent.evaluate import drc
from pcb_agent.project import board_file

NEW = ROOT / "runs/c5m-neck"


def ping(frontier):
    word = "".join(random.choices("ACDEFHJKLMNPRTUVWXY", k=5))
    with tempfile.TemporaryDirectory() as tmp:
        img = Image.new("RGB", (600, 300), "white")
        d = ImageDraw.Draw(img)
        d.text((60, 40), word, font=ImageFont.load_default(90), fill="black")
        d.ellipse([400, 180, 480, 260], fill="blue")
        img.save(p := Path(tmp) / "ping.png")
        a = frontier.ask("Read the picture.", "What five letters does it show, and what colour is the disc?", manager._object(letters=manager._text, colour=manager._text), [p], task="ping")
    print(a, "expected", word, "blue:", "OK" if (a["letters"].replace(" ", ""), a["colour"].lower()) == (word, "blue") else "WRONG")


p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
p.add_argument("what", choices=("ping", "show", "run"))
p.add_argument("task", nargs="?", choices=TASKS)
p.add_argument("--seed", type=int, default=0)
p.add_argument("--rounds", type=int, default=critic.ROUNDS)
p.add_argument("--seconds", type=float, default=900)
p.add_argument("--max-calls", type=int, default=20)
a = p.parse_args()
frontier = manager.Frontier(OUT / "calls.jsonl", a.max_calls)
if a.what == "ping":
    ping(frontier)
else:
    start, f = look(a.task)
    best, spec = NEW / f"runs/seed{a.seed}/model/search" / a.task / "best", json.loads((OUT / "tasks/model" / a.task / "spec.json").read_text())
    base = drc(board_file(start))
    if a.what == "show":
        out = NEW / f"show/{a.task}-seed{a.seed}"
        out.mkdir(parents=True, exist_ok=True)
        text, paths = critic.request(best, spec, f, drc(board_file(best)), base, out)
        (out / "request.txt").write_text(critic.PROMPT + "\n\n---\n\n" + text)
        print(out / "request.txt", *paths, sep="\n")
    else:
        for r in critic.improve(frontier, best, spec, f, base, NEW / f"critic/seed{a.seed}/{a.task}", drc, a.rounds, a.seconds, a.seed, task=a.task, seed_=a.seed):
            print(json.dumps(r), flush=True)
