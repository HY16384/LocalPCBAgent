# Milestone 3 Proposal: Frontier Spec / Deterministic Worker / Local VLM Refiner

Status: revised draft for review (2026-12-18). Milestone 2 stays frozen at `d7fadb3` / `54d070a`. Nothing here has been built yet.

## 1. Why change the setup

Held-out pass 1 (5 tasks, seed 1, 5 min per pipeline; table in `runs/heldout/table-1.txt`):

| Task | Gemma→Scripted | Random→Scripted | Mover | Winner |
|---|---|---|---|---|
| `acoustic-buck-near` | 0 open, 137% | **0 open, 120%** | 0 open, 137% | Random→Scripted |
| `acoustic-buck-far` | 1 open, 183% | 1 open, 188% | **0 open, 120%** | Mover |
| `rp2350-clock-near` | 2 open, 161% | 2 open, 156% | **2 open, 128%** | Mover |
| `hat-charger-far` | 3 open, 1 err, 4301.8 | **3 open, 1 err, 4298.8** | 3 open, 6 err | Random→Scripted |
| `power-gate-far` | 2 open, 3018.9 | 2 open, 3030.4 | 2 open, 3018.9 | Gemma→Scripted = Mover |

Percentages are block cost compared with the designer's.

Two distinct problems came out of the held-out logs:

### 1.1 Architectural mismatch (poor division of labor)
The goal of this project is **offloading iterative layout chores from frontier models**, not making a 12B local model replace a deterministic placer from scratch or act as the EE architect.

- **Gemma wasted its budget on mechanical chores.** On `acoustic-buck-far`, Gemma moved 5 of 6 far parts one by one and never reached `C202`; on `rp2350-clock-near`, it spent 4 of 6 transactions on the unroutable USB pair and never moved 4 other parts. `Mover` won simply by systematically pulling every far part close in 6 moves, then spending 14–18 turns polishing.
- **Gemma shines *after* parts are already near their pins and stuck in a local minimum.** On `charger-near` (a `near` board where Mover stayed stuck at `1 open, 132%`), Gemma used `place_group` + `side` + crossings to jump to **`0 open, 99%` of designer** while Scripted polished the routes.
- **A 12B local model should not invent upfront `hard` EE constraints.** High-level EE intent (`keep FB away from SW`, `input loop small`, `diff pair rules`, `net widths`) takes **one cheap call** from the frontier model (or human engineer) and is what frontier models are already best at. What frontier models waste 30–50 expensive turns on is the iterative *place → route → visually inspect → unstick → polish → escalate* loop.

### 1.2 Four harness bugs and one KRT bottleneck from Pass 1 logs (address in Step 0)
1. **Score accepts new DRC errors to close opens (`hat-charger-far`):** `Mover` went `6 open, 0 err → 3 open, 6 err` and scored it as a new best because `(open, errors, rules, cost)` ranks `open` strictly above `errors`. An edit that adds DRC errors beyond the start board must not win.
2. **`_free_spots` hardcodes `0.2 mm` edge clearance (`hat-charger-far`):** Gemma's tx1 `place_group` was rejected for `copper_edge_clearance: 2` after `_free_spots` approved spots too close to the board edge for `hat`'s `.kicad_dru`.
3. **No memory of multi-edit `finish_failed` transactions (`rp2350-clock-near`):** `self.useless` only records single-edit failures, so Gemma repeated the exact same 2-edit `R7 + R8` `route=false` sequence in tx1, tx2, and tx4 (half its run).
4. **~8k-token / 55 s Ollama latency cliff:** Every fast board spiked from `10–13 s` per turn to **`53–64 s`** on turn 5–6 (`tok=7814–8631` with 5–6 images in context: `acoustic-buck-near`, `acoustic-buck-far`, `rp2350-clock-near`, and `interface-near` in `q-*`).
5. **Slow 4/6-layer KRT passes (`hat-charger-far`, `power-gate-far`):** Single moves took `96–180 s` (`76%` of wall time in KRT on `power-gate-far`), leaving every policy only 2–3 transactions. Before multi-pass search on 4/6-layer boards, we should profile why KRT takes ~100 s there.

---

## 2. The Three Tiers + Plain-Python Manager

Instead of putting Gemma above the script as a blind upfront architect, align each tier with what it actually does best:

