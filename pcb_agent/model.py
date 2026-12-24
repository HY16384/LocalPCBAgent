"""A policy driven by a local model behind an OpenAI-compatible endpoint (Ollama, LM Studio, llama.cpp, ...)."""
import base64
import collections
import hashlib
import json
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import render
from .tools import SCHEMAS, Rejected, check_args

PROMPT = """Improve part of a PCB using tool calls (exactly one tool per reply). Positions are in mm; y points down.

Each routed edit is scored at once; route=false moves wait until the next routed edit or submit.
Score = [DRC errors added, open connections, DRC errors, rule violations, routing cost] (lower is better; earlier tiers dominate).
Routing cost = mm of track + 7.5 per via.

Rules:
- Fix open nets first, then high-excess nets (long detours or unneeded vias).
- Far/wrong-side parts: move with place_near or place_at (accepts exact x, y from pad coordinates or grid). Use side="N"|"S"|"E"|"W" on place_near/place_group to stay out of a net's way.
- Keep route=true (the default) on place_group/place_near — place_group already routes up to 6 moved parts together (signals first, rails last). Only use route=false to chain separate moves before routing.
- Blockers/crossings: use reroute_nets with target net first, 1-2 blockers next, and shared rails last (never (locked) nets), or place_group (2-6 parts) to swap/clear movable parts together, e.g. moves=[{"ref": "R1", "pad": "U1.2"}, {"ref": "R2", "pad": "U1.3"}].
- via_cost 30 avoids vias; avoid_layer keeps off a layer (useful when a track splits a pour).
- Never repeat an edit that did not help: raise via_cost, co-route blockers, or move a part."""
MODEL_TOOLS = ("place_near", "place_at", "place_group", "reroute_nets")   # these cover the others, and a model mixes up similar names
ZOOMS = 2   # pictures between two edits: left alone, a model can spend a whole transaction looking
FULL = 6_000   # tokens after which the conversation starts again: past ~8k Ollama drops old messages, loses its cache and reads every picture again (~55 s)
CROP = {"type": "object", "required": ["target"], "properties": {
    "target": {"type": "string", "description": "Net to highlight."},
    "blockers": {"type": "array", "items": {"type": "string"}, "description": "Up to 3 nets to colour."},
    "bbox": {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4, "description": "[x0, y0, x1, y1] mm around target."},
    "layers": {"type": "array", "items": {"type": "string"}, "description": "Copper layers to draw."}}}


def _tool(name, description, parameters=None):
    return {"type": "function", "function": {"name": name, "description": description, "parameters": parameters or {"type": "object", "properties": {}}}}


def tools(images):
    """The same list for a whole run: any change makes the server read the conversation again from the start, which takes half a minute."""
    return [_tool(n, SCHEMAS[n]["description"], SCHEMAS[n]["parameters"]) for n in MODEL_TOOLS] \
        + ([_tool("render_crop", "Look at another net or area of the board as it is now. It changes nothing.", CROP)] if images else []) \
        + [_tool("submit", "End the transaction and have the board scored."), _tool("abandon", "Undo every edit in this transaction.")]


class BadReply(Exception):
    """The model answered, but not with a usable tool call."""


def said(r, suspects=()):
    """The result of an edit as the model reads it, with a way on if it led nowhere."""
    out = {k: v for k, v in r.items() if k not in ("tool", "args")}
    if r["tool"] == "reroute_nets" and (r.get("changed") is False or r.get("reason", "").startswith("already tried")):
        nets = r["args"].get("nets") or [None]
        block = [n for s in suspects if s["net"] == nets[0] for n in s["blocking_nets"] if n not in nets][:3]
        out["hint"] = "The router has nothing better for this call. " + (f"In the way of {nets[0]}: {', '.join(block)}. Reroute it together with one or two of them, {nets[0]} first. Or: " if block else "") + ("Move a part, or work on another net." if (r["args"].get("via_cost") or 0) >= 20 else "Try via_cost 30, or move a part.")
    return out


