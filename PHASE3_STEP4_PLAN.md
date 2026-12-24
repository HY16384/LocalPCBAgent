# Phase 3, step 4: confirm the result on two new dense boards

Status: done on 2026-12-24, all four pass rules met (section 9). Approved the same day, with changes to the capacitor owners, the feather's schematics and the baseline of errors (all worked in below).

**Question:** on dense boards nobody here has tuned on, is a placement drawn by Claude, with its routing cleaned up, still better than the engine alone? It was in 4 of 4 blind pairs on `camera` and `tof` (`PHASE3_PLAN.md`, section 8), but the engine had been tuned on those.

## 1. Boards

Both are in KiCad's installed demos. This project has never used them.

| Block | Board and licence | Moves | Stays | Why this one |
|---|---|---|---|---|
| `protector` | `openair-max` (air quality monitor), 4 layers, CC BY-SA 4.0 | Battery protector U4 (BQ77905, TSSOP-20, 0.65 mm pitch) and 15 small parts: cell filters, supply capacitors, strap resistors | The rest | A chip moves, with 15 signal nets, some leading away from the block |
| `nrf-core` | `royalblue54L_feather` (radio board), 8 layers, CERN-OHL-P v2 | 32 MHz crystal Y2 and 12 small parts, 11 of them capacitors | The microcontroller U5 (nRF52833, QFN-40, 0.4 mm pitch) | Tight decoupling around a fixed fine-pitch chip |

**Checked, without Claude:**

| Block | Designer's placement, block nets | Same placement, rerouted by our router | Scattered start |
|---|---|---|---|
| `protector` | 345 mm, 0 open | 379 mm, 0 open | builds, 1 open |
| `nrf-core` | 236 mm, 0 open | 278 mm, 0 open | builds, 4 open |

Neither reroute added an error. The facts name every movable part, give none of their positions, and hold nothing private.

**Changes to the benchmark copies, the same for every arm:**

- `openair-max`: 197 footprints have no courtyard and the engine needs one, so each gets the box around its pads plus 0.25 mm. The project sets no minimum track width (now 0.15 mm, the thinnest used) and a smallest hole larger than its own vias (now 0.3 mm).
- `royalblue54L_feather`: the default net class asks for 0.25 mm tracks, 0.8 mm vias and 0.15 mm clearance, which the designer did not follow. Now 0.15, 0.45 and 0.1 mm, close to what is drawn. The 263 teardrops are removed, because leftover ones confuse the router.

- The feather's schematic sheets are in a subfolder, `sch/`. They are copied beside the board, or the facts could not say which part is drawn beside which.

**Errors that are there from the start:**

- **`openair-max`, 33:** 12 clearance, 10 solder-mask bridges, 6 courtyard overlaps, 4 padstack, 1 zone overlap.
- **The feather, 211:** 183 of them hole sizes.

**What errors are counted from:** the scattered start board, never the designer's. The feather's designer board has 237, and the 26 that vanish when the block is ripped up must not hide new ones. All arms and the final score use this baseline. Added errors are the net count per kind, so one could still hide behind an old one of the same kind that went away during the run. The results therefore also list every new error one by one.

**Looked at and not used:** `stickhub` (too tight for a legal scattered start), `tiny_tapeout` (its 3.3 V net spans the board without a pour), `cm5_minima` (its converter is mostly pours), the UART bridge of `openair-max` (its I2C nets run 270 mm each), `video` (no dense small-part block), `jetson-agx-thor` and `vme-wren` (67 to 81 MB, too slow to check after each edit).

## 2. Arms

| Arm | What happens | Claude calls |
|---|---|---|
| **Claude + cleanup** | Claude edits the scattered board, up to 30 requests or 45 minutes; then the engine reroutes for up to 15 minutes and moves no part | up to 30 per draft |
| **Engine alone** | The engine places and routes from the same start for 45 minutes | 0 |

- 2 seeds per block, so 4 pairs.
- **Spec:** Claude writes one per block and seed, as in Phase 2, and both arms work by it. This favours the engine, which gets Claude's reading of the circuit for free.
- **No wiggle.** It moved nothing in step 2.
- **Frozen:** engine, prompts and limits as at `305d9a1`, with one addition: `facts()` can now say that a chip belongs to the block but stays, with its pins (U5 on `nrf-core`). The commit that adds it, with the board preparation and the runner, is the freeze commit. The facts of blocks without such a chip do not change by a character. If a bug forces a later change, both arms are run again on that block.
- **Changed after the freeze (`ecc0041`), once:** two pours of the feather are outlined with arcs only. The parser read arcs as nothing, and drawing the first picture crashed both `nrf-core` drafts before they sent a request. It now reads them (`1df665d`). This happened before any engine run on `nrf-core`, so all its runs use the fix, and `openair-max` has no such pour.

## 3. Scoring rules, fixed before the first run

| Block | Capacitor owners | Other rules |
|---|---|---|
| `protector` | C20: U4.1 (VDD), C22: U4.2 (AVDD) | SRN and SRP are current-sense lines, not a differential pair. The cell filters C16, C18, C21 and the sense filter C17 get no owner: the designer has the cell filters 5 to 10 mm away |
| `nrf-core` | C18: Y2.1, C20: Y2.3, C19: U5.1, C21: U5.27, C23: U5.11. C22: U5.26 or U5.38. C7: U5.9 or U5.10. C10, C15, C16 and C17: one each to U5.8, U5.18, U5.30 and U5.40, in any order | nRF52_VDD at least 0.25 mm wide, 0.15 mm for up to 3 mm at a pin |

