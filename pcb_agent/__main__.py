"""Place and route one block of a KiCad board: Claude drafts, the engine cleans up the routing, a two-step check decides whether a fix is needed, and stitching joins the pours.

    python -m pcb_agent BOARD_FOLDER --ics U4 --out runs/my-block --dry-run      free: shows what would be sent to Claude
    python -m pcb_agent BOARD_FOLDER --ics U4 --out runs/my-block                the whole run; again to go on after a stop

Claude is asked through `claude -p` on your own login, without tools. The board folder is only read; the result is in OUT/stitched/best.
"""
import argparse
import sys

from .manager import CapReached, Failed
from .pipeline import Job, Private, Stop

names = lambda s: [x for x in s.split(",") if x]


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m pcb_agent", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("board", help="folder with one .kicad_pcb and its project files")
    p.add_argument("--out", required=True, help="folder of this job; every stage is kept in it")
    p.add_argument("--ics", type=names, default=[], metavar="U4,...", help="the chips to place")
    p.add_argument("--stay", type=names, default=[], metavar="U4,...", help="chips the block is built around that do not move")
    p.add_argument("--parts", type=names, default=[], metavar="C1,...", help="exactly these small parts move; without it Claude chooses them")
    p.add_argument("--unlock", type=names, default=[], metavar="NET,...", help="nets that may be rerouted although some of their tracks are locked. In the working copy only")
    p.add_argument("--dry-run", action="store_true", help="show what would be sent, send nothing")
    p.add_argument("--max-calls", type=int, default=60, help="requests, over all runs in this --out (default %(default)s)")
    p.add_argument("--max-usd", type=float, default=5, help="list price, over all runs in this --out; no request starts once it is reached (default %(default)s)")
    p.add_argument("--rounds", type=int, choices=(0, 1, 2), default=1, help="fix rounds the check may start (default %(default)s)")
    p.add_argument("--pause-before-stitch", action="store_true", help="stop after the check and its fixes, for you to look")
    p.add_argument("--fix", metavar="TEXT", help="your own finding: one fix round for it, whatever the check said")
    p.add_argument("--engine-only", action="store_true", help="without Claude: a rule-made spec and 45 minutes of engine")
    a = p.parse_args(argv)
    try:
        job = Job(a.board, a.out, a.ics, a.stay, a.parts, a.unlock, a.engine_only, a.rounds, a.max_calls, a.max_usd, say=lambda s: print(s, flush=True))
        job.dry_run() if a.dry_run else job.run(a.fix, a.pause_before_stitch)
    except (Stop, Private, ValueError) as e:
        sys.exit(str(e))
    except (CapReached, Failed) as e:
        sys.exit(f"{e}. Nothing is lost: run the same command again to go on, with a higher --max-calls or --max-usd if that is what stopped it")


if __name__ == "__main__":
    main()
