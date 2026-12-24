# Handover for Claude Opus — LocalPCBAgent (Fresh Thread)

**Date:** 2026-12-22
**Repo:** `/Users/yamadaharuki/Projects/LocalPCBAgent`
**Branch / HEAD:** `step-b` at `9f5dfe0` (`Polish: plain reroute of the worst net first, no instant repeats`; not pushed)
**Test suite:** 77 fast unit tests passing (`.venv/bin/python -m unittest discover tests`)

---

## 1. Strategic Direction (Two-Layer Architecture)

Steps A, B, and C1–C5.1 are complete, and the empirical findings settle our architecture:

1. **Drop the 3-layer stack with a weak local LLM in the edit loop.**
   * In Step A (`5422f8f`), even on crystal-clear new renders, `gemma4:12b-it-qat` (~263 visual tokens in Ollama) failed `free side` (3/15), `crossing` (6/15), and pairwise cleanliness (3/10, writing identical text for swapped A/B orders); thinking mode timed out (>2 min at 2,048 tokens); `bonsai-2:27b` (~790 tokens) also failed `free side` (2/15) and `crossing` (8/15).
   * In Step B (`14cbb7d` → `d9e328e`), `GemmaKick` did not beat `RandomKick` at the SA kick layer once track-lifting bugs were fixed.
2. **The zero-token local deterministic engine (`9f5dfe0`) now matches or beats the human designer once given a good `spec.json`.**
3. **Target Architecture — Two Layers:**
   * **Layer 1 — Thin, Stateless Manager + Visual Critic (Frontier VLM by default, model-agnostic):** Zero multi-turn edit history; ~3–5k tokens/call; owns circuit intent, block scoping, electrical constraints, and up to 2–3 post-route visual-critique spec patches (~15–25k tokens/block). Swappable if a stronger local VLM later passes `scripts/m2_vision.py`.
   * **Layer 2 — Local Zero-Token Deterministic Engine (`9f5dfe0`):** `Search` (`sweep` + SA + `clean.py` + `decouple` + spoke/opposite-side penalties + iterative kicks) + `KRT` + `Scripted` polish (`pour_fixes`, worst-net plain reroute, pour-pin reconnection) + `kicad-cli` DRC.

---

## 2. Current Engine Snapshot (`9f5dfe0`)

### Benchmark Results (Zero-Token Local Engine With Hand-Written Specs)

| Task | Open (start → end) | Score (Designer) | Block Nets (% of Designer) | Source |
|---|---|---|---|---|
| `acoustic-power-c5` (3 ICs + 12) | 4 → **0** | **2641.0** (2672.3) | **368.6 mm = 92%** | `runs/c5d/run.log` |
| `monitor-block` (1 IC + 9) | 0 → **0** | **875.2** (898.2) | **345.3 mm = 95%** | `runs/c5/run.log` |
| `camera-block` (3 ICs + 14) | 12 → **0** | 319.0 (280.2) | 191.6 mm = 128% | `runs/c5/run.log` |
| `tof-block` (2 ICs + 11) | 16 → 1 | 393.8 (242.5) | 372.3 mm = 163% | `runs/c5/run.log` |
| `rp2350-clock` (C4 held-out, 4 parts) | 0 → **0** | **1625.6** (1631.9) | **78%** | `runs/c4` |
| `hat-buck` (C4 held-out, 1 IC + 7) | 2 → **0** | 4291.1 (4289.6) | 107% | `runs/c4` |