The reviewer checked these owners.

**Where a choice is left,** Claude's spec makes it: the score uses the allowed set of owners that agrees with the most of that spec, for both arms of the pair. Where the spec says nothing or something not allowed, the nearest pin in the designer's layout counts: C10: U5.8, C15: U5.40, C16: U5.30, C17: U5.18, C22: U5.26, C7: U5.10.

## 4. What counts as passing

- **Finished:** Claude + cleanup has no open connection and no added error on at least 3 of 4.
- **Preferred:** the reviewer ranks it above the engine alone in at least 3 of 4 blind pairs, with at least one on each block.
- **No worse on faults:** in the pairs it wins, it has no more open connections or added errors than the engine.
- **Price:** at most $2 per draft on average, including its spec.

**If it passes,** Claude's draft plus cleanup becomes the default way of working, and the engine alone the fallback without Claude. **If it fails,** we look at which block failed and why before building anything.

Also reported, but not a rule: what the cleanup saved, and how far each arm's parts are from the designer's places. These boards are public, so Claude may have seen them in training, which would help only its arm. A draft that nearly matches the designer's layout would be a warning sign.

## 5. Price and time

| | Requests | List price |
|---|---|---|
| 4 drafts, at step 2's average ($1.35) | about 90 | about $5.40 |
| 4 specs, at Phase 2's average ($0.05) | 4 to 8 | $0.20 to $0.40 |
| **Expected** | **about 100** | **$4 to $8** |
| Everything used up | 136 | about $13 |

**Hard cap:** 140 requests and $13, in a new ledger, `runs/p4/calls.jsonl`. No call starts once either is reached.

**Machine time:** about 2 hours, three runs at a time.

## 6. Steps

1. **Prepare, no Claude calls.** Move the board preparation from my trial scripts (`runs/p4/prep`) into `b2_blocks.py`, add the fixed chip to the facts, extend `p3_arms.py` to these blocks and the spec call. Tests, then the freeze commit.
2. **Check the requests** once more for positions and private data, then run the 4 specs, 4 drafts, 4 cleanups and 4 engine runs.
3. **Blind review:** 4 pairs, with the pads of each side drawn apart, so that parts on the front no longer seem to stand on pads of the back.
4. **Results** into this file, and a commit.

## 7. Limits

Two boards, two seeds, one reviewer. Together with step 2 that makes 8 pairs on 4 blocks. It shows whether the result holds beyond the boards we tuned on, not how it does on whole boards, on power converters with fitted pours, or on fast differential pairs.

## 8. Permission

Given on 2026-12-24: the facts and pictures of these two public blocks may go to Claude, within 140 requests and $13 list price.

## 9. Results

**Claude + cleanup passes all four rules.** The ranking was saved before the key was opened (`runs/p4/blind/ranking.txt`, `runs/p4/table.txt`).

| Rule | Needed | Result |
|---|---|---|
| Finished | 3 of 4 | 4 of 4 |
| Preferred | 3 of 4, one per block | 4 of 4 |
| No worse on faults in the pairs it wins | all | all; the engine left one connection open |
| Price per draft with its spec | at most $2 on average | $1.88 (from $1.71 to $2.15) |

**Boards.** Own cost is the block's score without the routing outside it; lower is better. None added an error, so the list of new errors is empty.

| Block, seed | Draft | Claude + cleanup | Engine alone |
|---|---|---|---|
| `protector` 0 | 337.9, 10 vias, 1 open | 327.0, 10 vias | 289.2, 6 vias |
| `protector` 1 | 414.9, 21 vias | 396.4, 18 vias | 401.6, 17 vias |
| `nrf-core` 0 | 311.9, 16 vias | 292.9, 14 vias | 318.7, 18 vias |
| `nrf-core` 1 | 292.2, 14 vias | 287.5, 14 vias | 328.0, 19 vias, 1 open (`Net-(U5-XC1)` at U5.28) |

- **Used:** 113 of 140 requests, $7.51 of $13, none failed. Drafts took 16 to 30 minutes, cleanups 16, the engine 46 to 51.
- **The cleanup** saved 2 to 6% and closed the one connection a draft had left open.
- **The score disagrees with the reviewer on `protector`:** it puts the engine ahead on seed 0 by 12% and calls seed 1 a tie. The reviewer chose Claude's board both times, for its aligned columns and parts beside their pins. As in Phase 2, the score is good for finding faults, not for choosing between two finished boards.
- **Every `nrf-core` board breaks the rubric's 0.25 mm for nRF52_VDD,** because Claude's specs asked for 0.2 mm and both arms worked by them.

**Could Claude have remembered the boards?** Median distance of the parts from the designer's places:

| Block, seed | Claude + cleanup | Engine alone |
|---|---|---|
| `protector` 0 / 1 | 3.7 / 4.7 mm, no part within 1 mm | 3.1 / 2.8 mm |
| `nrf-core` 0 / 1 | 1.1 / 0.6 mm, 5 and 8 of 13 within 1 mm | 2.2 / 2.0 mm, 5 and 4 of 13 |

`protector` shows no sign of it. `nrf-core` seed 1 is close, mostly in parts whose pins leave one good place, such as Y2 and C23; C17, which may serve any of four pins, is 3 to 10 mm away. That fits good practice better than memory, but it does not rule memory out. A private board would.

**What follows from the plan:** Claude's draft plus cleanup becomes the default way of working, and the engine alone the fallback without Claude. With step 2 it won 8 of 8 pairs on 4 blocks. Whole boards, converters with fitted pours and fast differential pairs remain untested.
