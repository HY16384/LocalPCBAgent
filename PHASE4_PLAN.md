# Phase 4: one command for the new default, and a first private board

Status: built as `python -m pcb_agent` and tested on the drone board on 2026-12-24. **Bare Claude beat it there** (section 8) **and on both known boards, 4 of 4** (section 11). Section 12 is the plan for making it the default; it is not built.

## 1. The command

```
python -m pcb_agent BOARD_FOLDER --ics U4 --out runs/my-block --dry-run
python -m pcb_agent BOARD_FOLDER --ics U4 --out runs/my-block --max-calls 60 --max-usd 5
```

| Option | Meaning |
|---|---|
| `--ics`, `--stay` | the chips to place, and chips the block is built around that stay. One of the two is required |
| `--parts` | exactly these small parts move. Without it Claude chooses them |
| `--dry-run` | free: prints everything step 3 lists, then stops |
| `--unlock NET,…` | lets these nets be rerouted although some of their tracks are locked in KiCad. In the working copy only. Without it such a net is refused and named |
| `--max-calls`, `--max-usd` | caps of this output folder, over all its runs. Default 60 and $5 |
| `--rounds` | fix rounds, 0 to 2. Default 1 |
| `--pause-before-stitch` | stop after the evaluation, for you to look. Run the command again to go on |
| `--fix "TEXT"` | your own finding: starts one fix round with it, whatever the reviewer said |
| `--engine-only` | no Claude at all: rule-made spec, 45 minutes of engine, Tier 1, stitch |

The source project is never written to. The command starts from the board as it stands. Without `--engine-only` a failing Claude login or a reached cap stops the run; it does not switch to the engine by itself, because that is a different result and 45 more minutes.

## 2. Stages

| Stage | Folder | What happens | Calls | Time |
|---|---|---|---|---|
| Spec | `spec.json` | as in step 4 | 1 to 4 | 1 min |
| Draft | `draft/` | Claude edits, up to 30 requests or 45 minutes | up to 30 | 16 to 30 min |
| Cleanup | `routed/` | reroutes for up to 15 minutes, no part moves | 0 | 15 min |
| Evaluate | `routed/review.json` | Tier 1, then Tier 2 | 0, then 1 (2 if the first answer is refused) | 1 min |
| Fix, only if needed | `refined/1/`, `refined/2/` | up to 8 requests on the named parts and nets, 5 minutes of cleanup, evaluate again | up to 8, plus 1 or 2 | 10 to 15 min |
| Stitch | `stitched/` | joins open pours; then a last DRC against the start | 0 | 1 min |

- **Each stage is kept**, with a `done.json` written last. Running the command again skips finished stages, so no Claude call is paid for twice. The output folder remembers the input board and options by their hash, and a run with other ones is refused.
- **A draft cut off** by a limit or the network keeps its best board. The next run starts a new draft from that board, since a conversation cannot be reopened.
- **To reroute later,** start from `routed/` or `refined/`, never from `stitched/`.
- **Reused:** `manager` (spec), `direct` (draft and fix), `p2_cleanup.adjust` (moves into `pcb_agent`), `critic.report` and `critic.pictures`, `render` with far pads hollow, `stitch`. New: the command, Tier 1, the review request, and the rule for keeping a fix.

## 3. Before anything is sent

`--dry-run` prints and saves in `sent/`:

- the exact facts and request of the spec, character for character;
- the first pictures. They show parts, pads and tracks of the block's surroundings, also those of parts outside the block;
- the privacy check: paths and e-mail addresses, as today, plus the words in a git-ignored file `private_words.txt` (names, customer, product). A hit refuses the run;
- a list of what goes out: references, values, footprints, net names and positions of fixed parts. Not sent: schematics, title block, the rest of the project.

The brief of the draft contains Claude's own spec, so it cannot be shown before the spec call. The same check runs on it, and on every later request, before sending.

## 4. Tier 1: faults, without Claude

Counted from the start board, as in step 4.

