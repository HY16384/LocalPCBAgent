# Phase 3 plan: Claude places, the engine adjusts

Status: step 1 done on 2026-12-23, all its checks passed (section 7). The reviewer preferred the wiggled board in all 4 blind pairs and with that approved step 2. Step 2 done the same day (section 8): Claude's drafts with cleaned-up routing beat the engine alone in all 4 blind pairs; the wiggle moved nothing.

**Question:** on dense SMD blocks, is a placement drawn by Claude and then adjusted a little by the engine better than the same placement with only its routing cleaned up, and better than the engine alone?

## 1. Arms

| Arm | Start | What the engine may do | Claude calls |
|---|---|---|---|
| **Draft** | scattered block | nothing; Claude edits the board as in Phase 2 arm A | up to 30 per draft |
| **Routing only** | the draft | reroute (`p2_cleanup.py`) | 0 |
| **Wiggle** | the same draft | shift, wiggle, reroute (section 2) | 0 |
| **Engine alone** | scattered block | everything, by the same spec, 45 minutes | 0 |

Routing only and Wiggle get 15 minutes each from the same draft. Wiggle's result can be the Routing only board (section 2), so it uses both.

## 2. The wiggle

1. **Shift.** Move a whole chip with its small parts by one (dx, dy) of at most 5 mm, or the whole block by at most 10 mm, inside the work area. (Arm A put `pic-boost` 0 about 9 to 10 mm too high, so 5 mm would stop halfway.) `shift_cluster` in `Search.apply` does this already; moving the whole block is new. A strictly rigid shift is not enough: every large one puts C5 of `pic-boost` on a capacitor that stays. So a part that lands on something goes to the nearest free spot within 8 mm, and at least half of the parts must keep to the shift. The estimate ranks the shifts and the best 3 are routed. It runs once, before the wiggle: shifts inside every search step made `camera` 10% worse earlier.
2. **Wiggle.** The existing search, but each part stays within a leash around its place after the shift:
   - 1.5 mm on a board without open connections or new errors, 3 mm otherwise.
   - No turning, except for movable parts at an open connection or new error, in its way (`Tools.blockers`), or within 3 mm of the pad concerned: on dense boards it is often a neighbour that blocks a pad.
   - No swaps and no jumps across the board.
3. **Capacitor rule.** A capacitor stays within max(3 mm, its distance in the draft) of its pin. This is a legality test, like an overlap, so track length cannot buy it off, and it also holds in step 1. A capacitor without an owner in the spec counts to the nearest supply pin, as the score does.
4. **Rerouting** as in Routing only.

**When the new placement is kept:** if the finished board has fewer open connections or errors than the Routing only board, or lowers the block's own cost by more than 2% against it. Otherwise the Routing only board is the result. The comparison is made at the end: made after every step, it refused the shift `pic-boost` 0 needs, for one via. The rerouting itself moves no part and keeps every improvement, however small: on `mixer-ref` it saved only 1.1% and 1.7%, and the reviewer saw the difference. The score matched the reviewer's taste no better than chance in Phase 2, so it may not trade the draft's layout for a millimetre.

**Is 3 mm right?** On the designers' own boards the capacitors stand 1.1 to 2.9 mm from their pins on `camera`, `tof`, `monitor` and `acoustic-power`, and 3.4 to 6.3 mm on the three Phase 2 boards. So 3 mm fits dense SMD boards, and the max() is needed for the others.

## 3. Steps

1. **Build and test the wiggle, no Claude calls.** Seven drafts exist: the six arm A boards and the 5-turn `camera` draft of the smoke test. Go on only if:
   - no board gets worse, and no part leaves its leash or breaks the capacitor rule;
   - `pic-boost` 0 gets shorter (the block sat too high);
   - the `camera` draft ends with no open connection. Routing only took it from 2 to 1 and stopped by itself after 8 minutes and 94 tries: +3V3 at U3.7 stays open.
2. **`camera` and `tof`, 2 seeds each.** 4 drafts from Claude, then the engine arms.
3. **Blind review:** 4 groups of 3 pictures (Routing only, Wiggle, Engine alone), the same nets highlighted in all three.
4. **Two new dense boards**, only if step 3 passes. `camera` and `tof` have been used for tuning, so they cannot confirm anything. Separate plan, price and permission.

The spec is the one Claude wrote for each block in Phase 1, so no new spec calls. One change, for all arms: on `camera`, C9 and C10 belong to U1.E8 and U1.C12, as Claude's critic found in Phase 1. Without an owner the engine alone would let them drift, which would be unfair to it. The hand-written spec scores all arms, as before. One exception, set before any run: on `tof`, Claude's spec gives C5 to U1.A3 and C6 to U1.B7, the hand-written one the other way round. Both are 100 nF between +1V8 and ground, so the score uses the owners the arms were given.

## 4. What counts as passing

- **Finished:** Wiggle ends with no open connection and no added error on at least 3 of 4, and never has more of either than Routing only.
- **Wiggle against Routing only:** the reviewer prefers it or sees no difference in at least 3 of 4.
- **Wiggle against Engine alone:** the reviewer prefers it in at least 3 of 4, with no more open connections or errors.
- **Price:** at most $2 per draft on average.

