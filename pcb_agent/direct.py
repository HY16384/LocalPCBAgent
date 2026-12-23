"""Arm A of Phase 2: the frontier model places and routes the block itself, one edit per answer, in one open conversation without Search.

It gets the same facts and spec as the engine in arm B, and the turns of model.Model: after each routed edit the board is scored and it sees the new state.
"""
import base64
import json

from . import manager, render
from .board import Board
from .manager import CapReached, NoAnswer
from .model import CROP, MODEL_TOOLS, BadReply, Model
from .tools import SCHEMAS

TURNS, SIZE = 30, 1000
NONE = {"type": "object", "properties": {}}
ACTIONS = {**{n: SCHEMAS[n] for n in MODEL_TOOLS},
           "render_crop": dict(description="Look at another net or area. It changes nothing but costs a request.", parameters=CROP),
           "submit": dict(description="Score the moves made with route=false so far; their nets are routed first.", parameters=NONE),
           "abandon": dict(description="Undo the edits since the last score.", parameters=NONE),
           "revert": dict(description="Go back to the best board so far.", parameters=NONE),
           "done": dict(description="End the job: the best board is the result.", parameters=NONE)}

PROMPT = """You are the lead engineer placing and routing one block of a PCB yourself, by editing the board step by step. {opening} Positions are in mm; y grows downwards.

Every routed edit is scored at once. Score = [DRC errors added, open connections, DRC errors, rules of the spec broken, cost], compared in that order; lower is better. Cost = mm of track, 7.5 per via, and mm for connections that cross, parts out of line with their neighbours, and each capacitor's distance to the pin it serves. {result}

- Work in the order an engineer would: first put every part where the circuit wants it, several at a time with place_group (up to 6 parts, with x and y or beside a pad), then route what is open, then shorten detours.
- route=true (the default) routes the moved parts at once. With route=false you can chain moves before one routed edit or submit.
- For an open net use reroute_nets: that net first, then one or two of the nets in its way.
- A worse board stays until you improve it or use revert. Never repeat an edit that did not help.
- After each scored edit you get the new state, a placement picture and a copper picture.

{todo}THE BLOCK
{facts}

THE SPEC (only allowed_refs may move, only allowed_nets may be routed, parts stay in place_bbox)
{spec}

ACTIONS, with the JSON schema of their arguments
{actions}

Answer every message with exactly one JSON object and nothing else: {{"why": "one short sentence", "action": "<name>", "args": {{...}}}}"""


def brief(f, spec, todo=()):
    """`todo`: faults to fix on a board that is laid out already; without it the job is the whole block."""
    how = dict(opening="The parts start scattered and badly routed.", result="The best board you ever reach is the result, so a bad edit costs a request and nothing else.", todo="") if not todo else dict(
        opening="The block is placed and routed already. A review found the faults listed below: fix those and leave the rest as it is.",
        result="Here the last board without more errors, open connections or broken rules than before is the result, even if its cost is higher, so take back an edit you do not like: revert undoes your last scored edit.",
        todo="WHAT TO FIX (move the parts named here, others only if they stand in the way, and reroute the nets this touches; when it is fixed, end with done)\n" + "\n".join(f"- {t}" for t in todo) + "\n\n")
    return PROMPT.format(**how, facts=manager.text(f), spec=json.dumps(spec), actions="\n".join(f"{n}: {a['description']} {json.dumps(a['parameters'])}" for n, a in ACTIONS.items()))


class Direct(Model):
    name = "direct"
    limits = dict(max_non_improving=10 ** 6, stall_limit=10 ** 6, transactions=10 ** 6)   # it goes back to the best board itself

    def __init__(self, talk, turns=TURNS):
        super().__init__(talk.frontier.model)
        self.talk, self.turns, self.sent = talk, turns, 0

    def describe(self):
        return dict(model=self.model, turns=self.turns, size=SIZE)

    def act(self, obs):
        if self.waiting == "revert":   # Model.act looks for the edit that ended a transaction, and this one had none
            self.waiting = None
        try:
            name, args = super().act(obs)
        except (CapReached, RuntimeError) as e:   # keep the best board, whatever ended the conversation
            return "escalate", {"reason": str(e)}
        return ("escalate", {"reason": "done"}) if name == "done" else (name, args)

    def _ask(self, offered=None):
        if self.requests >= self.turns:
            raise CapReached(f"{self.turns} requests are used")
        self.requests += 1
        self.stats["requests"] += 1
        blocks = [b for m in self.messages[self.sent:] for b in _blocks(m)] + [dict(type="text", text=f"Requests left after this one: {self.turns - self.requests}.")]
        self.sent = len(self.messages)
        try:
            text = self.note = self.talk.say(blocks)
            self.messages.append({"role": "assistant", "content": text})
            self.sent = len(self.messages)
            a = json.loads(text[text.index("{"):text.rindex("}") + 1])
        except (NoAnswer, ValueError) as e:
            raise BadReply(str(e)) from e
        name, args = a.get("action"), a.get("args") or {}
        if name not in ACTIONS or not isinstance(args, dict):
            raise BadReply(f"no action {name!r} with an object of arguments")
        return name, args

    def _picture(self, obs, options, answer=False):
        """What it asked to see, or after a scored edit both views: the placement, one picture per side with movable parts, and the copper."""
        if not answer:
            for side in render.sides(Board(obs["pcb"]), obs["movable"]):
                super()._picture(obs, dict(active_layer=side, size=SIZE))
        super()._picture(obs, dict(options, size=SIZE), answer)


def _blocks(m):
    """One of Model's messages as content blocks; the brief is the system prompt of the conversation."""
    if m["role"] == "system":
        return []
    if m["role"] == "tool":
        return [dict(type="text", text="Result: " + m["content"])]
    if isinstance(m["content"], str):
        return [dict(type="text", text=m["content"])]
    return [dict(type="text", text=c["text"]) if c["type"] == "text" else manager.picture(base64.b64decode(c["image_url"]["url"].partition(",")[2])) for c in m["content"]]
