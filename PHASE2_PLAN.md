# Phase 2 plan: three arms on unseen boards

Status: finished on 2026-12-23. **Arm B did not pass** (results in section 8). 18 runs, 70 of 225 requests, $4.82 of $25.

**Question:** does "Claude writes the spec and reviews, the local engine places and routes" (Arm B) beat both Claude editing the board directly (Arm A) and the engine without any model (Arm C)?

Engine, prompts and critic are frozen at `9ba73c5` plus the changes in section 6. Nothing is tuned on these boards afterwards. If a bug forces a change, every arm is run again on that block.

## 1. Boards

KiCad's own demo boards, installed in `/usr/share/kicad/demos`. No file in this repo mentions them, and nothing here was tuned on them. They are public, so the model may have seen them in training; that would help A and B alike.

| Block | Board | Movable parts | What it tests | Router on the designer's placement | Start board |
|---|---|---|---|---|---|
| `cold-uart` | kit-dev-coldfire, 4 layers | U202, U203 (MAX202) + 10 capacitors, 2 resistors = 14 | two chips, charge-pump capacitors, 28 nets | 0 open, 0 new errors, 321 mm (designer 401) | 4 open, 134 crossings |
| `pic-boost` | pic_programmer, 2 layers, through-hole | U4 (LT1373), D10 + L1, C3, C4, C5, R10 = 7 | boost converter: switch node, feedback, wide rails | 0 open, 0 new errors, 266 mm (designer 267) | 0 open, 147 mm costlier than the designer's |
| `mixer-ref` | multichannel_mixer, 2 layers, SMD | IC1 (TL072) + C3, R1, R2, R3 = 5 | small analog block with two pours | 0 open, 0 new errors, 338 mm (designer 342) | 0 open, 112 mm costlier than the designer's |

- D10 is a seed of `pic-boost`: without it the facts stop at the switch node and leave out C3. R15 and R16 stay with the trimpot RV1.
- Two board settings are changed in the benchmark copy, for all arms. Mixer: the default net class is raised to the board's own minimums, which it breaks as shipped. Programmer: silkscreen overlaps are a warning, KiCad's own default, because as errors they refuse any part beside a label.
- `mixer-ref` and `pic-boost` start with everything connected, so they test cost and rules, not whether the arm can connect the board. Only `cold-uart` tests that too.

Not used:
- One-Air-Max: 198 of 205 parts have no courtyard.
- RoyalBlue54L: the router leaves the power chip's nets open; the debugger block did not finish in 280 s.
- Tiny Tapeout: +3V3 is not a pour, so moving one chip rips up the whole rail.
- Mixer channel strips: the `vbias` pour is cut (1 to 2 open).
- complex_hierarchy amplifier: 5 open.
- Video encoder: did not finish in 250 s.
- CM5 buck: its switch node is a fixed pour under parts that would move.

**Start boards:** scattered with `b2_blocks.py`, one per block, the same for all arms. `p2_arms.py check` confirms that the facts name every movable part and give none of their positions, neither on the start nor on the designer's board.

## 2. Arms

| | A: Claude direct | B: Claude + engine | C: engine only |
|---|---|---|---|
| Spec | the Manager's answer, **shared with B** | the Manager's answer | the rule spec, no model |
| Places and routes | Claude, one tool call per turn | local engine | local engine |
| Reviews | every turn | critic, up to 2 rounds | none |
| Engine time | up to 45 min | 15 + 15 + 15 min | 15 + 15 + 15 min, a new seed each round |
| Model limit | 30 requests | 1 spec (up to 4 tries) + 2 critic (up to 2 tries each) | 0 |

- **Arm A's tools:** `place_near`, `place_at`, `place_group`, `reroute_nets`, `render_crop`, `submit`, `abandon`. No `Search`, no `place_layout`.
- **What A sees:** the facts, its spec, `problems`, crossings, the score, and placement and copper pictures. It reuses the turn loop of `pcb_agent/model.py`. The harness keeps its best board, as in B and C.
- **How A runs:** one `claude -p` process per run, with `--tools ""` and `--input-format stream-json`. It answers with one JSON action per turn, and the script carries it out. The conversation stays open, so the prompt cache works. Tested against a stand-in; the smoke test shows whether the cache works.
- **Why A and B share a spec:** the only difference is then who places and routes. The spec's cost counts for both.
- **Same clock:** A, B and C of one block and seed run side by side, so all three share the machine load. Waiting for the model counts as time.
- **If a limit stops A while it is still improving in its last 5 requests**, by more than 2% of the block's cost or with fewer errors or open connections, its quality result is marked "stopped early" and does not count as a win for B. The raw scores are printed beside the mark.
- **Left-over time:** if the critic says it is done early, B's engine uses the remaining rounds under the same spec, so B and C always get the same engine time.
- **Runs:** 3 blocks x 2 seeds x 3 arms = 18.