| | **Tier 1: Architect** (Frontier Model / Human) | **Tier 2: Mechanical Worker** (Deterministic Script: Mover + Scripted + KRT) | **Tier 3: Local Visual Refiner** (Gemma, pictures + text) | **Manager** (Plain Python) |
|---|---|---|---|---|
| **Owns** | **Hard EE intent**: block scope, width/pair/isolation rules, macro hints | **All mechanical chores**: systematic far-to-near placement, bulk routing, via-polish, DRC | **Visual judgment**: local-minimum escapes, cluster swaps, visual QA, escalation diagnosis | Budgets, scoring, acceptance, rollback, triggering Tier 3 or Escalation |
| **Decides** | `spec.json`: what is electrically required and what the block must achieve | Nearest legal spots obeying `spec.json`, routing order, via costs, routine tidy-up | Which crossed/blocked cluster to reorganize (`place_group` + `side`), or why a block is stuck | When Tier 2 is good enough to ship, when to ask Tier 3 for an escape, when to escalate to Tier 1 |
| **Never** | Iterates on coordinates, traces, or 30+ DRC screenshots | Violates Tier 1 hard rules or accepts new DRC errors | Invents hard EE locks blindly upfront, or wastes turns on single-net reroute chores | Mutates copper or guesses layout geometry |
| **Called** | **Once per block** (+ only on escalation) | First (fast pass) and after every Tier 3 escape | **Only if** Tier 2 leaves opens, high excess, crossings, or visual defects | Continuously |

**Key invariant:** Tier 1's `spec.json` constraints are **hard** (neither Script nor Gemma may violate them). Tier 3's layout proposals are **soft candidates**: executed atomically, polished briefly by Script, and kept only if they improve the board score (with zero new DRC errors).

---

## 3. Contracts

### 3.1 Tier 1 → Local Worker: Block Spec (`spec.json`, hard constraints)
Extends the existing Hybrid Layout Spec (`pcb_agent/spec.py`) with two EE-level fields:

```json
{
  "version": 1,
  "goal": "Buck U2: keep input loop tight; keep FB isolated from SW.",
  "scope": {"allowed_refs": ["C201", "C202", "C206", "R201", "R203", "R204"], "allowed_nets": ["..."], "allowed_bbox": ["..."]},
  "hard_constraints": {
    "net_width": [...],
    "diff_pair": [...],
    "apart": [{"a": "Net-(U2-FB)", "b": "Net-(U2-SW)", "mm": 1.0}]
  },
  "route_first": ["Net-(U2-SW)", "Net-(U2-FB)"],
  "macro_hints": [{"ref": "C201", "near": "U2.3", "side": "W"}]
}
```