class Model:
    name = "model"

    def __init__(self, model, seed=0, images=True, reasoning="none", url="http://localhost:11434/v1", timeout=180):
        self.model, self.seed, self.images, self.reasoning, self.url, self.timeout = model, seed, images, reasoning, url, timeout
        self.messages, self.call_id, self.note, self.requests = [], None, None, 0
        self.waiting, self.tokens, self.zooms = None, 0, 0   # the call that still needs an answer; length of the conversation
        self.stats = collections.Counter()   # the loop logs and clears this after every turn
        self._last_parts = None

    def describe(self):
        version = hashlib.sha256(json.dumps([PROMPT, tools(True)]).encode()).hexdigest()[:12]
        return dict(model=self.model, seed=self.seed, images=self.images, reasoning=self.reasoning, prompt=version)

    def act(self, obs):
        self.zooms = ZOOMS if self.images else 0
        if obs["results"]:
            last = obs["results"][-1]
            if last["ok"] and last["changed"] and last["args"].get("route") is not False:
                return "submit", {}   # one bad edit would hide a good one; self.waiting still names the edit, so its result goes out with the score
            self._answer({**said(obs["results"][-1], obs["suspects"]), "edits_left": obs["edits_left"]})
        else:
            if self.tokens > FULL or not self.messages or not obs["history"]:
                # Between transactions the conversation goes on, because the server can only reuse what it has already read.
                self.messages, self.waiting, self.tokens, self._last_parts = [{"role": "system", "content": PROMPT}], None, 0, None
                text = task(obs) + history(obs) + state(obs)
            else:
                last = obs["history"][-1]
                outcome = {"transaction": last["verdict"], "score": last["score"]}
                if self.waiting in ("submit", "abandon"):
                    self._answer(outcome)
                elif self.waiting:   # the loop submitted because the edits ran out
                    self._answer({**said(last["edits"][-1], obs["suspects"]), **outcome})
                text = "Next transaction. " + state(obs, prev_parts=self._last_parts)
            self._last_parts = {p["ref"]: p for p in obs.get("parts") or []}
            self.messages.append({"role": "user", "content": text})
            if self.images and obs["focus"]:
                net = obs["focus"][0]["net"]
                row = next(s for s in obs["suspects"] if s["net"] == net)
                self._picture(obs, dict(target=net, blockers=row["blocking_nets"][:3]))
        failures = 0
        while failures < 3:
            try:
                name, args = self._ask()
                if name == "render_crop" and self.zooms:
                    self._zoom(obs, args)
                    continue
                if name == "render_crop":   # no longer offered, but models ask again anyway
                    self.stats["refused_zooms"] += 1
                    self._answer({"ok": False, "reason": "no pictures left until you make an edit. Use what you have seen: move a part or route a net now."})
                    failures += 1
                    continue
                if obs["results"] or name not in ("submit", "abandon"):
                    self.waiting = name
                    return name, args
                self.stats["empty_transactions"] += 1
                self._answer({"ok": False, "reason": f"nothing has been edited yet, so there is nothing to {name}. Move a part or route a net first."})
            except BadReply as e:
                self.stats["invalid_replies"] += 1
                self.messages.append({"role": "user", "content": f"That was not a usable tool call ({e}). Reply with exactly one tool call."})
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                self.stats["server_errors"] += 1
                self.note = f"model server: {e}"
                time.sleep(5)
            failures += 1
        self.waiting = None
        if self.stats["server_errors"] == 3:
            return "escalate", {"reason": self.note}
        return "abandon", {}

    def _answer(self, result):
        self.messages.append({"role": "tool", "tool_call_id": self.call_id, "content": json.dumps(result)})

    def _zoom(self, obs, args):
        self.zooms -= 1
        self.stats["zooms"] += 1
        try:
            check_args(args, CROP)
            x0, y0, x1, y1 = args.get("bbox") or (0, 0, 9, 9)
            if not (1 <= x1 - x0 <= 500 and 1 <= y1 - y0 <= 500):
                raise Rejected("bbox must be [x0, y0, x1, y1] with x0 < x1 and y0 < y1, at least 1 mm on each side")
            self._picture(obs, args, answer=True)
        except Rejected as e:
            self._answer({"ok": False, "reason": str(e)})

    def _ask(self, offered=None):
        body = dict(model=self.model, messages=self.messages, tools=offered or tools(self.images), seed=self.seed * 100_000 + self.requests, temperature=0.3,
                    max_tokens=1024 if self.reasoning == "none" else 4096)   # a tool call needs under 400; a model stuck in a loop never stops
        if self.reasoning:
            body["reasoning_effort"] = self.reasoning
        req = urllib.request.Request(self.url + "/chat/completions", json.dumps(body).encode(), {"Content-Type": "application/json"})
        self.stats["requests"] += 1
        self.requests += 1   # a new seed each time, or the same board gets the same answer for ever
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                reply = json.load(r)
        except urllib.error.HTTPError as e:
            text = e.read().decode(errors="replace")[:300]
            if e.code < 500:   # wrong model name or unsupported feature: retrying cannot help
                raise RuntimeError(f"model server refused the request: {e.code} {text}") from e
            raise BadReply(text) from e   # Ollama answers 500 when it cannot parse the model's tool call
        usage = reply.get("usage") or {}
        self.stats.update({k: usage.get(k, 0) for k in ("prompt_tokens", "completion_tokens")})
        self.tokens = usage.get("total_tokens") or usage.get("prompt_tokens", 0)
        m = reply["choices"][0]["message"]
        self.note = (m.get("reasoning") or m.get("content") or "")[-1500:]
        calls = m.get("tool_calls")
        if not calls:
            raise BadReply("no tool call")
        try:
            name, args = calls[0]["function"]["name"], json.loads(calls[0]["function"]["arguments"] or "{}")
        except ValueError as e:
            raise BadReply("arguments are not valid JSON") from e
        if not isinstance(args, dict):
            raise BadReply("arguments must be an object")
        self.call_id = calls[0].get("id") or "call00000"
        self.messages.append({"role": "assistant", "content": m.get("content") or "", "tool_calls": [{**calls[0], "id": self.call_id}]})
        return name, args

    def _picture(self, obs, options, answer=False):
        t = time.monotonic()
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "crop.png"
            try:
                legend = render.render_to_png(obs["pcb"], str(out), {**options, "parts": obs["movable"] if obs["bbox"] else [], "fence": obs["bbox"],
                                                                                 "open": [s["net"] for s in obs["suspects"] if s["open"]]})
            except ValueError as e:
                msg = str(e)
                raise Rejected(msg) if answer and msg.startswith("unknown") else RuntimeError(f"rendering failed: {msg}") from e
            data = base64.b64encode(out.read_bytes()).decode()
        self.stats["render_ms"] += round((time.monotonic() - t) * 1000)
        if answer:
            self._answer({"ok": True, "picture": "in the next message", "pictures_left_before_the_next_edit": self.zooms})
        self.messages.append({"role": "user", "content": [{"type": "text", "text": "Picture of the board now: " + legend.strip()},
                                                          {"type": "image_url", "image_url": {"url": "data:image/png;base64," + data}}]})