## 3. Rubric (for your approval)

One hand-written spec per block scores all three arms. No arm sees it, and it is fixed before the first run. The designers' boards break none of these rules; the build stops if one does.

| Block | Capacitors, to pin | Minimum width | Distance between nets |
|---|---|---|---|
| `cold-uart` | C203 to U202.16, C204 to U202.2, C207 to U202.6; C208 to U203.16, C209 to U203.2, C214 to U203.6 | none | none |
| `pic-boost` | C3 to D10.1, C4 to U4.1 | 0.5 mm on Net-(D10-A) and VPP; 0.8 mm on VCC | Net-(D10-A) to Net-(U4-FB+) and to Net-(U4-Vc): 1.0 mm |
| `mixer-ref` | C3 to IC1.8 | 0.5 mm on +12V | Net-(IC1B-IN+) to /CH1/OUT: 0.5 mm |

The flying capacitors C205, C206, C210 and C211 connect two pins of the same chip, which the capacitor rule cannot express. Their net length covers them, and I report it.

**Reported for each board:** the score tuple (errors added, open, errors, rules broken, cost), block-net length against the designer's, capacitor distances and vias. You also get a **blind review**: placement and copper pictures under random names, which you rank before seeing which arm made them.

## 4. What counts as passing

Compared per block and seed, so 6 pairs. A score tuple wins if an earlier tier is better; costs within 2% of the block's own cost are a tie (the rest of the board is left out, or 2% of `cold-uart` would be 200 mm).

- **B against A, tokens:** B's total list price is at least 5 times lower.
- **B against A, quality:** B wins at least 5 of 6 pairs and never adds more DRC errors.
- **B against C:** B wins at least 4 of 6 pairs, and no block loses on both seeds.
- **Blind review:** B is ranked at least as high as A and as C in most pairs.

Six pairs are a small sample. A pass supports going on to Phase 3; it does not prove the method in general. One failed line is reported as a failure, not averaged away.

## 5. Budget

Every request goes in a new ledger, `runs/p2/calls.jsonl`, with `input`, `cache_read`, `cache_write`, `output`, list price in USD, seconds, arm, block and seed. A login has no bill per call, so "USD" is the list price that `claude -p` reports.

| | Requests | List price, estimated |
|---|---|---|
| Smoke test, on `camera` | about 6 | $0.50 |
| Specs, shared by A and B | 6, at most 24 | $0.60 to $2.40 |
| Critic (B) | 12, at most 24 | $1.30 to $2.60 |
| Arm A | at most 180 | $8 to $16 |
| **Hard cap** | **225** | **$25** |

- Spec and critic prices are measured: about $0.10 and $0.11 per call in Phase 1.
- The Arm A price is a calculation: 10k tokens at the start, about 4k more per turn, 30 turns, is about $1.95 per run (cache reads at $0.20 per million tokens, as every Phase 1 call was charged). The smoke test replaces this guess with a measurement. If that puts the total above the cap, I stop and ask.
- **Run time:** 6 groups of 45 min, about **4.5 hours**.
- The ledger stops at whichever cap comes first. Runs cut off by it are reported as cut off.

**Data sent to Claude:** facts and pictures of these three public boards, and of `camera` for the smoke test. The request text is checked for names, email and home paths before the first call.

## 6. Preparation

Done, without Claude calls:
1. **Copper lettering.** The router always moves text on copper layers to the silkscreen. It is now put back after every routing step (`tools._drawings_back`). A logo inside a footprint without pads still moves; none of these boards has one.
2. **Blocks, start boards and rubrics** in `b2_blocks.py`.
3. **Validator.** It refused IC1 of the mixer as "sitting in a pour drawn for it", though that pour is on the other side of the board. Now only a pour on the pin's own layer counts. The converter pours on earlier boards stay protected.
4. **Arm A** (`pcb_agent/direct.py`), the open conversation and the two caps (`manager.py`), and the runner (`scripts/p2_arms.py`).

