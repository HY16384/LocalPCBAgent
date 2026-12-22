# Handover for Neon (Antigravity) — LocalPCBAgent (Fresh Thread)

**Date:** 2026-12-22
**Repo:** `/Users/yamadaharuki/Projects/LocalPCBAgent`
**Branch / HEAD:** `step-b` at `9f5dfe0` (`Polish: plain reroute of the worst net first, no instant repeats`; not pushed)
**Test suite:** 77 fast unit tests in `tests/test_fast.py` (`BypassSandbox: true` needed for the 2 localhost fake-server tests)

---

## 1. Your Role & Collaboration Workflow

* You are the **technical architect, forensic log analyst, and independent code reviewer** working with the user on `LocalPCBAgent`.
* **Claude Opus** works in a parallel thread implementing code changes and running benchmarks. The user pastes Opus's proposals/reports here for your independent critique, log verification, and next-step recommendations (and occasionally asks you to edit directly).
* **Core rules:**
  * Stay **read-only** when reviewing Opus's work unless explicitly asked to edit. Always inspect the actual `git diff`, source files, and `runs/*/log.jsonl` (forensic log audits repeatedly caught the biggest bugs: e.g. `15/28` silent `no free spot` refusals from unlifted tracks in B3.5, stale `self.start` copper & 80%-clearance `settle` refusals in C1, `camera-block` double zero-error win in B3).
  * Cite exact `file://` links with line numbers, rank findings by seriousness, and keep responses concise and actionable.
  * When reviewing visual renders, **actually open the PNGs with `read_file`**.

---

## 2. Where the Project Stands (Steps A, B, C1–C5.1 Complete)

### Major Strategic Pivot → Clean Two-Layer Architecture
Across Steps A, B, and C1–C5.1, we proved two decisive facts:

1. **Local small VLMs (`gemma4:12b-it-qat`, `bonsai-2:27b`) fail in the inner layout loop:**
   * **Step A (`5422f8f`):** Overhauled `render.py` into clean **Placement** (896 px: Fab/courtyard bodies, signal-only flylines, pin-1, pour dots, outline-only opposite side) and **Copper** (640 px: per-layer colors + cyan/magenta/lime blocker halos) views, and built an airtight 7-task probe ([m2_vision.py](file:///Users/yamadaharuki/Projects/LocalPCBAgent/scripts/m2_vision.py)). Even on crystal-clear images, `gemma4:12b` (~263 visual tokens in Ollama) collapsed to `"none"` (14/15) on `free side` and `"B"` (17/20, identical text after swapping A/B) on pairwise cleanliness; thinking mode hung >2 min at 2,048 tokens; `bonsai-2:27b` (~790 tokens) also failed `free side` (2/15) and `crossing` (8/15).
   * **Step B (`14cbb7d` → `d9e328e`):** On movable-IC blocks, `GemmaKick` did not beat `RandomKick` at the SA kick layer once bugs were fixed (`tof`: random `287.0/1o` > gemma `319.9/1o`; `monitor` & `camera`: tied within seed noise).

2. **The zero-token local deterministic engine (`9f5dfe0`) now matches or beats the human designer once given a good `spec.json`:**
   * Built `clean.py` (`7b9c7fd`: crossings `1.0`, out_of_line `1.5`, stray_mm `1.0` — 48/50 on unseen dev pairs, 10/10 vs Mover), `search.py` (`Search.sweep` 4-way IC turn sweep + SA with `0.3 mm` routing channel + `1 mm` inset + opposite-side `<0.8 mm` same-net penalty + spoke penalty + iterative random kicks + `place_layout` lifting all block tracks), `pour_fixes` split-pour `avoid_layer` retry (`e825b70`), C5 Step 1 (`5f8ac42`: `decouple` cap ownership, separate `place_bbox` vs `allowed_bbox`, pour-pin reconnection in polish, 1.6× search speedup), and worst-net-first polish (`9f5dfe0`).

| Task | Open (start → end) | Score (Designer) | Block Nets (% of Designer) | Source |
|---|---|---|---|---|
| `acoustic-power-c5` (3 ICs + 12) | 4 → **0** | **2641.0** (2672.3) | **368.6 mm = 92%** | `runs/c5d/run.log` |
| `monitor-block` (1 IC + 9) | 0 → **0** | **875.2** (898.2) | **345.3 mm = 95%** | `runs/c5/run.log` |
| `camera-block` (3 ICs + 14) | 12 → **0** | 319.0 (280.2) | 191.6 mm = 128% | `runs/c5/run.log` |
| `tof-block` (2 ICs + 11) | 16 → 1 | 393.8 (242.5) | 372.3 mm = 163% | `runs/c5/run.log` |
| `rp2350-clock` (C4 held-out, 4 parts) | 0 → **0** | **1625.6** (1631.9) | **78%** | `runs/c4` |
| `hat-buck` (C4 held-out, 1 IC + 7) | 2 → **0** | 4291.1 (4289.6) | 107% | `runs/c4` |

---

## 3. Next Phase Plan (Approved Proposal + Review Refinements)

We are pivoting cleanly to a **2-Layer Architecture**:
* **Layer 1 — Thin, Stateless Manager + Visual Critic (Frontier VLM by default, swappable):** Zero multi-turn edit history; ~3–5k tokens/call; owns circuit intent, block scoping, electrical constraints, and up to 2–3 post-route visual-critique spec patches (~15–25k tokens/block).
* **Layer 2 — Local Zero-Token Deterministic Engine (`9f5dfe0`):** `Search` + `clean.py` + `KRT` + `Scripted` + `kicad-cli` DRC.

### Phase 1 — C5 Manager Spec Generator + Stateless Visual-Critique Loop
1. **Facts Extractor (Code):** Compact netlist/value/footprint/pin/pour/obstacle facts (optional `.kicad_sch`; 9/10 boards have one). **Anti-leakage:** omit designer `(x, y, rot)` of movable parts from both LLM facts and no-LLM rule baseline.
2. **Manager + Static Validator:** LLM emits `allowed_refs`, `decouple`, `net_width`, `diff_pair`, `apart`, `route_first`, and lightweight `keepout` boxes (`~15` lines in `Spec` + `Search` so the visual critic can clear bus corridors like `tof`'s SPI channel). Code derives `allowed_nets` / `place_bbox` / `allowed_bbox` and validates statically (`Spec.check()`, no locked copper on `allowed_nets`, no frozen custom `F.Cu` switch pours under movable ICs, `place_bbox ⊆ allowed_bbox`) — **do NOT require KRT to finish a scattered start board during spec validation**.
3. **No-LLM Rule Baseline:** Simple deterministic graph rule using the exact same anti-leakage facts; compare vs LLM specs vs our 4 hand-written specs first.
4. **Stateless Visual-Critique Loop (max 2–3 rounds):** Render Step A Placement + Copper PNGs + short score/problem/decouple report → Manager outputs `DONE` or a validated spec patch (can also pin a good IC pose by dropping it from `allowed_refs`) → re-run engine, **always keeping the best board across rounds**.

### Phase 2 — Core Validation Gate: 3-Arm A/B/C Benchmark (Tokens + Quality)
Same frontier model, same tasks, same start boards, **scored on ONE shared ground-truth evaluation rubric** (never each arm's own spec!):
* **Arm A (Frontier Direct):** Direct `Tools` loop (`place_near`, `place_at`, `place_group`, `reroute_nets`, `render_crop` with Placement + Copper views, `obs["problems"]`, prompt caching, realistic turn/time cap) — no `Search` / `place_layout`.
* **Arm B (Frontier Manager + Local Engine):** Phase 1 stateless spec + up to 2–3 visual-critique calls driving Layer 2.
* **Arm C (Local Engine + No-LLM Rule Spec):** Zero-token rule spec + Layer 2 (no visual critique).
* **Metrics:** Full API usage (`input`, `cache_read`, `cache_write`, `output`, billed USD), hard electrical/quantitative metrics, and **blind human visual review** of Placement + Copper PNGs.
* **Pass bar:** Arm B beats Arm A on **both** token cost (target ≥ 5–10× lower) and PCB quality, AND Arm B beats Arm C on engineering correctness / cleanliness.
* **Boards:** Calibrate Phase 1 on existing blocks (poses stripped); add **2–3 truly fresh unseen KiCad boards** for the final Phase 2 A/B/C gate (`acoustic-array` is now a dev board; `power` has locked copper; `hdmi-adapter` has no movable parts).

### Phase 3 — Advanced Capabilities (Gated on Phase 2 Pass)
* **3A:** Post-route stitching vias for `split_pour`/`starved_thermal`, then Manager-declared local power pours (`pour_nets`).
* **3B:** Manager-allowlisted component side-flipping (`allow_flip`: caps/pull-ups only, never connectors/sensors/LEDs).
* **3C:** Autonomous multi-block whole-board decomposition (sequential sub-blocks with non-overlapping `place_bbox`).

### Open User Decisions Needed Before Phase 1 Coding Starts
1. **Frontier API/model** for Arms A & B and privacy approval for which board files may be sent.
2. **Held-out boards** for Phase 2 (whether 2–3 fresh unseen KiCad boards are ready now or added right after Phase 1 calibration).
3. Confirmation on adding lightweight **`keepout` boxes** in Phase 1 (recommended: yes).

---

## 4. Technical Reference & Confirmed Dead Ends

### Codebase Map
* Core engine: `pcb_agent/{board,spec,clean,evaluate,krt,tools,search,loop,policies,model,render,view}.py`
* Scripts: `scripts/{b2_blocks,b3_arms,b3_checks,clean_check,m2_vision,m2_table,m2_tasks,ollama_fast.sh}`
* Tests: `tests/test_fast.py` (77 fast tests; ~5 s).

### Confirmed Dead Ends (Push Back If Proposed Again)
* Local 12B/27B VLMs as inner-loop kickers or visual judges (Ollama caps `gemma4:12b` at ~263 visual tokens; thinking mode times out >2 min).
* Hard `B.Cu`-only planar-first routing on `interface-near` (seals off corridors, forcing `+41 mm` / 18-via detours).
* `turn_cluster`/`shift_cluster` inside every SA step (hurt `camera` by +10%; use `Search.sweep()` + iterative kicks instead).
* KRT `--quick 1`, stripping bare `GND` stitching vias, auto-rerouting neighbors on every move, `T = min(t_A, t_B)` equal-time cutoffs.
* Hard-banning opposite-side pour-pad overlaps (forbids the human designer's own `tof` layout; keep the soft penalty on same-net `< 0.8 mm` pads only).
* `kicad-cli` without `KICAD_DOCUMENTS_HOME` (hangs on macOS `~/Documents` permission — already fixed in `evaluate.py` and `krt.py`).

### Review Checklist for Upcoming Phase 1 & Phase 2
* **Anti-leakage audit:** Confirm movable parts' designer `(x, y, rot)` never leak into Manager or no-LLM rule facts.
* **Shared evaluation rubric:** Confirm Arms A, B, and C are all scored against the same ground-truth constraints and `decouple` targets, not self-graded on their own specs.
* **Arm A fairness:** Confirm Arm A gets Placement + Copper views, `obs["problems"]`, and prompt caching with exact billed token/USD accounting.
* **Visual inspection:** Open side-by-side PNGs of Arms A/B/C with `read_file` — check decoupling placement, bus corridors, and pour integrity.