| Finding | Limit | Effect |
|---|---|---|
| Open signal net in the block | any | fix |
| DRC error added | any | fix |
| Rule of the spec broken | any that the start did not have, or that got worse | fix |
| Capacitor far from the pin it serves | over 8 mm | fix |
| | 5 to 8 mm | told to the reviewer, no fault by itself |
| Open pour | any | left to stitching |

The capacitor limits come from the 16 boards you ranked. The best-ranked ones have up to 6.3 mm (C15 on `nrf-core`), so a limit of 5 mm would send a board you chose to a paid fix. None of them is over 8 mm; one of the beaten ones is.

## 5. Tier 2: a fresh look

One request without history. It gets the facts, the spec, Tier 1's findings and the pictures, but not that Claude drew the board. It answers:

```
verdict: pass or fix
issues (at most 3): kind, parts, nets, what is wrong, what to do
```

- **Kinds:** `stranded_part`, `blocked_corridor`, `long_detour`, `cap_far_from_pin`, `other`. They follow your ranking notes: R9 in the CHG/DSG corridor, R15 far from U4, C19 away from DEC1.
- **An issue must name parts and nets of the block,** or it is dropped. A `fix` without a usable issue counts as a pass.
- **Doubt means pass,** and the prompt says so: a fix costs money and can spoil a good board.

**Checking the reviewer first** (planned before the test; the result is below): it is the same model that drew the board, so its verdict is not proven. I propose one test before relying on it: the 8 finished boards of step 4, which you have ranked, with your notes as the answer key. About 8 requests and $1. It should pass most of the 4 you chose and find at least C19 (`nrf-core` 0) and the open `U5-XC1` on the beaten ones. If it does not, Tier 2 only reports and does not start fixes.

**Result (14 of 16 requests, $1.96 of $2; code frozen as `44d9271` before the first request; details in `runs/p5/review`):**

| Question | Needed | Result |
|---|---|---|
| Verdict: passes the boards you chose | 3 of 4 | **0 of 4** |
| Verdict: finds a flaw from your notes on the beaten ones | | 3 of 4. `C19` on `nrf-core` 0, `R15`/`C21` and the `U4-VC3` loop on `protector` 0, the open `U5-XC1` on `nrf-core` 1. It passed `protector` 1 and called `AVDD` to `R23` harmless |
| Comparison of two boards: picks yours, three pairs in both orders | 5 of 6, never wrong in both orders | **5 of 6**, wrong once on `protector` 0 |

- **The verdict fails,** so Tier 2 only reports. It asks for a fix on almost every board, good or bad.
- **Its remarks are good.** On the boards you chose it named the blemishes you noted yourself: `R9` in the CHG/DSG corridor, `R15` far east, `C15`/`C16`/`C17` stacked. The command prints them, and you can hand one back with `--fix "..."`.
- **The comparison passes** and keeps its job after a fix.
- I did not reword the prompt and try again on the same 8 boards: that would fit it to the answers. A new wording needs boards it has not seen.
- The kinds of issue in the prompt came from the same notes, so even this result is a little flattering.

**So a fix now starts** from a Tier 1 fault or from your `--fix`. One line in `pcb_agent/pipeline.py` (`REVIEW_STARTS_FIXES`) turns the reviewer's own fixes on.

## 6. Which board is kept after a fix

Today the harness keeps the lowest score, and that includes track length. A tidier but longer board would be thrown away. For the fix round only:

1. **Faults decide first.** A board with more added errors, open signals or broken rules than before the fix is refused.
2. **With equal faults the newest board is kept,** not the cheapest.
3. **Then one comparison:** the reviewer of the next evaluation sees the boards before and after, as X and Y in random order, and says which is better. Only if it prefers the new one is that kept. The score is reported but has no vote.

As built: a fix with fewer faults is kept without a comparison. Your own `--fix` is kept unless it adds a fault, because nobody else should overrule it. A refused fix ends the rounds, stays in `refined/N` to look at, and stitching gets the board from before it; a test checks that byte for byte.

The cleanup may go on using the score, because it moves no part.

