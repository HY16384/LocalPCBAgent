# Milestone 2: tool fixes and replay check

Dec 17, 2026 · @haruki

## Summary

This covers the plan agreed after the 45-minute run (steps 1 to 5). No Gemma run and no timed comparison were made. Every number below comes from replaying fixed transactions through the real loop, from the task’s start board unless stated.

- **Step 1, done:** `place_group` now picks its order in Python (0.4 to 1.4 s) and routes once. It takes up to 6 parts.
- **Step 2, done:** the refused `GND` capacitor moves came from rejoining the moved part’s `GND` pad with a whole-net KRT route. Open pour pads are now joined locally, with KRT only as a checked fallback.
- **Step 3, done; step 4 dropped:** removing bare stitching vias helps nowhere, so the vias stay.
- **Headline:** on `interface-near`, the 3 pull-ups as one group followed by `C15` give **0 open / 0 DRC errors / 1206.9**. No policy has reached 0 open on that board before.
- **Committed:** steps 1 and 2 are on master as `65a4a06`, with 31 fast tests passing. The step 3 note in `STAGE1_DESIGN.md` is not committed yet.

**Decision needed:** the setup of the next timed comparison (last section).

## Step 1: group order picked in Python

**Before:** with routing on, `place_group` routed the given order and the reverse order and kept the better board. That cost two KRT passes (61 s) and tried only 2 of up to 24 orders.

**Now:**

1. All the group’s tracks are lifted, as before.
2. On the lifted board, each part’s 12 nearest free spots are found once.
3. Every order is tried by checking those spots only against the parts placed before it. The search is depth first, nearest spot first, and stops a branch once it can’t beat the best order so far.
4. The order kept is the one whose parts land nearest to where they were asked. A part with no spot counts as 100 mm.
5. KRT routes once.

This also works with `route=false`. The limit is now 6 parts, because Gemma had tried all 5 pull-ups at once. The free-spot search also got faster for single moves: the board edge is read once per board, pad clearances are computed once per search, and far-away courtyards are skipped.

| Group on interface-near | Search time | Order picked |
| --- | --- | --- |
| R15, R16, R18 (either input order) | 0.4 s | R18, R16, R15 |
| R15, R16, R18, R19, R20 | 0.65 s | R18, R19, R15, R20, R16 |
| the 5 pull-ups + C15 | 1.4 s | R18, R16, C15, R19, R15, R20 |

The 3-part order matches the best order found by routing earlier. The 6-part case is a little over the 1 s target, but small next to 35 to 45 s of routing.

## Step 2: why GND capacitor moves were refused

In the 45-minute run, Gemma’s second transaction on `interface-near` moved `C14`, `C15`, `C17` and `C21` as one group, then `C15` alone. Both were refused with “the router removed zone-net copper elsewhere on GND”. The group took 135.6 s.

**Cause.** I rebuilt Gemma’s board by replaying the first group in Gemma’s own order, then logged every `GND` item each KRT call removed or added:

| Step | GND removed | GND added |
| --- | --- | --- |
| placing `C15` | 0 | 0 |
| routing `+1V8` | 0 | 0 |
| rejoining `C15`’s GND pad (`route.py --nets GND`) | 5 | 113 |

After a move, the part’s `GND` pad no longer touched the pour, and the old code asked KRT to route the whole `GND` net. KRT then reworked `GND` across the board. It added vias and tracks far outside `allowed_bbox` and removed 5 existing tracks, some outside the bbox too. The zone-copper check was right to refuse that. This whole-net route is also why the group took 135 s. Removing stitching vias would not have helped.

**Fix.** An open pour pad of a moved part is now joined like this:

1. A straight track on the pad’s layer to copper of its net that is already there, within 3 mm. This comes first, because it adds no new hole.
2. Otherwise, one new through via beside the pad (8 directions, two distances). It is offered only where the outline of a pour of that net lies on another layer.
3. Each try must clear nearby copper and pads, and then one DRC must find the pad joined with no new error. At most 2 DRCs per pad.
4. If that fails, KRT routes the net as a fallback. If it removes any pour copper, all its work is dropped. If it only adds items outside `allowed_bbox`, those are dropped and a DRC checks the pad is still joined.
5. If all that fails, the move is kept with the net in `maybe_open`, instead of being refused.

This works for any pour net on any number of layers (a fast test covers an inner-layer pour); blind and buried vias are left out. The track is at least the net-class width, because the score leaves pour nets out and would not see a thin neck.

**Effect on interface-near:**

