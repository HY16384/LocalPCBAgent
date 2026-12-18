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

    def _ask(self):
        body = dict(model=self.model, messages=self.messages, tools=tools(self.images), seed=self.seed * 100_000 + self.requests, temperature=0.3,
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
                legend = render.render_to_png(obs["pcb"], str(out), {**options, "parts": obs["movable"] if obs["bbox"] else []})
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