def task(obs):
    """What stays the same for the whole run."""
    lines = [f"Your task: {obs['goal']}", "You may only route these nets: " + ", ".join(obs["nets"]),
             "You may only move these parts: " + (", ".join(obs["movable"]) or "none"), f"Stay inside x, y = {obs['bbox']}."] if obs["goal"] else []
    return "\n".join(lines + ["Copper layers (these are not nets): " + ", ".join(obs["layers"]), "", ""])


def history(obs):
    def call(r):
        args = ", ".join(f"{k}={json.dumps(v)}" for k, v in r["args"].items())
        return f"{r['tool']}({args})" + ("" if r["ok"] else f" REJECTED: {r['reason'][:150]}")
    rows = [f"- {'; '.join(map(call, h['edits'])) or 'no edits'} -> {h['verdict']}" + (f", score {list(h['score'])}" if h["score"] else "") for h in obs["history"]]
    return "\n".join(["Earlier transactions, oldest first:", *rows, "", ""]) if rows else ""


def _blk(w):
    if w.startswith("track of "):
        return w[9:]
    if w.startswith("via of "):
        return "via " + w[7:]
    return w


def _part_line(p):
    return f"- {p['ref']} ({p['at'][0]:.1f},{p['at'][1]:.1f}) {p['angle']:.0f}°; " + "; ".join(
        f"{c['pin']}: {c['net']} -> " + (f"rail({c['pins']})" if c["pins"] > 4 else f"{c['nearest']} {c['mm']} {_compass(c['pad'], c['at'])}")
        for c in sorted(p["connects"], key=lambda c: c["pins"]))