- `net_width`, `diff_pair`, `apart`, and **zero new DRC errors** are hard gates enforced by Python/KiCad on every edit.
- `route_first` sets priority order inside deterministic routing.
- `macro_hints` are optional soft starting preferences from the Frontier Model (used by Tier 2's initial placement pass when provided).

### 3.2 Tier 3 (Local VLM) → Script: Structural Escape Proposal (soft candidate)
When Tier 2's deterministic fast pass stalls with opens, crossings, high-via clusters, or >120–125% excess, the Manager shows Gemma the **current rendered board** (already placed and routed!) + compact diagnostics (open nets, crossings, corridor-blocking parts, tried escapes) and asks for **one structural escape** or an **escalation**:

```json
{
  "action": "escape",
  "why": "R3 (ILIM) and R4 (TS) cross; L1 sits East of U1.18 blocking /SW",
  "moves": [
    {"ref": "R3", "pad": "U1.8", "side": "S"},
    {"ref": "R4", "pad": "U1.7", "side": "S"}
  ],
  "route_first": ["Net-(U1-ILIM)", "Net-(U1-TS)"],
  "avoid_layer": null
}
```

- **No single-net reroute chores and no raw coordinate nudges:** Gemma proposes multi-part structural rearrangements (`place_group`, `side`, `route_first`, `avoid_layer`) — the exact edits that moved `charger-near` from `1 open / 130%` to `0 open / 99%`.
- **Atomic execution + equal polish:** Script executes `moves` atomically via `place_group` (lifting all named parts together so Mover's previous spots don't block the swap — fixing the old `Mover → Gemma` trap we saw on `interface-near`), then immediately runs a short deterministic `Scripted` polish pass (e.g., 2–3 edits) before comparing the candidate against the current best board.
- **Stateless / low-token prompt:** Each escape call is fresh (or capped `< 6000` tokens), receiving only the current picture, current state, and a 1-line-per-attempt log of previous escapes and their scores. This eliminates the ~8k-token / 55 s Ollama latency cliff completely.

### 3.3 Local Worker → Tier 1 (Frontier): Completion or Escalation Packet
When the block converges (`0 open, 0 new DRC errors, low excess` and visual QA passes) or exhausts its escape budget:

```json
{
  "status": "escalate",
  "score": [2, 2, 0, 1643.5],
  "best_source": "script_fast_pass",
  "hard_met": ["net_width", "apart"],
  "hard_missed": ["diff_pair:/USB_D+:/USB_D-"],
  "diagnosis": "USB diff pair cannot couple at 0.15 mm gap near J1.2/J1.3 after 3 structural escapes; R7/R8 placement on S/N sides both fail coupled routing.",
  "tried_escapes": 3,
  "preview_png": "runs/.../best_preview.png"
}
```

This lets the Frontier Model spend **0 follow-up calls** when a block finishes cleanly, or **1 informed call** (relaxing a constraint, adjusting a connector, or changing block scope) when truly stuck.

---

## 4. Block Execution Flow

```text
Tier 1 (Frontier): author spec.json (1 call per block)
        │
        ▼
Tier 2 (Deterministic Fast Pass):
  - Place all far parts systematically (Mover + macro_hints, obeying spec)
  - Route (route_first, rails last) + Scripted polish (N edits)
        │
        ├──► Good enough? (0 open, 0 new DRC, 0 rule violations, excess <= threshold)
        │         └──► Tier 3 Quick Visual QA (1 call, optional) ──► DONE (return to Tier 1)
        │
        └──► Stuck or ugly? (opens > 0, crossings, high excess)
                  │
                  ▼
            Escape Loop (up to K = 3–4 structural escapes):
              1. Tier 3 (Local VLM) inspects picture + crossings + blockers → proposes structural escape (or escalate)
              2. Script applies escape atomically (place_group) + runs M = 2–3 Scripted polish edits
              3. Manager keeps candidate iff strictly better AND 0 new DRC errors
              4. Stop early if clean, or escalate to Tier 1 with structured packet if K escapes fail
```

### Why this solves the local-minimum trap *and* the budget problem
1. **No competing over chores:** Tier 2 handles all mechanical far-part placement and routine rerouting at zero LLM cost.
2. **Escaping Mover's local minimum works cleanly:** Because Tier 3's escape lifts the whole cluster atomically (`place_group`) and gets `M` polish edits before being scored, a genuinely better topology isn't blocked by Mover's prior coordinates and isn't penalized for being unpolished.
3. **Operation-based budgets work on both 2-layer and 6-layer boards:** Budgeting by `M = 2–3` polish edits per escape (instead of a hardcoded `60 s` that can't finish 1 pass on `hat`/`power`) scales cleanly across board complexities.

---

## 5. How the Experiment Is Measured (Two-Tier Benchmark)

### 5.1 Offline Local-Worker Ablation (dev + held-out boards, same frozen specs)
Keep the Manager, `spec.json`, and deterministic Script identical across all arms; only vary the escape source after Tier 2's fast pass:

| Arm | Pipeline | What it tests |
|---|---|---|
| **A (Script only)** | Deterministic Fast Pass (`Mover`-within-Spec + `Scripted` polish, full budget) | Strongest zero-LLM baseline |
| **B (Script + Random escape)** | Deterministic Fast Pass → Random structural `place_group` escapes + `Scripted` polish | Whether gains come from restarting/polishing or from choosing *good* escapes |
| **C (Script + Gemma visual escape)** | Deterministic Fast Pass → Gemma visual structural escapes + `Scripted` polish | Whether the local VLM adds real value escaping local minima |

- **Primary metrics:**
  1. **Equal-time score** (with **zero new DRC errors** enforced strictly — `errors_added == 0`).
  2. **Escape lift on stuck boards:** On boards where Arm A stalls (opens > 0 or block cost > 120% of designer), how often does Arm C beat both Arm A and Arm B?
  3. **Escalation accuracy:** On genuinely infeasible blocks (like `rp2350-clock-near` USB pair), does Arm C detect infeasibility and emit an accurate diagnosis rather than looping?
- **Reading the result cleanly:**
  - Today, Gemma's unstuck advantage rests on a single dev task (`charger-near`), so Arm C must beat Arms A and B across **multiple** stuck boards (not just one) to prove the local VLM earns its keep as a visual refiner/escaper.
  - If **Arm C ties A/B** on placement escapes, the deterministic worker stays the layout engine and the local VLM's role narrows to **visual QA + escalation packets** for Tier 1.
  - **Optional Arm D (Thinking on):** Run Arm C with thinking off first; if Arm C is promising (and context stays well under the KV-cache limit), test `reasoning="low"` on those 2–4 stateless escape calls as a separate follow-up arm.

### 5.2 End-to-End Frontier-Offloading Benchmark (2–3 real blocks)
Once the offline ablation is clean, run a real **Tier 1 (Frontier) → Local Worker** comparison against a **Frontier-only** baseline (using the same tools directly):
- Measure **Frontier calls & Frontier tokens per finished block** (target: `1–2` Frontier calls vs `20–40+` calls, at equal or better final board quality and `0` new DRC errors).

---

## 6. Build Order (Small, Testable Steps)

0. **Fix the 4 Pass-1 harness bugs + profile slow 4/6-layer KRT (~0.5 day):**
   - Reject / strictly penalize new DRC errors (`errors_added > 0`) in `evaluate.score()` / `_accept()`.
   - Read board edge clearance from `.kicad_dru` (or safe default) in `_free_spots()`.
   - Record multi-edit `finish_failed` transaction signatures in `self.useless`.
   - Cap conversation context below the ~8k-token cliff (`FULL = 6000` or stateless escape turns).
   - Profile one KRT call on `hat-charger-far` / `power-gate-far` to see why it takes ~100 s (and whether an easy fix exists).
1. **Extend `spec.json` (`apart` + `route_first` + `macro_hints`) & unit tests:**
   - Add `Apart` hard-constraint checker in `pcb_agent/spec.py` (minimum copper-to-copper separation between two nets).
   - Enforce `route_first` in deterministic routing and `macro_hints` in `Mover`.
2. **Deterministic Fast Pass (`Arm A`) & Manager escape-and-polish loop (`Arm B`):**
   - Run `Mover`-within-Spec + `Scripted` polish cleanly, detect convergence vs stall, and implement atomic escape (`place_group` + `M` polish edits) + Random escape control.
3. **Local VLM Escape + Escalation mode (`Arm C`):**
   - Compact stateless prompt for Gemma (current 640 px render + crossings/corridor blockers + list of tried escapes) returning either a structural `escape` or a structured `escalate` packet.
4. **Dev check → freeze → Held-out ablation (Arms A, B, C) → Frontier-offloading trial.**

---

## 7. Resolved Decisions & Remaining Open Questions

**Resolved with Opus (2026-12-18):**
1. **Block definition:** Owned by Tier 1 (Frontier Orchestrator / `spec.json`), not invented inside the local worker.
2. **Hard vs. soft:** Frontier `spec.json` rules (`net_width`, `diff_pair`, `apart`) are **hard**. Gemma's placement escapes are **soft candidates** judged by score after polish.
3. **Zero-new-DRC gate:** Enforced as **Tier 0 in `evaluate.score()`** — `(errors_added, open, errors, rules, cost)` counted per DRC violation type against the start board — rather than running DRC inside `_accept()`. Keeps per-edit latency low and allows temporary intermediate errors during multi-step escapes while guaranteeing no board with added DRC errors can beat a clean board.
4. **Budgeting:** Operation-based (`M = 2–3` polish edits per escape) rather than fixed `60 s`, contingent on profiling and reducing the ~100 s 4/6-layer KRT overhead in Step 0 first.
5. **Reviewer / Escalation role:** First-class part of Tier 3 — returns a structured completion/escalation packet to Tier 1.
6. **Thinking for escape calls:** Test as a separate Arm D *after* Arm C (no thinking), once stateless/capped prompts eliminate the ~8k-token KV truncation cliff.