## 7. Price

From the ledgers of Phase 2 and step 4. The reviewer's figure is that of the 9 critic calls of Phase 2, which sent similar pictures; it is a little above your $0.05 to $0.10.

| | Requests | List price |
|---|---|---|
| Spec and draft | about 28 | $1.71 to $2.15 |
| First review | 1 | $0.12 (measured) |
| Each fix round: 8 requests and a comparison of two boards ($0.17, measured) | about 9 | $0.60 to $0.90 |
| **A run without a fix** | **about 29** | **about $2** |
| **A run with one fix** | **about 38** | **about $3** |

A run takes 35 to 50 minutes, and 10 to 15 more for each fix round.

## 8. The drone board: `Drone-Hardware/power`

Looked at read-only; every test ran on scratch copies. Nothing was sent to Claude.

**The board:** 38 x 38 mm, 6 layers, 278 parts on both sides, fully routed. One DRC error exists already (`hole_clearance`) and is not held against us. One DRC takes 5 s.

**Locked copper:** 479 of 3177 pieces on 79 nets. As you decided, a test unlocks the nets it needs, on the copy only.

**The rules in `power.kicad_dru`.** The project settings ask for 0.2 mm between holes, this file for 0.5 mm between different nets. Our router took the settings and added 1 to 4 `hole_to_hole` errors on the motor blocks. Fixed: the command reads the file, and the block below routes without an added error. The other rules you asked about were checked in the router's own report on this board:

| Rule | Router |
|---|---|
| `hole_clearance` (all four) | followed, by the file's values |
| `clearance` for SMD pads, pads, vias and tracks | followed. Looser ones are held at the net class's value: stricter, never an error |
| `edge_clearance`, track width, via size and drill | followed |
| `hole_to_hole` | ignored until now, fixed |
| Annular ring | reported by the router as met |
| Thermal gap and spokes, text sizes | not the router's job; KiCad's DRC checks them |

**Blocks tried.** The rule is the usual one: our router must be able to finish your own placement.

| Block | Result |
|---|---|
| Trip circuit U51 | 2 signals and a ground connection open, one error added; tested before the hole rule was found, not repeated |
| Regulator and sense amplifier U2, U404 | `VANA_5V` stays open at the connector J1 |
| Motor 1 driver U101 with all 13 small parts | 7 open (5 with the 0.5 mm rule, tried without the gate resistors) |
| The same, U101 stays | 3 open: `GVDD`, `GLB`, `BSTC`. Your `GVDD` uses a via inside pad 4 of U101, and our router did not make that connection even on its own |
| Phases A and B with both low-side resistors | 2 to 4 open, depending on the order (four tried); 10 minutes of cleanup did not help |
| **Phases A and B without R122** | **nothing open, no error added, 104 mm against your 99** |
| Sense amplifier U104 and 4 parts | passes, but too easy to show anything |

**Proposed block: the gate drive of motor 1, phases A and B.**

- **Moves:** C110 and C120 (bootstrap), R110, R120 and R112 (gate resistors), R102 (dead time). Four are on the back, two on the front. **U101 and the MOSFETs stay.**
- **Nets:** 9, of which 4 have locked tracks to unlock on the copy: `BSTB`, `Net-(Q101-HSG)`, `Net-(Q101-LSG)`, `Net-(Q102-HSG)`, 17 pieces in all.
- **Pours it touches:** `SWA`, `SWB` and `GND`. None is redrawn; an opened one is left to stitching.
- **Scattered start:** built, no added error, 3 open connections and 24 crossings, against 11 on your board.
- **The other three motor cells are thinned out in it.** All four cells have exactly the same layout, so the answer for motor 1 stands three more times in the board file, and bare Claude could simply copy it. In the start, cells 2 to 4 have lost the 18 parts that match our six, and the tracks of their 9 nets each. All three arms get this same start. On a real job, copying the neighbouring cell would of course be the right thing to do.
- **Limits of this test:** it is small, 6 parts, and tests a corridor more than a placement. If it succeeds, motor cells 2 to 4 no longer match cell 1, so the result is a test and not a change to adopt.