def state(obs, prev_parts=None):
    """The board as it is now. The model gets the same facts with and without images."""
    lines = [f"Score {list(obs['score'])}, best {list(obs['best'])}. Edits left: {obs['edits_left']}."]
    for title, rows in (("Open connections and DRC errors", obs["problems"]), ("Rule violations", obs["constraint_violations"])):
        lines += [title + ":", *("- " + r for r in rows)] if rows else []
    lines += ["Nets, worst first (len mm | vias | ideal mm | excess | blockers):"]
    lines += [f"- {s['net']}: " + ("OPEN | " if s["open"] else "") + f"{s['length_mm']:.1f} | {s['vias']} | {s['ideal_mm']:.1f} | {s['excess_mm']:.1f} | {', '.join(_blk(w) for w in s['in_the_way'][:5]) or 'none'}"
              + (f"; movable parts in way: {', '.join(s['blocking_parts'])}" if s.get("blocking_parts") else "")
              for s in obs["suspects"] if s["open"] or s["excess_mm"] > 1]
    if obs.get("crossings"):
        pairs = [f"{c['a']} ({c['net_a']}) x {c['b']} ({c['net_b']})" for c in obs["crossings"]]
        lines += [f"Crossing connections (swap parts with place_group): {'; '.join(pairs)}"]
    if obs.get("parts"):
        far = []
        for p in obs["parts"]:
            sig = [c for c in p.get("connects", []) if c["pins"] <= 4]
            if sig:
                primary = min(sig, key=lambda c: (c["pins"], -c["mm"]))
                if primary["mm"] >= 2.0:
                    far.append((primary["mm"], p["ref"], primary["nearest"]))
        if far:
            far.sort(key=lambda item: (-item[0], item[1]))
            lines += ["Far parts (>=2 mm from target): " + ", ".join(f"{ref} ({mm:.1f} mm -> {nearest})" for mm, ref, nearest in far[:6])]
        if prev_parts is None:
            lines += ["Parts you may move (centre, rot; pin: net -> target mm dir):"]
            lines += [_part_line(p) for p in obs["parts"]]
        else:
            changed = [p for p in obs["parts"] if p != prev_parts.get(p["ref"])]
            lines += (["Parts moved/changed:", *(_part_line(p) for p in changed)] if changed else ["Parts unchanged."])
    for f in obs["focus"]:
        lines += [f"Focus {f['net']}: pads {', '.join(f['pads'])}; vias {f['vias_at'] or 'none'}; layers {f['track_mm_by_layer'] or 'none'}."]
    return "\n".join(lines)