### Key Files
* `pcb_agent/board.py` — `.kicad_pcb` S-expr parser, pads, courtyards (`yards`), Fab bodies (`bodies`), `kinds`, `pours`, `flylines()`, `segments_cross()`, `RAIL_PADS = 4`.
* `pcb_agent/spec.py` — `Spec` (`Scope` with `allowed_refs`, `allowed_nets`, `allowed_bbox` [routing], `place_bbox` [placement]; `NetWidth`, `DiffPair`, `Apart`, `route_first`, `macro_hints`, `decouple`, `cleanliness`, `goal`).
* `pcb_agent/clean.py` — Placement cleanliness penalties (`crossings: 1.0`, `out_of_line: 1.5`, `stray_mm: 1.0` with `decouple` owner support), `placement_cost()`.
* `pcb_agent/search.py` — Fast in-memory SA (`CHANNEL_MM = 0.3`, `INSET_MM = 1`, `OPPOSITE_MM = 0.8` same-net only, `SPOKES = 3`), `Search.sweep()` 4-way IC turn sweep, `RandomKick`, `Layout` policy (time-gated rounds, `POLISH_S = 210`, inter-round open-signal + `pour_fixes` quick reroutes, full-clearance `settle()`).
* `pcb_agent/tools.py` — Atomic KiCad edit tools including `place_layout` (lifts all block tracks & local zone copper, `keep_all=False`), `_fence()`, pour-pin reconnection for movable-part pours, `_free_spots()` (ignoring all `placed` refs).
* `pcb_agent/policies.py` — `Scripted` (with `pour_fixes()`, pour-pin rejoin, worst-net plain reroute, no instant repeats), `Mover`, `Manager`.
* `pcb_agent/render.py` — Two views: **Placement** (896 px, bodies/courtyards, direct ref labels, outline-only opposite side, signal-only flylines, pin-1, pour dots) and **Copper** (640 px, per-layer copper colors, cyan/magenta/lime blocker halos).
* `pcb_agent/evaluate.py` / `pcb_agent/krt.py` — `kicad-cli` DRC & KRT wrappers (both set `KICAD_DOCUMENTS_HOME` to avoid macOS `~/Documents` hangs).
* `scripts/b2_blocks.py`, `scripts/b3_arms.py`, `scripts/b3_checks.py`, `scripts/clean_check.py`, `scripts/m2_vision.py`.

---

## 3. Verified Dead Ends & Constraints (Do NOT Repeat)

* **Local 12B/27B VLMs in the inner loop** — failed vision probe and did not beat random kicks; do not spend more time tuning local 12B kick prompts.
* **Hard `B.Cu`-only planar-first routing** — tested on `interface-near` hand placement; sealed off corridors and caused `+41 mm` / 18-via detours.
* **`turn_cluster`/`shift_cluster` inside every SA step** — hurt `camera-block` by +10%; `Search.sweep()` + iterative kicks works cleanly.
* **Hard-banning opposite-side pour-pad overlaps** — rules out the human designer's own `tof` layout (`U2` over `J1`); keep opposite-side penalty strictly for same-net `< 0.8 mm` pads.
* **Requiring KRT to finish a scattered start board during spec validation** — only the designer's placement passes KRT cleanly; scattered starts naturally have open nets. Keep spec validation fast and static.
* **Self-grading arms on their own specs** — in the A/B/C gate, always score all arms against **one shared ground-truth evaluation rubric** so stricter specs aren't penalized.
* **Old M2/M3 dead ends:** KRT `--quick 1`, stripping bare `GND` stitching vias, auto-rerouting neighbors on every move, `T = min(t_A, t_B)` cutoffs.

---

## 4. Next Phase Plan (Aligned With User & Neon)

Wait for user confirmation on the 3 open decisions below before writing Phase 1 API/spec code.