**What would be sent:**

- **Full command:** 8,460 characters of facts for the spec: references, values, part numbers, net names, how far apart parts are drawn in the schematic, and positions of the 52 parts that stay. Then pictures of the block's surroundings. Checked: no path, name, e-mail address or project name. Part and net names do show that it is a motor driver. The dry run is in `runs/p5/drone/full/sent`.
- **Bare Claude: possibly everything in its folder.** It reads files itself, so any part of the whole 278-part board and its schematics may go out. I searched them too: none of your names, no path, no e-mail address, an empty title block.
- **Engine alone:** nothing.

**Memory:** if the board is public, Claude may have seen it. The result is therefore also compared with your own placement: parts landing on your exact spots would point to memory. One block cannot prove it either way.

**Three arms, one scattered start:**

| Arm | What it is | Claude |
|---|---|---|
| Full command | sections 1 to 6 | up to 60 requests, $5 |
| **Bare Claude** | Claude Code edits the board file itself, with `kicad-cli` DRC as its only check | up to 60 requests, $5 |
| Engine alone | `--engine-only` | none |

**Bare Claude, set up:**

- **Same** model and effort (`claude-opus-5-6`, medium), same start board, same caps, at most 90 minutes.
- **Tools:** Claude Code's own `Bash`, `Read`, `Edit` and `Write`, in a folder with only the start board, its schematics and project files. No facts sheet, spec, pictures, score, cleanup or stitching.
- **Walled in** (`scripts/confined.py`, uses the kernel's Landlock): its shell sees system programs and that folder. Tested without Claude: your drone project, this project and KiCad's Python library cannot be read, and `kicad-cli` finds the same errors as outside.
- **Two limits of the wall:** it does not block the network, so I search the log for downloads; a lookup of the board voids the run. And whether Claude Code really sends its shell through the wall can only be seen with a request, so the first one is a check on an empty folder, about $0.05, counted in the cap.
- **The result** is the file as it stands at the end. If a cap ends the run, that is the result too; the task says so.
- **The task it gets:** "Place and route part of `power.kicad_pcb`, a 6-layer board. Move only C110, C120, R102, R110, R112 and R120, each staying on its side. Reroute only the nets [the 9 nets]. Change nothing else. The parts now stand scattered. Put each beside the pins it serves, with short direct tracks and few vias, following the design rules in the project files. Finished means: every connection of these nets made and no DRC error that is not there now. Check with `kicad-cli pcb drc --refill-zones --severity-all`; use no other program for boards. The file as you leave it is the result. You have 60 requests and $5."

**How it is judged:** by one hand-written spec for all three. First faults: open connections, added errors, and for bare Claude anything changed outside the block. Then your blind ranking of the three boards as X, Y and Z, without your original among them.

- **The full command is worth its price** if it finishes without faults and you prefer it to both others.
- **If bare Claude finishes and you like it as much,** the engine adds little on such a block, and we should know that.
- One block and one run each: a hint, not a proof.

**Cost and time:**

| | Expected | At most |
|---|---|---|
| Full command | $2 to $3, 35 to 65 min | $5, 60 requests |
| Bare Claude | not measured before; may well reach the cap | $5, 60 requests |
| Engine alone | $0, 45 to 50 min | |
| **Together** | **$4 to $8, about 90 min side by side** | **$10, 120 requests** |

A cap stops new requests, so the last one can end a few cents above it.

### Results (2026-12-24)

| | Bare Claude | Full command | Engine alone |
|---|---|---|---|
| **Your blind ranking** | **1st** | 2nd | 3rd |
| Open connections | **0** | 1 (`GHA`) | 2 (`GHB`, `SWB`) |
| Errors added, changes outside the block | none | none | none |
| Tracks and vias of the 9 nets (yours: 39 mm, 8) | 33 mm, 8 | 30 mm, 8, `GHA` missing | 43 mm, 11, `GHB` missing |
| Time | **6 min** | 57 min | 52 min |
| Requests, list price | 13, $1.51 | 24, $2.01 | 0 |

All together: 37 requests and $3.53 of 120 and $10. Bare Claude's numbers include the check of the wall (2 requests, $0.04).

**By the rule set before the run,** the full command was not worth its price here, and the engine adds little on such a block. One block, one run each: a hint, not a proof.

**Why the command lost,** from its log:

1. **It could not say what it wanted.** In the fix round Claude had the right idea, to run `GHA` straight between the two pads of C110. That is what bare Claude drew: 1.1 mm at 0.16 mm width. Our tools only take "move this part" and "reroute this net", so the router decides the path. Moving C110 also tore off its `SWA` link, which the tools then refused to restore.
2. **Our working area shut out the best place for R112.** The area is drawn around the scattered parts plus a margin and ended at y = 1.4 mm. You had R112 at y = 0.6, and so did bare Claude. The full command and the engine were not allowed there. This is a bug of ours, and it made the test unfair to those two. It explains R112, but not the open `GHA`.
3. **Narrower tracks:** our spec allowed 0.2 mm on gate and bootstrap nets, bare Claude kept the 0.3 mm of the net class nearly everywhere.

**The fix round did work** in its first real use: `GHB` was closed, no fault was added, and the better board was kept.

**Checked about bare Claude:** its log has no download, no board tool but `kicad-cli`, and no path outside its folder. C120, R120 and R112 stand within 0.3 mm of your places; the full command found the same places for C120 and R120. The likely reason is the copper that stayed on the board, not memory, since the repository is private. It cannot be proven.

**Before using that board:** it has vias in or at pads (`GHB` at U101 pin 16 and R120, `HSG` at Q102 and R120, `BSTB` at C120) marked filled and capped, which the board house must then do. Your own board has vias in several of the same pads, not marked as filled. The mark came from our router's leftovers in the start board. Motor cells 2 to 4 are thinned out in it, so it is a test result, not a file to adopt.

**What went out beyond the dry run:** bare Claude also got your account's e-mail address, which Claude Code adds itself, and your login name, through a file listing.

## 9. Steps

1. **Build, no Claude calls** (done). The stages, Tier 1, resuming and `--dry-run`, `--unlock`, and the hole spacing of a `.kicad_dru`, with tests on a stand-in for Claude. Then `--engine-only` for real on a small known block: the mixer's `IC1` finished in 43 minutes with nothing open, no error added and cost 1894 against 1953 for the designer's layout. The run also showed a bug, now fixed: 4 old errors elsewhere on the board were called new, because KiCad had named another pad beside the same track. It would have started a paid fix for nothing.
2. **Check the reviewer** on the 8 ranked boards (done, section 5).
3. **Dry run on the drone board** (done).
4. **The test run** of the three arms (done, `scripts/p5_bare.py` for bare Claude).
5. **Results** into this file (done). No pushes.

## 10. Permission

- **Given on 2026-12-24:** the design in sections 1 to 6, and the reviewer check on the 8 step 4 boards within 16 requests and $2.
- **Given on 2026-12-24:** the three arms on the drone block, up to 120 requests and $10. The repository `Drone-Hardware` is private.

## 11. Proposed next: does bare Claude also win on the known blocks?

- **Test:** bare Claude on `protector` and `nrf-core`, two runs each, from the same start boards as in step 4 of Phase 3. Then a blind ranking against the four boards you chose there, which exist already.
- **Price:** about $6 and half an hour; at most $12 ($3 a run) and 160 requests.
- **If it wins at least 3 of 4,** Claude editing the file becomes the default draft. The command keeps what bare Claude lacks: the wall, the checks for faults and for changes outside the block, resuming, the comparison after a fix, and stitching.
- **What counts as a win,** written down before any run had ended: you rank it first, and it has no open signal, no added error and no change outside the block. The runs are capped at 40 requests and $3 each.
- **A weakness of this ranking:** you have seen the four older boards before, so it is only partly blind.
- **If not,** the present command stays, and the working area (reason 2) is fixed first.

### Results (2026-12-24)

**Bare Claude won 4 of 4,** three of them clearly. All eight boards are free of faults. The four runs took 72 requests and $8.07 of 160 and $12.

| | Your ranking | Tracks and vias of the block's nets, bare / command | Time, bare / command | List price, bare / command |
|---|---|---|---|---|
| `protector` 0 | bare, landslide | 168 mm, 7 / 208 mm, 10 | 9 / 44 min | $1.91 / $2.15 |
| `protector` 1 | bare, clear | 175 mm, 17 / 218 mm, 18 | 11 / 46 min | $1.89 / $1.76 |
| `nrf-core` 0 | bare, landslide | 119 mm, 13 / 136 mm, 14 | 11 / 32 min | $2.31 / $1.89 |
| `nrf-core` 1 | bare, closest | 140 mm, 15 / 136 mm, 14 | 9 / 38 min | $1.97 / $1.71 |

- **What decided it** (your notes): every filter pair and capacitor beside its own pin, tracks without vias on the back, and no stranded part. The old boards' known flaws were all of the kind "this part stands in the wrong place".
- **Only partly blind:** you recognised all four old boards. You called pairs 1 to 3 landslides or clear wins even so. The track lengths agree in three of four pairs.
- **The width rule** of the hand-written spec (`nRF52_VDD` at least 0.25 mm) was kept by both bare runs and broken by both old boards, although bare Claude was never told about it.
- **With the drone block: 5 of 5.** Still untested: a whole board, a block with more than 16 parts, a switching converter, fast differential pairs.

## 12. The new default (to be approved)

**The idea:** Claude edits the board file, walled in. Our program stays in charge of everything round it: what may change, what counts as a fault, what is kept.

| Stage | Today | New |
|---|---|---|
| Spec | Claude writes it, 1 to 4 requests | only if you do not give `--parts`: Claude chooses them, 1 request. The nets follow from the parts |
| Draft | our move and reroute tools, 16 to 45 min | Claude Code in the wall, up to 40 requests, $3 or 90 minutes; so far 11 to 22 requests, 6 to 11 min |
| Cleanup | 15 min of rerouting | gone. It was there to repair what the tools could not say |
| Tier 1 | open signals, new errors, broken rules, far capacitors | the same, **plus any change outside the block**. Such a board is refused, not repaired |
| Tier 2, comparison, stitching, `--fix`, resuming | as built | as built |
| Fix round | our tools | a new walled session with the board and the list of faults, up to 15 requests |
| `--engine-only` | as built | as built, with the working area fixed (section 8) |

- **Caps:** 60 requests and $5 for one output folder, as now. Expected: about $2 and 12 minutes, or $3 and 20 minutes with a fix.
- **Cut off:** a session cannot be reopened. The next run starts a new one from the file as it was left, if that file is still a valid board.

**What this means for private boards:** Claude can read every file in the working folder, so the whole board and its schematics may go out, not only the block.

- `--dry-run` lists the files and the task text, and searches all files for your private words. A hit refuses the run, as today.
- Your login name no longer reaches it. The wall now hides the user list, the environment and the other running programs; `tests/test_confined.py` checks that. It could see command lines of other programs before; no run had looked.
- Claude Code itself still adds the e-mail address of the account you are logged in with. I know no way to turn that off.
- The wall does not block the network. After each session the program searches the log for downloads and refuses the board if it finds one.

**The old draft tools** (`direct.py`, the draft and fix part of `pipeline.py`) are deleted once the new way has passed its test. `manager`, `critic` and the engine stay, because the reviewer and `--engine-only` use them.

**Steps:**

1. Build it with tests on a stand-in for Claude. 0 requests.
2. One real run of the finished command on a block bare Claude has not seen, at most 60 requests and $5. I suggest the regulator and sense amplifier of your drone board (U2, U404): a new kind of circuit, on which our own router failed (`VANA_5V` stays open).
3. Results here, then your decision about deleting the old tools.