- On Gemma’s board, both refused moves go through now. `C15.2` stays open there because it is boxed in: it sits on the back layer under `U1.12`, a large front pad, and every straight path crosses `+1V8` or `LPn` tracks or the `R14`/`R16` pads.
- From the original board, after the 3 pull-ups, KRT finds a local path to `C15.2`. Its one far-away via at (12.8, 28.2) is dropped, and the board ends with nothing open.

## Step 3: removing stitching vias does not help

Inside `allowed_bbox` there are 45, 45 and 40 pour vias with no track on them (`interface-near`, `interface-far`, `charger-near`; the counts include 2 `/BAT-` vias on each interface board).

- **Removing all of them** adds open connections on every board (4 to 5, 1 to 6, 1 to 3). Many of them hold pieces of the pour together.
- **Removing them one at a time,** and keeping a removal only when the DRC finds no new open, leaves 3, 6 and 2 in place. No board gains an open, and `interface-near` drops from 4 to 3 opens because one removed via was a dangling `GND` piece. All tests below use these boards.

Neither `/SW` nor `SDA/MOSI` gets connected, KRT takes as long, and the most useful move on `interface-near` gets worse (see the table below). **So the vias stay and step 4 (strip at the start, put back at the end) is dropped.** The remaining blockers are elsewhere: `/SW` is boxed in by a cut-off `GND` piece around x 122 to 125, y 67 to 70, and `SDA/MOSI` needs a 5.6 mm path past `U8`.

## Replay check

Scores are (open connections / DRC errors / spec violations / signal length + 7.5 mm per via); lower is better. Start scores: `interface-near` 4 / 0 / 0 / 1201.2, `interface-far` 1 / 0 / 0 / 1154.8, `charger-near` 1 / 0 / 0 / 940.2.

**Tool changes (steps 1 and 2), interface-near:**

| Replay | Before | Now |
| --- | --- | --- |
| Gemma’s R15, R16, R18 group | 1 / 1206.9 in 76 s (two routings) | 1 / 1206.9 in 47 s |
| all 5 pull-ups as one group | refused (more than 4 parts) | 1 / 1173.8 in 50 s |
| 3 pull-ups, then `C15` | 1 open | **0 / 0 / 0 / 1206.9** |
| `C15` on Gemma’s board | refused | kept, `C15.2` open |
| 4-capacitor group on Gemma’s board | refused after 135 s | kept, `C15.2` open |

**Stitching vias (step 3), with vias vs stripped:**

| Replay | With vias | Stripped |
| --- | --- | --- |
| charger-near: reroute `/SW` | 1 / 940.7 | 1 / 940.7 |
| charger-near: reroute `/SW`, `/PMID`, `/SNS` | **1 / 932.1** | 1 / 935.8 |
| interface-far: reroute `SDA/MOSI` (via cost 100) | 1 / 1154.5 | 1 / 1154.5 |
| interface-far: reroute `SDA/MOSI`, `SCL/MCLK` | 1 / 1154.7 | 1 / 1154.7 |
| interface-near: 3 pull-ups as a group | **1 / 1206.9** | 3 / 1193.1 |
| interface-near: 4 capacitors as a group | 5 / 1216.9 | 4 / 1214.3 |
| Mover 2 min, charger-near | 1 / 939.3 | 1 / 938.9 |
| Mover 2 min, interface-far | 1 / 1154.8 | 1 / 1154.8 |
| Mover 2 min, interface-near | **2 / 1176.4** | 2 / 1208.5 |

All replays are one seed and one transaction each, so small differences (a few mm) are within noise.

## Open points and next step

**Not covered yet:**

- The KRT fallback for pour pads (keeping, trimming or dropping KRT’s work) is checked only by the replays above, not by a fast test.
- `/SW` on `charger-near` and `SDA/MOSI` on `interface-far` are still open in every replay. Neither the new tools nor removing vias changes that.
- Gemma’s transactions took 100 to 160 s in the last run. Group moves are now one routing pass shorter and capacitor moves no longer route the whole `GND` net, but this hasn’t been measured with Gemma yet.
- The neighbour-reroute code is still off (`NEIGHBOURS = 0`); it can be deleted if it stays off.

**Proposal for the next timed run** (to decide before starting it):

- The same \~45-minute setup as last time: pictures only, the 3 core boards, 1 seed, Gemma (3.5 min) then Scripted (1.5 min), Random (3.5 min) then Scripted (1.5 min), and Mover alone (5 min).
- Same tools for all three, so Random and Mover also get the group-order search, the 6-part limit and the local pad taps.
- Held-out boards stay untouched, and multi-seed runs wait for them, as agreed.