If Wiggle is not better than Routing only, Routing only is kept, because it is simpler. Four pairs are a small sample: a pass leads to step 4, not to a conclusion.

## 5. Price and time

Per draft, from what the turns of the `camera` smoke test cost:

| Requests | List price |
|---|---|
| 8 (Phase 2 average: 8.3) | $0.71 |
| 12 | $1.06 |
| 20 | $1.78 |
| 30 (the limit) | $2.77 |

- **4 drafts:** $4 to $7 expected, $11 if every draft uses all 30 requests.
- **Hard cap:** 125 requests and $12, in a new ledger, `runs/p3/calls.jsonl`.
- **Everything else:** no Claude calls.

| Step | Machine time |
|---|---|
| 1. Wiggle on the 7 drafts | about 45 minutes |
| 2. Drafts, two at a time | about 30 to 45 minutes |
| 2. Routing only and Wiggle, 8 runs, three at a time | about 45 minutes |
| 2. Engine alone, 4 runs, three at a time | about 90 minutes |

## 6. Permission needed

- **Step 1:** sends nothing.
- **Step 2, given on 2026-12-23:** sending the facts and pictures of `camera` and `tof` to Claude, within 125 requests and $12 list price.

## 7. Results of step 1

Own cost in mm by the rubric, open connections in brackets where there are any.

| Draft | As drawn | Routing only | Wiggle | Kept |
|---|---|---|---|---|
| `cold-uart` 0 | 276.2 | 276.2 | 247.2 (-10.5%) | wiggle |
| `cold-uart` 1 | 299.6 | 283.2 | 259.8 (-8.3%) | wiggle |
| `mixer-ref` 0 | 299.9 | 296.5 | 294.8 (-0.6%) | routing only |
| `mixer-ref` 1 | 300.4 | 295.4 | 294.3 (-0.4%) | routing only |
| `pic-boost` 0 | 249.9 | 249.9 | 239.7 (-4.1%) | wiggle |
| `pic-boost` 1 | 234.3 | 234.3 | 230.5 (-1.6%) | routing only |
| `camera`, 5 turns | 203.3 (2 open) | 196.2 | 164.7 (-16.1%) | wiggle |

- **No board got worse**, and no part left its leash or a capacitor its pin.
- **The first round failed two checks.** `pic-boost` 0 did not change, because the 2% rule came too early (see section 2). `camera` kept one open connection in both arms.
- **`camera` was not held up by its placement.** U3.7 could not reach its pour because of two gaps in the engine, now closed: `_taps` ignored the chip's own pins and tried only a track across pin 8; and nothing lifted the tracks that walled the pin in. With both closed, routing only finishes this draft too. All arms of step 2 use the new engine, so earlier `camera` and `tof` results cannot be compared with it.

**Blind review** (2026-12-23), routing only against wiggle, on the 4 boards where the wiggled placement counts. The reviewer preferred the wiggle in all 4: `cold-uart` 0 (close), `cold-uart` 1, `pic-boost` 0 (clear, though the parts stood more neatly before) and `camera` (by far; its routing could still be better). The rules were developed on these drafts, so this is no confirmation yet.

## 8. Results of step 2

2026-12-23, 16 runs, 89 of 125 requests, $5.41 list price ($1.35 per draft), no failed call. Own cost in mm by the rubric. No board has added errors; all four `camera` boards keep the 7 errors that were there from the start.

| Draft | As drawn | Routing only | Wiggle | Engine alone |
|---|---|---|---|---|
| `camera` 0 | 167.7, 8 vias | 163.5, 7 vias | 163.5, no part moved | 178.2, 10 vias |
| `camera` 1 | 180.8, 9 vias | 173.5, 7 vias | 173.5, no part moved | 213.6, 14 vias |
| `tof` 0 | 274.3, 19 vias | 268.1, 19 vias | 268.3, no part moved | 258.4, 12 vias, **3 open** |
| `tof` 1 | 315.5, 23 vias | 307.2, 22 vias | 307.0, no part moved | 314.3, 20 vias, **1 open** |

Time: 5 to 12 minutes per draft and 3 to 15 for its routing, against 46 for the engine alone.

- **Finished:** passed, 4 of 4.
- **Wiggle against Routing only:** passes only on paper, because the results are the same boards. It found no shift worth routing, routed three layouts per draft, and none was better. It stops after three failures in a row and used under 6 of its 15 minutes on `camera`, so this says that the wiggle as built does not help here, not that nothing can. By the rule in section 4, **Routing only is kept**.
- **Against Engine alone:** passed. The reviewer preferred Claude's draft in 4 of 4 blind pairs, by far on both `tof` boards, where the engine left MISO_1V8 open.
- **Price:** passed.

The reviewer saw parts standing on J1's pads on some boards. J1 is on the back and those parts are on the front, so nothing overlaps; the copper picture draws the pads of both sides.

`camera` and `tof` were used to tune the engine, so step 4 has to confirm this on new boards.
