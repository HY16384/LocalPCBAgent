"""KiCadRoutingTools subprocess wrapper. STAGE1_DESIGN.md section 1.2 explains every safeguard here."""
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

KRT = Path(__file__).resolve().parent.parent / "third_party/KiCadRoutingTools"
SAFE_ARGS = ["--no-fix-drc-settings", "--escalation", "board", "--keep-input-copper"]
SAFE_ENV = {"KICAD_RIP_PREEXISTING": "0", "KICAD_FINALIZE_RIP": "0"}


def krt(script, *args, safe=True, timeout=300):
    """Return (exit code, seconds, log). Exit code 0 does not mean that anything changed."""
    args = [str(a) for a in args]
    if safe and script.startswith("py_router/route"):
        args += SAFE_ARGS
    t = time.monotonic()
    p = subprocess.Popen([sys.executable, "-X", "utf8", str(KRT / script), *args], stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, text=True, start_new_session=True,
                         env={**os.environ, **(SAFE_ENV if safe else {})})
    try:
        log, _ = p.communicate(timeout=timeout)
    except BaseException:
        try:
            os.killpg(p.pid, signal.SIGKILL)   # KRT starts child processes that would outlive it
        except ProcessLookupError:
            pass
        p.wait()
        raise
    return p.returncode, time.monotonic() - t, log


def pattern(net):
    """A --nets argument that matches this net name. KRT treats the names as globs."""
    net = "".join(f"[{c}]" if c in "*?[" else c for c in net)
    return "?" + net[1:] if net[:1] in "-!" else net


def commit():
    return subprocess.run(["git", "-C", str(KRT), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