5. **Smoke test** of Arm A on `camera`, 5 turns, $0.47: every turn answered, the cache was read from turn 2 on, each price was that turn's own, and the projected total stayed within both caps.

## 7. Permission

Given on 2026-12-23, before the smoke test: the facts and pictures of these three public boards, and of `camera`, go to Claude, within 225 requests and $25 list price.

## 8. Results

| Pass rule (section 4) | Needed | Result | |
|---|---|---|---|
| B against A, price | 5 times lower | 2.3 times lower ($1.39 against $3.26, shared specs counted in both) | failed |
| B against A, score | 5 of 6 won, no added errors | 4 won, 1 lost, 1 tied, no added errors | failed |
| B against C, score | 4 of 6 won, no block lost twice | 2 won, 2 lost, 2 tied, no block lost twice | failed |
| Blind review | at least as high as A, and as C, in most pairs | as high as A in 1 of 6, as C in 5 of 6 | failed |

Own cost = routing of the block plus the tidiness penalty, in mm, lower is better. The ranking was given before the key was opened.

| Block, seed | A | B | C | Blind ranking |
|---|---|---|---|---|
| `cold-uart` 0 | 276.2 | 277.4 | 262.6 | A > B > C |
| `cold-uart` 1 | 299.6 | 265.9 | 266.0 | A > B = C |
| `pic-boost` 0 | 249.9 | 214.9 | 218.2 | B > C > A |
| `pic-boost` 1 | 234.3 | 242.1 | 217.6 | A > C > B |
| `mixer-ref` 0 | 299.9 | 280.1 | 288.0, 6 width faults | A > B = C |
| `mixer-ref` 1 | 300.4 | 286.5 | 282.1, 6 width faults | A > B > C |

- **A was first in 5 of 6 blind groups**, and took 2 to 12 minutes against 39 to 47 for B and C. Every A run ended itself; no limit stopped one.
- **The score does not measure what the reviewer prefers.** It agrees with 9 of the 16 decided blind pairs. New weights for its existing terms reach 12 at best, fitted on these same pairs.
- **What Claude's spec added:** the +12V width on `mixer-ref`, which the rule spec missed on both seeds.
- **The critic improved 1 of 6 boards** (`cold-uart` 0, by 5 mm). It was wrong twice when it said "done": C3 on `mixer-ref` 0 "sits 3.8 mm from IC1.8 only because" of C2's pins, but A put it at 2.1 mm; the switch node on `pic-boost` 1 is "short and wide" at 16.2 mm, but C made it 8.1 mm.
- **On `mixer-ref` 1 the critic named the right move** (R1 to the left, C3 beside IC1.8). The spec can only forbid places, so two keepouts did not get there. The score would have refused it too: A's layout, with C3 there, costs 14 mm more.

Limits: 3 small blocks, one reviewer, one ranking. These boards are now tuning boards: a change made because of them needs new boards to confirm it.

## 9. Follow-up: arm A, then the engine cleans up the routing only

`scripts/p2_cleanup.py`, no Claude calls, 14 minutes for six boards. `Scripted` reroutes one to three nets at a time under arm A's spec, a change that does not lower the score is taken back, and no part moves.

| Block, seed | Own cost before | After | Change | Blind choice |
|---|---|---|---|---|
| `cold-uart` 0 | 276.2 | 276.2 | none | same board |
| `cold-uart` 1 | 299.6 | 283.2 | -5.5%, vias 2 to 1 | after |
| `mixer-ref` 0 | 299.9 | 296.5 | -1.1% | after |
| `mixer-ref` 1 | 300.4 | 295.4 | -1.7% | after |
| `pic-boost` 0 | 249.9 | 249.9 | none | same board |
| `pic-boost` 1 | 234.3 | 234.3 | none | same board |

- **Safe and slightly useful:** it never made a board worse, and the reviewer chose the cleaned board in all 3 pairs that differ. Three pairs are too few to be sure.
- **It does not close the gap in length.** Most of that comes from where the parts sit.