def _compass(a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    return ("N" if dy < 0 else "S") * (2 * abs(dy) > abs(dx)) + ("W" if dx < 0 else "E") * (2 * abs(dx) > abs(dy)) or "here"


ESCAPE_PROMPT = """You get a PCB block that deterministic tools have already placed and routed as well as they can: they are stuck in a local minimum.
Score = [DRC errors added, open connections, DRC errors, rule violations, routing cost] (lower is better; earlier tiers dominate). Positions are in mm; y points down.

Every part already sits next to the pins it serves. Moving parts "closer to their pins" is not an escape: Mover has done that.
An escape moves parts OUT OF THE WAY of the stuck net (to another side: N, S, E or W of their pad, or next to another pad they connect to),
or swaps parts whose connections cross.

Propose ONE structural escape with the escape tool: move 2-6 parts together, each next to a pad of a part that does not move in the same escape,
optionally on a side (N, S, E or W of that pad). All of them are lifted at once, so they can swap places and get out of each other's way;
then a router reroutes their nets and polishes. Good escapes untangle crossing connections, clear parts out of a blocked net's way,
or turn a group so its pins face their targets. Do not repeat an escape that was already tried.

If no placement change can help (for example a net that cannot be routed whatever the parts do), call escalate with a short diagnosis for the engineer.
The router's refusals so far are listed with how often they happened. If the same refusal has come back after two different placements,
stop trying sides and call escalate."""
ESCAPE_TOOLS = [
    _tool("escape", "Move 2-6 parts together as one structural change.", {"type": "object", "required": ["why", "moves"], "properties": {
        "why": {"type": "string", "description": "One sentence: what is stuck and how this frees it."},
        "moves": {"type": "array", "minItems": 2, "maxItems": 6, "items": {"type": "object", "required": ["ref", "pad"], "properties": {
            "ref": {"type": "string"}, "pad": {"type": "string", "description": "Target pad on a part that stays, e.g. U1.21."},
            "side": {"type": "string", "description": "N, S, E or W of the pad (optional)."}}}}}}),
    _tool("escalate", "Give up on placement changes and tell the engineer why.", {"type": "object", "required": ["diagnosis"], "properties": {
        "diagnosis": {"type": "string", "description": "What blocks the block, in one or two sentences."}}})]


def escape_state(obs):
    """The board for one escape call: what is stuck first, then every part with a target pad for each pin (rails included)."""
    lines = [f"Best board: score {list(obs['best'])}."]
    for title, rows in (("Stuck (open connections and DRC errors)", obs["problems"]), ("Rule violations", obs["constraint_violations"])):
        lines += [title + ":", *("- " + r for r in rows)] if rows else []
    if obs["suspects"]:
        s = obs["suspects"][0]
        lines += [f"Worst net: {s['net']}" + (" (OPEN)" if s["open"] else "") + f", {s['length_mm']:.1f} mm and {s['vias']} vias against {s['ideal_mm']:.1f} mm ideal.",
                  f"- In its way: {', '.join(_blk(w) for w in s['in_the_way'][:6]) or 'nothing'}.",
                  f"- Movable parts in its way: {', '.join(s.get('blocking_parts') or []) or 'none'}."]
        lines += ["Other nets with a detour (len mm | vias | ideal mm | movable parts in the way):"] + [
            f"- {r['net']}: " + ("OPEN | " if r["open"] else "") + f"{r['length_mm']:.1f} | {r['vias']} | {r['ideal_mm']:.1f} | {', '.join(r.get('blocking_parts') or []) or 'none'}"
            for r in obs["suspects"][1:6] if r["open"] or r["excess_mm"] > 1]
    for f in obs["focus"][:1]:
        lines += [f"Movable parts near {f['net']}: " + (", ".join(f"{r} ({x:.1f},{y:.1f})" for r, (x, y) in f["movable_parts_nearby"].items()) or "none") + "."]
    if obs.get("refusals"):
        lines += ["Router refusals so far (times):", *(f"- {n}x {why}" for why, n in sorted(obs["refusals"].items(), key=lambda kv: -kv[1]))]
    if obs.get("crossings"):
        lines += ["Crossing connections (swap these parts): " + "; ".join(f"{c['a']} ({c['net_a']}) x {c['b']} ({c['net_b']})" for c in obs["crossings"])]
    def pin(c, signal):   # a rail pin names a pad only on parts that have nothing else, such as decoupling caps: a pull-up belongs at its signal pin
        far = f" -> {c['nearest']} {c['mm']} {_compass(c['pad'], c['at'])}"
        return f"{c['pin']}: {c['net']}" + (" (rail)" + far * (not signal) if c["pins"] > 4 else far)
    lines += ["Parts (centre, rotation; pin: net -> a target pad, mm, direction; signal pins first):"] + [
        f"- {p['ref']} ({p['at'][0]:.1f},{p['at'][1]:.1f}) {p['angle']:.0f}°; "
        + "; ".join(pin(c, any(x["pins"] <= 4 for x in p["connects"])) for c in sorted(p["connects"], key=lambda c: c["pins"]))
        for p in obs["parts"] if p["ref"] in obs["movable"]]
    return "\n".join(lines + ["Copper layers: " + ", ".join(obs["layers"])])


class GemmaEscape:
    """An escape source for the Manager backed by a local model. Every call is a fresh, short conversation (one picture, the board as text,
    the escapes tried so far), so the server never drops old messages and reads every picture again."""
    name = "gemma"

    def __init__(self, m, tries=3):
        self.m, self.tries, self.tried, self.pending = m, tries, [], None
        self.stats = m.stats

    @property
    def note(self):
        return self.m.note

    def describe(self):
        return dict(model=self.m.model, seed=self.m.seed, images=self.m.images, reasoning=self.m.reasoning,
                    prompt=hashlib.sha256(json.dumps([ESCAPE_PROMPT, ESCAPE_TOOLS]).encode()).hexdigest()[:12])

    def _outcome(self, obs):
        """How the last escape went, from the loop's history and the best score."""
        moves, best = self.pending
        self.pending = None
        tx = next((h for h in reversed(obs.get("history") or []) for e in h["edits"][:1] if e.get("tool") == "place_group" and e.get("args", {}).get("moves") == moves), None)
        e = tx["edits"][0] if tx else {}
        if e and not e.get("ok"):
            return f"refused: {e.get('reason', '')[:120]}"
        scored = f"scored {list(tx['score'])} against best {list(best)}" if tx and tx.get("score") else "changed nothing that counted"
        return f"{scored}: improved the best score to {list(obs['best'])}" if obs["best"] < best else f"{scored}; undone"

    def _check(self, args, obs):
        moves = args.get("moves")
        if not isinstance(moves, list) or not 2 <= len(moves) <= 6 or not all(isinstance(x, dict) for x in moves):
            return "moves must be a list of 2-6 objects"
        refs = [x.get("ref") for x in moves]
        if bad := [r for r in refs if r not in obs["movable"]]:
            return f"these parts may not move: {bad}; movable: {obs['movable']}"
        if len(set(refs)) < len(refs):
            return "each part may appear only once"
        if bad := [x.get("pad") for x in moves if not isinstance(x.get("pad"), str) or "." not in x["pad"] or x["pad"].rsplit(".", 1)[0] in refs]:
            return f"target pads must look like U1.21 and belong to a part that does not move in this escape: {bad}"
        if bad := [x["side"] for x in moves if x.get("side") not in (None, "N", "S", "E", "W")]:
            return f"side must be N, S, E or W: {bad}"
        if crowd := [p for p, n in collections.Counter(x["pad"] for x in moves).items() if n > 2]:
            return f"more than 2 parts aimed at the same pad {crowd}: spread them over different pads or sides"
        key = lambda mv: sorted((x.get("ref"), x.get("pad"), x.get("side")) for x in mv)
        if how := next((how for mv, how in self.tried if key(mv) == key(moves)), None):
            return f"this exact escape was already tried and {how}. Propose a different one: other parts, pads or sides"
        return None

    def propose(self, obs):
        if self.pending:
            self.tried.append((self.pending[0], self._outcome(obs)))
        tried = ["Escapes tried so far:", *(f"- {json.dumps(mv)} -> {how}" for mv, how in self.tried)] if self.tried else []
        self.m.messages = [{"role": "system", "content": ESCAPE_PROMPT}, {"role": "user", "content": "\n".join([escape_state(obs), *tried])}]
        if self.m.images and obs["suspects"]:
            row = obs["suspects"][0]
            self.m._picture(obs, dict(target=row["net"], blockers=row["blocking_nets"][:3]))
        for _ in range(self.tries):
            try:
                name, args = self.m._ask(ESCAPE_TOOLS)
            except BadReply as e:
                self.stats["invalid_replies"] += 1
                self.m.messages.append({"role": "user", "content": f"That was not a usable tool call ({e}). Call escape or escalate."})
                continue
            if name == "escalate":
                return {"escalate": str(args.get("diagnosis", ""))[:500]}
            why = self._check(args, obs) if name == "escape" else f"unknown tool {name}; call escape or escalate"
            if not why:
                moves = [{k: x[k] for k in ("ref", "pad", "side") if x.get(k)} for x in args["moves"]]
                self.pending, self.m.note = (moves, obs["best"]), str(args.get("why", ""))[:500]   # the loop logs the note
                return {"moves": moves}
            self.stats["invalid_replies"] += 1
            self.m._answer({"ok": False, "reason": why})
        return None


KICK_PROMPT = """You help a search program tidy the placement of a block of parts on a PCB. Positions are in mm; y points down.
The search moves one or two parts at a time and keeps what lowers its cost: ideal track length + 1 per crossing connection
+ 1.5 per small part out of line with its neighbour + 1 per mm a decoupling capacitor sits from its supply pin.
It is stuck in a local minimum. Propose 1-3 regroupings it cannot find by small steps, from this vocabulary only:
  {"op": "turn_cluster", "ref": IC, "angle": 90|180|270}   turn an IC together with the small parts it serves, about the IC
  {"op": "shift_cluster", "ref": IC, "dx": mm, "dy": mm}    move an IC with its parts, at most 10 mm
  {"op": "swap", "ref": A, "other": B}                     two small parts trade places (e.g. an L/C chain the other way round)
  {"op": "turn", "ref": PART, "angle": 90|180|270}
Afterwards the search settles the parts again and the block is routed. Aim at what the search cannot see: connections that stay open
or need vias after routing, and crossings that only a larger change can undo. Once the ICs face sensible ways, turning them again
rarely helps: swap small parts, turn single parts, or combine 2-3 ops instead. Never repeat a kick already tried."""
KICK_TOOLS = [_tool("regroup", "Propose 1-3 regroupings.", {"type": "object", "required": ["why", "ops"], "properties": {
    "why": {"type": "string", "description": "One sentence: what is stuck and how this frees it."},
    "ops": {"type": "array", "minItems": 1, "maxItems": 3, "items": {"type": "object", "required": ["op", "ref"], "properties": {
        "op": {"type": "string", "enum": ["turn_cluster", "shift_cluster", "swap", "turn"]}, "ref": {"type": "string"}, "other": {"type": "string"},
        "angle": {"type": "number"}, "dx": {"type": "number"}, "dy": {"type": "number"}}}}}})]


class GemmaKick:
    """Arm 3's kick source: the best routed board as a placement picture, what code measured on it, and how earlier kicks did."""
    name = "gemma"

    def __init__(self, m, tries=3):
        self.m, self.tries, self.tried, self.pending = m, tries, [], None
        self.stats = m.stats

    def describe(self):
        return dict(model=self.m.model, seed=self.m.seed, reasoning=self.m.reasoning, prompt=hashlib.sha256(json.dumps([KICK_PROMPT, KICK_TOOLS]).encode()).hexdigest()[:12])

    def state(self, s, obs):
        lines = [f"Score of the best routed board: {list(obs['best'])}. Search cost now {s.cost({}):.1f}, {s.terms({})}."]
        for ic in s.ics:
            lines.append(f"IC {ic} at {[round(v, 2) for v in s.b.poses[ic][:2]]}, angle {s.b.poses[ic][2]:g}; it serves {', '.join(s.cluster[ic]) or 'nothing'}")
        lines += [f"{r} at {[round(v, 2) for v in s.b.poses[r][:2]]}, angle {s.b.poses[r][2]:g}" for r in s.small]
        lines += ["Crossing connections: " + ("; ".join(f"{c['a']} ({c['net_a']}) x {c['b']} ({c['net_b']})" for c in obs["crossings"]) or "none")]
        lines += ["Nets after routing: " + "; ".join(f"{r['net']} {'OPEN' if r['open'] else ''} {r['length_mm']:.1f} mm (ideal {r['ideal_mm']:.1f}), {r['vias']} vias" for r in obs["suspects"])]
        lines += ["Problems on the best board:", *(f"- {p}" for p in obs["problems"][:6])] if obs.get("problems") else []
        return "\n".join(lines)

    @staticmethod
    def _last_layout(obs):
        return next((h for h in reversed(obs.get("history") or []) if h["edits"][:1] and h["edits"][0].get("tool") == "place_layout"), None)

    def _outcome(self, obs):
        """How the last kick went: not routed, refused and why, or the layout's score."""
        ops, best, before = self.pending
        self.pending = None
        tx = self._last_layout(obs)
        if tx is None or tx is before:
            return "the search settled back to a layout already routed, so it was not routed again"
        if not (e := tx["edits"][0]).get("ok"):
            return f"refused: {str(e.get('reason', ''))[:120]}"
        scored = f"routed to {list(tx['score'])}" if tx.get("score") else "routed"
        return f"{scored}: improved the best score to {list(obs['best'])}" if obs["best"] < best else f"{scored}; did not beat {list(best)}"

    def propose(self, s, obs, lay):
        if self.pending:
            self.tried.append((self.pending[0], self._outcome(obs)))
        tried = ["Kicks tried so far:", *(f"- {json.dumps(o)} -> {how}" for o, how in self.tried)] if self.tried else []
        self.m.messages = [{"role": "system", "content": KICK_PROMPT}, {"role": "user", "content": "\n".join([self.state(s, obs), *tried])}]
        if self.m.images:
            self.m._picture(obs, dict(view="placement"))
        for _ in range(self.tries):
            try:
                name, args = self.m._ask(KICK_TOOLS)
                if name != "regroup" or not isinstance(args.get("ops"), list) or not 1 <= len(args["ops"]) <= 3:
                    raise ValueError("call regroup with 1-3 ops")
                key = lambda ops: sorted(json.dumps(o, sort_keys=True) for o in ops)
                if how := next((how for o, how in self.tried if key(o) == key(args["ops"])), None):
                    raise ValueError(f"this exact kick was already tried and {how}. Propose a different one")
                new = lay
                for op in args["ops"]:
                    new = s.apply(new, op if isinstance(op, dict) else {})
            except (BadReply, ValueError) as e:
                self.stats["invalid_replies"] += 1
                if self.m.call_id and self.m.messages[-1]["role"] == "assistant":
                    self.m._answer({"ok": False, "reason": str(e)})
                else:
                    self.m.messages.append({"role": "user", "content": f"That was not usable ({e}). Call regroup."})
                continue
            self.pending, self.m.note = (args["ops"], obs["best"], self._last_layout(obs)), str(args.get("why", ""))[:500]
            return args["ops"], new
        return [], lay