### Decisions Needed First
1. **Frontier API/model** for Arms A & B + privacy confirmation on which board files may be sent to external APIs.
2. **Held-out boards for Phase 2:** Whether 2–3 fresh unseen KiCad boards are ready now (strongly preferred for the final A/B/C gate, since `acoustic-array` is now a dev board, `power` has locked copper, and `hdmi-adapter` has no movable parts).
3. **`keepout` boxes in Phase 1:** Recommended **yes** — lightweight `~15`-line placement keepout list in `Spec` + `Search` so the visual critic can clear bus corridors (e.g., `tof`'s SPI corridor).

### Phase 1 — C5 Manager Spec Generator + Stateless Visual-Critique Loop
1. **Facts Extractor (Code):** Extract compact text facts for a target region/seed or board: `ref`, `value`, `footprint`, size, fixed/locked status, side, pin-to-net table, net pad counts, pours, locked copper, nearby fixed parts (and optional `.kicad_sch` info; 9/10 boards have `.kicad_sch`). **Anti-leakage:** omit designer `(x, y, rot)` of movable parts from both LLM facts and the no-LLM rule baseline.
2. **Manager + Static Validator:**
   * LLM emits judgment calls only: `allowed_refs`, `decouple`, `net_width`, `diff_pair`, `apart`, `route_first`, optional `keepout`.
   * Code derives `allowed_nets`, `place_bbox`, `allowed_bbox` (with margin for board-wide rails) and runs fast static validation (`Spec.check()`, no locked copper on `allowed_nets`, no frozen custom `F.Cu` switch pours under movable ICs, `place_bbox ⊆ allowed_bbox`). Up to 3 error-feedback retries.
3. **No-LLM Rule Baseline:** Simple deterministic graph rule using the exact same anti-leakage facts & validator. Gate 1: compare LLM specs vs no-LLM rule specs vs our 4 hand-written specs (`tof-block`, `monitor-block`, `camera-block`, `acoustic-power-c5`).
4. **Stateless Visual-Critique Loop (max 2–3 rounds):** After Layer 2 runs, render Step A Placement + Copper PNGs + concise report (score, opens/pads, DRC errors, `clean.terms()`, per-cap `decouple` distances, worst nets) → 1 stateless Manager call → `DONE` or validated spec patch (e.g., `decouple`, `place_bbox`/`allowed_bbox`, `route_first`/`apart`/`keepout`, or pinning a good IC pose by dropping it from `allowed_refs`) → re-run engine, **keeping the best board across rounds**.

### Phase 2 — Core Validation Gate: 3-Arm A/B/C Benchmark (Tokens + Quality)
Same frontier model, same tasks, same start boards, **scored on one shared ground-truth evaluation rubric**:
* **Arm A (Frontier Direct):** Frontier VLM directly calls `Tools` (`place_near`, `place_at`, `place_group`, `reroute_nets`, `render_crop` with Placement + Copper views, `obs["problems"]`, `obs["crossings"]`) — no `Search` / `place_layout`. Symmetric budget (e.g., 15 min or 25–30 turns) with prompt caching enabled.
* **Arm B (Frontier Manager + Local Engine):** Phase 1 stateless spec + up to 2–3 visual-critique calls driving Layer 2.
* **Arm C (Local Engine + No-LLM Rule Spec):** Zero-token rule spec + Layer 2 (no visual critique).
* **Log & Compare:** Full provider usage (`input_tokens`, `cache_read_tokens`, `cache_write_tokens`, `output_tokens`, billed USD), hard electrical/quantitative quality, and **blind human visual review** of Placement + Copper PNGs.
* **Pass Criteria:** Arm B beats Arm A on **both** token cost (target ≥ 5–10× lower) and PCB quality, AND Arm B beats Arm C on engineering correctness & cleanliness.

### Phase 3 — Advanced Capabilities (Gated on Phase 2 Pass)
* **3A:** Post-route stitching vias for `split_pour`/`starved_thermal`, then Manager-declared local power pours (`pour_nets`).
* **3B:** Manager-allowlisted component side-flipping (`allow_flip`: decoupling caps/pull-ups only, never connectors/sensors/LEDs/inductors).
* **3C:** Autonomous multi-block whole-board decomposition (sequential sub-blocks with non-overlapping `place_bbox`, locking finished blocks).

---

## 5. Working Norms
* Align on Phase 1 details and the 3 open decisions before coding external API integration.
* Report estimated runtime (and estimated API cost!) and wait for user approval before launching long benchmarks or paid frontier runs.
* Keep unit tests fast and passing (`tests/test_fast.py`), keep `runs/` out of git commits, and never push without user approval.
* Neon (in a fresh Antigravity thread) serves as independent technical architect & forensic reviewer.
