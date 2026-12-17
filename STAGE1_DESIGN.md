# Stage 1 Design Document: Agent Harness

**Parent doc:** `DESIGN.md`
**Status:** v2, revised 2026-12-15 (v1 is in `archive/STAGE1_DESIGN.v1.md`). Milestone 0 results are in §6 and Milestone 1 results are in §7.
**Goal:** find out whether an off-the-shelf local model can improve a routed board more than simple non-model baselines can, using existing placement and routing tools.

---

## 1. Key Decisions

### 1.1 Python harness, not a Rust workspace

- **Decision:** one small Python package. No custom parser, router or renderer.
- **Why:** KiCadRoutingTools (KRT) has a Python interface with a Rust routing core, so the heavy routing work is already native. The slow steps are KRT calls and `kicad-cli` DRC, which a Rust harness would not speed up.
- **Revisit when:** profiling shows our own Python code is a significant share of loop time.

`kicad-cli` 10.0.2 DRC timings with `--refill-zones` on the development Mac (M3 Pro, 18 GB), three runs per board:

| Board | Time per run |
| --- | --- |
| Arduino_Micro (KiCad template) | 3.1–3.3 s (6.9 s on the first run) |
| Drone `interface` | 3.1–3.3 s |
| Drone `fpga` | 4.7–4.9 s |
| Drone `power` | 6.8–7.9 s |

### 1.2 Wrap KiCadRoutingTools

KRT is MIT-licensed and supports KiCad 9 and 10. It is pinned to commit `3bd7b69f82ae788cb4059ec4b3f36c367d7481af` (router 0.24.18). Rerun the `scripts/m0_*.py` checks before upgrading.

| Need | KRT tool |
| --- | --- |
| Rip up nets | `route.py --undo` with named nets |
| Reroute a net | `route.py --nets … --force-reroute` |
| Via and layer preference | `--via-cost`, `--layer-costs` |
| Waypoints | `--guide-corridor` |
| Reconnect zone-net pads | `route.py --nets <zone net>` without `--force-reroute` |
| Differential pairs | `route_diff.py` |
| Move or rotate parts | `place_pose.py` |
| Fast local DRC | `check_drc.py` |
| Board crops | `route_render.py`, `render_nets.py` |

**Required safeguards.** Milestone 0 confirmed that each of these is needed:

- **Pass `--no-fix-drc-settings` on every routing call.** By default, KRT rewrites the output's `.kicad_pro` so the DRC limits match what it routed. That would let the router loosen the rules it is scored against.
- **Pass `--escalation board`.** Otherwise, KRT may place vias smaller than the board allows when routing is tight.
- **Pass `--keep-input-copper`.** Otherwise, KRT tidies up zone-net tracks elsewhere on the board.
- **Restore the original `.kicad_pro` and `.kicad_dru` after every call.** KRT can write its own notes into `.kicad_pro`.
- **Never pass `--clearance-ceiling` or `--relax-drc-severities`.** Both change project rules.
- **Set `KICAD_RIP_PREEXISTING=0`, `KICAD_FINALIZE_RIP=0` and `KICAD_RECONCILE_RIP_ESCALATION=0`.** Otherwise, KRT may rip up small nets the agent didn't name. The third covers KRT's retry of a failed net, which ignores the first.
- **Set `KICAD_DIRECT_FIRST=0`.** Otherwise, KRT moves nets on BGA pads ahead of the order given to `reroute_nets`.
- **Thin the leftovers inside pads.** After joining a narrow pin with a thin track, KRT can leave a 0.14 mm piece of the wide one in the pad, which shorts the pins beside it. `_thin_ends` narrows such pieces, then routes the net once more, because the wide piece may have been the only link to the next pin.
- **Verify every call.** Reject the edit if the `.kicad_pro` or `.kicad_dru` rules changed, if a footprint outside `scope.allowed_refs` moved, or if copper changed on a net outside the request or outside `scope`. Ignore KRT's own `kicad_routing_tools` key when comparing rules. The only exception is zone-net copper serving the pads of a part that was legally moved.
- **Don't trust exit code 0.** KRT returns 0 even when it keeps the old route because it couldn't find a new one. Compare the copper and tell the model when nothing changed.

**Zone nets** (nets carried by a copper pour, such as GND) need separate handling:

- Never run `--undo` on a zone net by name. It could strip that net's tracks and vias across the whole board.
- `--force-reroute` skips zone nets. A normal `route.py` run that names the zone net is documented to reconnect its pads to the pour.
- That reconnection step sometimes rips up a signal net that is in its way. `KICAD_FINALIZE_RIP=0` blocks this, so some pads may stay unconnected. In Milestone 0, every zone-net pad reconnected across 20 test moves with this setting on.

**Rendering:** `route_render.py` supports cropping, layer filtering, mm rulers, part labels and highlighted tracks. `render_nets.py` draws chosen nets brightly and fades the rest. Neither appears to label nets by name, so add that through the renderer's `overlays` hook.

**Trace width:** when space is tight, KRT narrows traces down to the board minimum, and DRC accepts it. In one test, about 40 mm of `VBAT` went from 0.6 mm to 0.15 mm. KiCad's net-class widths don't prevent this, because KiCad treats them as defaults, not minimums. The harness checks every edit, using the first of these that applies:

1. **The Manager's `net_width` rule** (§3.1). KRT is asked for `min_width_mm`. For that call only, the scratch copy's minimum track width is set to `neck_width_mm`, so KRT can't neck down further. The edit is rejected if it adds violations.
2. **The width the net started with.** The edit is rejected if the net's average width, or the width of its narrowest tenth, drops by more than 10%.
3. **The net class**, for nets that start with no traces. The edit is rejected if the average width is more than 10% below the class width.

Nets in `no_width_rule` skip checks 2 and 3 and are held to the project's minimum track width, so the spec is refused if the project doesn't set one. Zone nets without a rule get none of these checks.

**Differential pairs:** when `route_diff.py` can't couple a pair, it routes the two sides separately and still returns 0. DRC and the score both accept that. The harness therefore rejects any pair edit unless KRT reports every pair as coupled. KRT also widens a gap that is below the board's clearance and still reports the pair as coupled, so the harness measures the result itself when the pair has a `diff_pair` rule (§3.1).

**Known limits:** KRT has no push-and-shove. Guide corridors are best-effort, and KRT gives no clear warning when a route misses a waypoint (one test passed 1.9 mm away). The harness must measure the distance itself and report it.

### 1.3 `kicad-cli` is the authority

- Run `kicad-cli pcb drc --format json --severity-all --refill-zones` on a full project copy. Zones must be refilled because moved copper leaves old fills stale.
- KRT's `check_drc.py` is only a quick screen. Run it with `--clearance-margin-mm 0.0005`, which its docs describe as KiCad's own tolerance. Log every disagreement with `kicad-cli`.
- Ignore its `via-in-paste` results, which KiCad's DRC doesn't check. It matched KiCad on via-size errors but reported only 1 of 7 clearance errors on `vl53l9cx`, so a clean screen never replaces `kicad-cli`.
- Compare DRC reports with the `date` field removed. In three runs on each of five test cases (four boards, one of them also without its project files), `date` was the only difference. Two of the cases had existing DRC errors.

### 1.4 Snapshot the whole project

A snapshot includes `.kicad_pcb`, `.kicad_pro`, `.kicad_dru`, `.kicad_sch` files and any project library tables.

Copying only the board changes the result. Without its sibling files, the Arduino_Micro template went from 0 DRC errors to 34 `copper_edge_clearance` errors because the project's rules were missing.

### 1.5 Local model

The development Mac has 18 GB of memory shared with the OS and KiCad. A 4-bit 32B model needs about that much for its weights alone, so it is not an option there.

- Choose the model in Milestone 2 by testing two or three smaller tool-calling vision models that fit.
- Record tool-call validity, seconds per turn and peak memory.
- Use an OpenAI-compatible endpoint so a larger model on another machine can be swapped in.

### 1.6 Related projects

- **`Ssbullock/pcb-layout-llm`:** its `pcb_agent_harness.py` already has a tool-calling loop over KRT with snapshots, undo and rip-up and reroute. This project differs in visual critique, score-gated transactions, locked constraints and escalation. The repo has **no license file**, so use it for ideas and don't copy code without permission. The repo does not contain the 23 benchmark board files.
- **`BackplaneWorks/Backplane`:** reference only. Don't fork it.

---

## 2. Layout

```text
LocalPCBAgent/
├── DESIGN.md
├── STAGE1_DESIGN.md
├── pyproject.toml
├── pcb_agent/
│   ├── board.py        # Independent board reader, copper removal, change detection
│   ├── project.py      # Snapshot and restore of the whole project
│   ├── krt.py          # KRT subprocess wrapper with the required safeguards
│   ├── evaluate.py     # kicad-cli DRC, triage metrics, Board Score
│   ├── spec.py         # Hybrid Layout Spec: scope, net widths and differential pairs (other constraints in Milestone 3)
│   ├── tools.py        # Edit tools, scope and verification of every edit
│   ├── loop.py         # Transactions, escalation, JSONL log
│   ├── policies.py     # Scripted, mover and random baselines
│   ├── model.py        # Local model policy over an OpenAI-compatible endpoint
│   └── render.py       # Focused picture of one net and what is in its way
├── tests/
└── fixtures/           # Small KiCad projects with specs
```

---

## 3. Specifications

### 3.1 Hybrid Layout Spec

A versioned JSON file, validated on load. Unknown parts, pins or nets are errors.

**`hard_constraints`**

| Rule | Fields | Check |
| --- | --- | --- |
| Proximity | `child`, `child_pad`, `parent`, `parent_pin`, `max_dist_mm` | Edge-to-edge distance between the two pads |
| Differential pair (`diff_pair`) | `net_p`, `net_n`, `width_mm`, `gap_mm`, `max_skew_mm`, `max_uncoupled_mm`, `tolerance_mm` (optional, 0.03) | See below. **Enforced now** |
| Keepout | `polygon`, `layers`, `items` | No listed item inside the polygon |
| Net width (`net_width`) | `nets`, `min_width_mm`, `neck_width_mm`, `max_neck_mm`, `exempt_pads` (optional) | See below. **Enforced now** |
| Net class | `nets`, `width_mm`, `clearance_mm`, `via_size_mm` | Must match the project's own rules |
| Placement loop area (`placement_loop_area`) | `pads`, `max_area_mm2` | Area of the polygon through the listed pads, in order |
| Net length (`max_net_length`) | `net`, `max_length_mm` | Total routed track length of the net |
| Separation | `net_a`, `net_b`, `min_dist_mm` | Minimum copper-to-copper distance, excluding zones |

**Net width:** the Manager sets the minimum track width of each power net.

```json
{
  "version": 1,
  "hard_constraints": {
    "net_width": [
      {"nets": ["VBAT"], "min_width_mm": 0.5, "neck_width_mm": 0.15, "max_neck_mm": 2.0, "exempt_pads": ["U5.3"]}
    ],
    "no_width_rule": ["FB_5V"]
  }
}
```

- Track narrower than `min_width_mm` is allowed only as a neck that ends at a pad, is no longer than `max_neck_mm` and is at least `neck_width_mm` wide. Connected thin tracks count as one neck, including through vias, and a pad separates two necks.
- `exempt_pads` (`"PART.PAD"`) are low-current connections such as sense pins and pull-ups. A thin branch that only leads to exempt pads may be any length or width.
- The Manager gives widths, not currents. Converting a current into a width depends on copper thickness, layer and allowed temperature rise.
- **Every likely power net needs a decision.** Loading stops if one has neither a `net_width` rule nor an entry in `no_width_rule`. A net counts as likely power if its name looks like a supply rail, it has a copper pour, or its net class or main track is wide. Ground pours and nets outside `scope` are skipped. The detection is a heuristic, so it can miss a net with an unusual name.
- Without a spec file, the run continues and logs the undecided nets.
- **Not checked:** current through vias, and narrow spots in copper pours. A wide trace through one small via is still a bottleneck.

**Differential pairs:** the Manager declares each pair with its width and gap, both taken from the impedance target and stackup.

```json
{
  "version": 1,
  "hard_constraints": {
    "diff_pair": [
      {"net_p": "/CSI_D0_P", "net_n": "/CSI_D0_N", "width_mm": 0.24, "gap_mm": 0.21, "max_skew_mm": 1.0, "max_uncoupled_mm": 4.0}
    ],
    "no_pair_rule": []
  }
}
```

- **Coupling:** track on either side that misses the width or gap by more than `tolerance_mm`, or whose partner is on another layer, counts as uncoupled. The worse side may have up to `max_uncoupled_mm`, which covers the fan-out at pads and vias.
- **Skew:** the difference in routed length. Each via adds the board thickness, so an extra via on one side counts. This overstates vias that stop at an inner layer.
- **Routing:** KRT gets the width, gap and skew limit, and adds meanders to the shorter side when needed. Both halves are always rerouted or ripped up together.
- **Every likely pair needs a decision**, as with widths. Nets whose names look like a pair (`P`/`N`, `+`/`-`, `DP`/`DM`) need a rule or an entry in `no_pair_rule`. A rule also works for pairs with other names, although KRT may not be able to route those.
- A gap below the project's clearance is refused on load, because KRT would widen it.
- **Not checked:** impedance itself, the reference plane under the pair, and matching between pairs, such as a clock and its data lanes.

Spec sections that aren't enforced yet are refused on load, so a rule is never silently ignored.

`placement_loop_area` checks part positions only. It cannot see a long detour in the routing, so pair it with `max_net_length` on critical nets such as `SW_NODE`. Routed loop area and return-path quality are not checked in Stage 1, because return current often flows through a plane.

**`design_intent`:** one or two sentences per block or net group. Shown to the model and never scored.

**`macro_floorplan` (optional):** named bounding boxes.

**`scope` (optional):** restricts the agent to a subset of the board (e.g., a single buck converter block). If `allowed_nets` is omitted, every net is editable. If `allowed_refs` is omitted, only resistors, capacitors, inductors and ferrite beads (`R`, `C`, `L`, `FB`) may move.

- `allowed_refs`: list of component references the agent may move or rotate. All other footprints are locked.
  - The default protects parts whose position matters, such as connectors, microphones and mounting holes. None of our boards lock them in KiCad, and moving one could improve the score while ruining the product.
- `allowed_nets`: list of net names the agent may rip up or reroute. All other nets are locked.
- `allowed_bbox` *(optional)*: `[x_min, y_min, x_max, y_max]` in mm that moved parts and newly routed copper must stay inside.

Check the scope when loading the spec. Report an error if a net in `allowed_nets` has pads outside `allowed_bbox`, since rerouting it would always be rejected.

If the spec and the KiCad project disagree on a net class, stop and report it. Never change either one automatically.

### 3.2 Tools

**Inspection**

The model always gets exact numbers: open nets, DRC errors, rule violations, and for each bad net its length, vias, excess and what lies on the straight line between its pads. Movable parts are listed with their rotation and the pad each pin should reach. With images on, which is the default, it also gets:

- **A focused picture** at the start of every transaction: one problem net in cyan with its direct line dashed, up to three nets in its way in other colours, movable parts in numbered yellow boxes, and everything else dim. Tags are large, and a printed legend maps them to names, because Gemma spends only about 260 tokens on a picture of any size above 896 px.
- `render_crop(target, blockers, bbox, layers)`: the same kind of picture for any net or area, at most twice between edits

Planned, not built:

- `render_schematic(sheet, bbox)`: uses `kicad-cli sch export svg`, then rasterizes the crop
- `measure_clearance(net_a, net_b)`

**Edits**

- `place_near(ref, pad, angle, route=true)`: the nearest free spot to a pad, turned to suit unless an angle is given
- `place_at(ref, x, y, angle, route=true)`: an exact position, as read from the picture's grid
- `reroute_nets(nets, via_cost, layer_costs)`: rips up several nets and routes them again in the order given, as one edit. This is the way past a blocker.
- `reroute_net(net, layer_costs, via_cost, waypoints)`, `rip_up_nets(nets)`, `move_component(ref, dx, dy)`, `rotate_component(ref, angle)`: used by the baselines. A model is offered only the first three, because it mixed up `reroute_net` and `reroute_nets`.

Our own code looks for a free spot first, using part outlines, pads and tracks. KRT then settles the part there, and KiCad's DRC judges it once. The DRC at the end of the transaction stays the authority.

With `route=false`, only the part's zone pads are reconnected, so several parts can be placed before any signal net is routed. `with_cluster` arrives with cluster moves in Milestone 3.

**Control**

- `submit()`: ends the transaction and requests evaluation
- `abandon()`: discards the transaction
- `escalate(reason)`

Edit rules:

- **Scope enforcement:** when `scope` is set, edits targeting a part outside `allowed_refs` or a net outside `allowed_nets` are rejected immediately. Moving a part is also rejected if any of its non-zone pads belong to a locked net, if any part in its cluster is outside `allowed_refs`, or if its moved cluster or newly routed copper exits `allowed_bbox`. Zone nets don't need to be in `allowed_nets`: the harness may change the zone-net copper serving a moved part's pads, and nothing else on that net.
- Moving a part first removes the copper that would be left behind:
  - **Signal nets:** rip up the whole net on each moved pad, then reroute it as part of the same edit. This saves edits, and the policy can still reroute the net again with other options.
  - **Zone nets:** remove only the tracks and vias that serve the moved pads, then reconnect those pads automatically. Keep any copper shared with a pad that didn't move. Removing this local copper may need a small helper of our own.
- After a move, check the part's pads against existing tracks and vias before rerouting. `place_pose.py` doesn't check this and can place a part on top of another net.
- If a zone-net pad can't be reconnected, return its part, pad and net to the model. It also counts as an unrouted connection in the score.
- With `with_cluster=false`, a bound child can move alone as long as it stays within `max_dist_mm`.
- Illegal edits are rejected at once with a structured reason and leave the board unchanged.
- KRT's pour guard is off (`KICAD_POUR_GUARD=0`). It treated existing pours as obstacles and blocked short, legal routes. The final DRC still catches a pour cut in two, but nothing detects a track that only narrows one.
- `rip_up_nets` refuses zone nets. `reroute_net` on a zone net only reconnects its unconnected pads and never rips up existing copper.

**Deferred:** `swap_pins`, because it must update the schematic too, and `rip_up_region`, because ripping up named nets covers the need.

### 3.3 Transaction Loop

The agent improves a block that is already placed and routed. First placement is the orchestrator's job and is tested separately.

A model's conversation continues from one transaction to the next and starts again at 10,000 tokens. The server can only reuse text it has already read, so changing the tool list or the start of the prompt costs about 28 s.

The Board Score decides what is kept. It counts only open connections, errors, rule violations, length and vias, so fixing other visible ugliness earns nothing.

**Steps of a transaction**


1. Start from the current board and show the model a short text summary: score, top suspect areas (filtered to `scope` when set), KiCad's current open connections and errors, relevant intent and recent rejections. Listing the problems matters because a reroute can complete its own net and still cut a GND pour in two.
2. Let the model inspect and edit, up to `max_edits`. Reaching the limit submits automatically.
3. Skip the fast screen for now. `check_drc.py` takes about 2 s and misses clearance errors, while the full DRC takes 3–8 s. Revisit this in Milestone 2.
4. Evaluate with `kicad-cli`, then compute the score.
5. **Better than best:** save it as the new best and reset the stall counter.
6. **Not better:** keep it as the current board and add one to the non-improving count. After `max_non_improving` in a row, revert to the best board.
7. Old pictures stay in the model's conversation until it starts again, because removing them would force the server to read everything again.

Transactions that break a hard constraint the starting board met are always reverted.

Starting values, to be tuned:

| Setting | Value |
| --- | --- |
| `max_edits` | 6 |
| `max_non_improving` | 3 |
| `stall_limit` (transactions without a new best before escalating) | 10 |

### 3.4 Board Score

Compare as an ordered tuple, where lower is better:

```python
score = (
    unrouted_connections,   # kicad-cli unconnected_items
    drc_errors,             # kicad-cli violations with severity "error"
    constraint_violations,  # Hybrid Layout Spec
    signal_length_mm + via_cost_mm * signal_via_count,  # zone nets excluded
)
```

- **Zone nets are excluded from the last tier.** GND stitching vias are good practice, but counting them would reward removing them. In Milestone 0, counting them made the autorouter look 30–40% better than the original layouts on three boards. Without them, the original layouts were better on all five boards compared.
- `via_cost_mm` is set per board and defaults to 7.5, which matches KRT's default via penalty.
- DRC warnings are logged and not scored, since many come from silkscreen or library differences the agent can't fix.
- Record the starting board's violations, so reports can separate existing problems from new ones.

Triage metrics use the detour definitions in `DESIGN.md` §3.1.

### 3.5 Escalation

Escalate when `stall_limit` is reached, when the model calls `escalate`, or when a check finds constraints that can't all be met. The report contains `colliding_constraints`, `attempted_fixes` and board and schematic crops.

Only report a conflict as proven when a check shows it. Otherwise, call it a stall and list the constraints that caused the most rejections.

### 3.6 Trajectory Log

Write one JSONL record per tool call and one per transaction. Include snapshot IDs, model and prompt versions, the KRT commit, tool arguments, results, scores and verdicts.

Log these times separately: `model_ms`, `krt_ms`, `render_ms`, `drc_ms` and `total_ms`. Together with the transaction count, they show whether a poor result came from bad choices or slow inference.

---

## 4. Milestones

**Milestone 0: Baseline**

- Install and pin KRT.
- Choose 3–5 development boards, including some of our own, and set aside at least 5 different boards for the final test.
- Run the plain autorouter and record scores and times.
- Test every KRT option listed in §1.2 on the pinned commit, including all the safeguards.
- Move a part with GND or power-zone pads on a 2-layer and a 4-layer board. Check that its pads reconnect and that zone-net copper elsewhere is unchanged.
- Run DRC twice on each unmodified board and confirm the reports match, ignoring `date`.
- Render one crop with highlighted nets and net-name labels, and confirm the labels are readable.
- **Done when:** all of these checks pass on every development board they apply to, or the design is updated to handle the failure.

**Milestone 1: Harness without a model**

- Build snapshots, the KRT wrapper, score and transaction loop.
- Drive them with a scripted policy and a random policy.
- **Done when:** restoring a snapshot reproduces the same files and DRC result, and the scripted policy fixes a deliberately bad route.

**Milestone 2: Local model**

- Compare candidate models, then run text only against text plus images.
- **Done when:** the model completes full runs unattended, and we know whether images help.

**Milestone 3: Constraints and escalation**

- Add cluster moves, all hard-constraint checks and the escalation report.
- **Done when:** a spec with deliberately conflicting rules produces a correct report.

### Exit Criteria

Stage 1 agents do local jobs, so they are tested on local tasks: a block with a bounding box, the parts and nets that may change, and a one-sentence goal. Run every policy on tasks built from the held-out boards, at least three times each, with the same wall-clock budget:

- **Scripted:** reroutes the worst nets, with defaults, then with few vias, then together with the nets in their way
- **Mover:** puts each part next to a pad it connects to, then routes like Scripted
- **Random:** random edits with the same tools

Every policy starts from the same finished but mediocre board and can use the same tools. Policies are compared with each other on Board Score, at equal time, which decides, and at equal edits, which shows the quality of the choices. The original designer's routing cost is reported for reference only, because that placement isn't necessarily good. No run stops early for reaching it.

Stage 1 succeeds when:

1. The agent's median score beats **every** baseline on most held-out tasks, with placement and routing tasks reported separately.
2. No final board is worse than its starting board.
3. No run changes project rules, locked parts, or nets outside the request and `scope`.
4. The conflicting-constraint fixture escalates correctly.

**Diagnosis:** also compare the agent and the random policy after the same number of transactions. This doesn't affect pass or fail.

| Agent vs. random | Meaning |
| --- | --- |
| Wins on both time and transactions | The model is useful as is |
| Wins per transaction, loses on time | Good choices, but inference is too slow |
| Loses per transaction, wins on time | The model is getting more attempts, not making better choices |
| Loses on both | Poor choices, so fix the prompts, tools or model |

If the agent doesn't beat the baselines on time, stop and fix the cause before starting Stage 2.

---

## 5. Open Questions

- Which local model fits in memory and makes reliable tool calls?
- Do board images help a model of that size?
- Can KRT calls be made faster? A single-net reroute took about 8–65 s, depending on the board.

---

## 6. Milestone 0 Results (2026-12-15)

Scripts are in `scripts/m0_*.py`. Board copies and outputs are in `runs/m0/`, which git ignores.

**Boards**

- **Development:** `tof`, `battery-charger`, `interface` (2-layer), `vl53l9cx` (4-layer), `fpga` (6-layer).
- **Held out:** `power`, `hat`, `hdmi-adapter`, `RP2350_80QFN_minimal`, `acoustic-array` (4-layer). `acoustic-array` was saved by a newer KiCad, so we use a copy converted with `Pi-camera/tools/pcb_to_kicad10.py`, stored in `runs/heldout/acoustic-array/`. The script overwrites its input, so run it only on a copy. The converted board has 0 unrouted connections and 0 DRC errors in KiCad 10.0.2. Its schematic has not been converted.

**Checks**

| Check | Result |
| --- | --- |
| DRC repeatability | Two runs matched on all five development boards |
| KRT's default settings | Unsafe: changed project rules on all five boards and nets outside the request on three |
| Single-net rip-up and reroute with safeguards | Only the requested net changed, with no rule changes. On `fpga`, no legal new route was found, so the old one was kept |
| Layer preference, waypoints | Worked on `vl53l9cx`; the waypoint was missed by 1.9 mm |
| Via cost | Accepted, but raising it changed the via count on only one of five boards |
| Differential pairs | **Corrected in Milestone 1.** Both `vl53l9cx` pairs passed DRC, but KRT had split each one into two uncoupled traces. See §7 |
| Moving parts with zone-net pads | 19 of 20 moves passed every check, and all zone-net pads reconnected |
| Labelled crop | Readable; about 0.2 s to draw |

- Test moves were 0.3 mm on resistors and capacitors. Larger moves and ICs have not been tested.
- The failed move (`fpga` R22) left one signal connection open. Four other parts had no legal 0.3 mm move.
- A full part move took about 30–90 s, including the test's DRC runs.

**Autorouter baseline**

Each board had its tracks and vias removed and its placement and pours kept. Scores are (unrouted, DRC errors, signal routing cost).

| Board | Original layout | Autorouter | Time |
| --- | --- | --- | --- |
| `tof` | (0, 0, 228.4) | (0, 0, 240.0) | 49 s |
| `vl53l9cx` | (0, 8, 266.7) | (0, 7, 269.2) | 35 s |
| `battery-charger` | (0, 0, 879.1) | (0, 0, 1220.4) | 94 s |
| `interface` | (0, 0, 1094.9) | (2, 0, 1217.1) | 176 s |
| `fpga` | (0, 0, 2125.9) | Not finished | Stopped at 25 min |
| `acoustic-array` (held out) | (0, 0, 2654.6) | (1, 0, 2995.6) | 208 s |

- Each board was autorouted once.
- On `acoustic-array`, the one unrouted connection is U2 pad 8 (GND) to the top-layer GND pour.
- Routing cost doesn't predict autorouting time: `acoustic-array` costs more than `fpga` but finished in 208 s. Time `power` and `hat` before deciding whether they can start from an autorouted board.
- Three single-net reroutes on `acoustic-array` with the safeguards on took 13–21 s. Each changed only the requested net and added no unrouted connections or DRC errors, but none lowered the cost. This board was used only to check that the tools work, not for tuning.

---

## 7. Milestone 1 Results (2026-12-15)

The harness is in `pcb_agent/`. Run it with:

```bash
.venv/bin/python -m pcb_agent.loop PROJECT_FOLDER RUN_FOLDER --policy scripted --spec SPEC.json
```

`--spec` is optional.

Each run folder holds `log.jsonl`, every snapshot as an openable KiCad project, and the result in `best/`. The source project is never modified.

**To see what a run did**, start the viewer with `.venv/bin/python -m pcb_agent.view` and open http://127.0.0.1:8765. It shows the board before and after every step, what the agent did, the nets and the remaining faults. It works on old runs, follows one that is still going, and never writes to a run folder.

**Acceptance checks** (`scripts/m1_check.py` on `vl53l9cx`)

| Check | Result |
| --- | --- |
| Restoring a snapshot | Same files and same DRC report |
| Fixing a deliberately bad route | Cost went from 284.2 to 263.0 in six transactions. The original was 266.7. The policy wasn't told which net was bad |

**Policy comparison:** one 4-minute run per policy, with both policies running at the same time. Scores are (unrouted, DRC errors, constraint violations, signal routing cost).

| Board | Start | Scripted | Random |
| --- | --- | --- | --- |
| `tof` | (0, 0, 0, 228.4) | No improvement | (0, 0, 0, 228.1) |
| `vl53l9cx` | (0, 8, 0, 266.7) | (0, 7, 0, 256.1) | (0, 8, 0, 260.1) |
| `battery-charger` | (0, 0, 0, 879.1) | (0, 0, 0, 871.3) | (0, 0, 0, 876.1) |
| `interface` | (0, 0, 0, 1094.9) | No improvement | (0, 0, 0, 1094.1) |
| `fpga` | (0, 0, 0, 2125.9) | (0, 0, 0, 2086.3) | (0, 0, 0, 2108.4) |

- Every final board was checked again: rules unchanged, no zone-net changes, no narrowed traces, and the same score from a fresh DRC run.
- These are single short runs from layouts that were already good, so they show that the harness works, not which policy is better.
- Runs completed 4–32 transactions in 4 minutes. KRT took most of the time.
- The last width check was added after the `tof`, `vl53l9cx` and `battery-charger` runs. Their final boards pass it, but those runs were not repeated.

**Problems found and fixed**

- KRT narrowed power traces and split differential pairs. DRC and the score accepted both (see §1.2).
- Even with all safeguards on, KRT sometimes changed a neighboring net. The harness rejects those edits.
- A reroute can finish its own net and still cut a GND pour in two. Policies now see KiCad's open connections and errors.

**Known limits**

- Both `vl53l9cx` differential pairs can't be rerouted. KRT finds no room at the pads to start a coupled route, even with the pairs' real width and gap, finer grids and other setbacks. Coupled pairs do work on KRT's LVDS sample board.
- Waypoints are often skipped on crowded boards. The tool reports how far the route missed.
- Some wide nets can't be rerouted without narrowing, so they keep their original route.
- The constraint tier of the score covers only track width and differential pairs until Milestone 3. The score still can't see loop area, return paths or separation.

**Net width rule, added after the runs above**

Each net got a trial rule, and its traces were rerouted once from the original layout and once after removing all of them:

| Net and minimum width | Rerouting the original | Starting with no traces |
| --- | --- | --- |
| `fpga` `VBAT`, 0.5 mm | Fixed its one violation | No violations; 2 of 19 connections still open |
| `interface` `/XIAO_5V`, 0.5 mm | Rejected | Fully routed, no violations |
| `interface` `+1V8`, 0.4 mm | Accepted, but its one violation remains | Rejected |
| `battery-charger` `/PMID`, 0.8 mm | Accepted, no violations | Rejected: the only route found was 0.2 mm wide |
| `battery-charger` `/CHG_BAT`, 0.4 mm | Accepted, no violations | Fully routed, no violations |

- In a full run on `fpga` with rules on `VBAT` and `VANA_5V`, the scripted policy removed both existing width violations in two transactions. Routing cost rose from 2125.9 to 2148.8, which is the intended priority.
- The trial widths were chosen for testing. They are not electrical recommendations.

**Differential pair rule, also added later**

Both pairs on KRT's LVDS sample board started with no traces:

| Trial rule | `/CLK` | `/DATA` |
| --- | --- | --- |
| 0.2 mm wide, 0.25 mm gap, 1 mm skew, 4 mm uncoupled | Passed: 1.8 mm uncoupled, 0.69 mm skew | Passed: 1.4 mm uncoupled, 0.09 mm skew |
| Same, with 0.05 mm skew | Passed: KRT matched it to 0.00 mm | Rejected: 0.09 mm skew |
| Same, with 1 mm uncoupled | Rejected | Rejected |
| 0.2 mm gap on a board with 0.25 mm clearance | Rejected: KRT used 0.25 mm | Rejected: KRT used 0.25 mm |

- The two `vl53l9cx` pairs, as drawn, are 0.24 mm wide with a 0.21 mm gap, 3.1 mm uncoupled and 0.75 mm skew. The project's net class says 0.2 mm and 0.25 mm, so the Manager should confirm which is intended.

---

## 8. Milestone 2 Results So Far (2026-12-17)

**Models:** `mimo-v2.6:9b`, `gemma4:12b-it-qat` and `bonsai-2:27b`, through Ollama 0.40.22 with a 16k context, text only, thinking off. All three make valid tool calls and fit on the GPU (7.7 to 9.0 GB), though the Mac swaps heavily.

**Tasks:** four local tasks on development boards. `place-charger` gets 10 minutes, the others 5. One run each, so small differences mean nothing. Baselines ran three at a time, models one at a time.

Open connections left, then routing cost of the block as a percentage of the designer's. Costs only compare between boards with the same open connections.

| Task (open at start) | Scripted | Mover | Random | MiMo | Gemma | Bonsai |
| --- | --- | --- | --- | --- | --- | --- |
| `place-charger` (22) | 9 | 10 | 9 | 17 | **7** | 22 |
| `place-interface` (23) | **3**, 155% | 8 | 3, 182% | 23 | 19 | 23 |
| `place-camera` (13) | 0, 169% | **0, 104%** | 0, 199% | 7 | 7 | 7 |
| `camera-i2c` (9), routing only | 2, 65% | 2, 65% | 2, 120% | 2, 65% | 2, 65% | 2, 65% |

No run added DRC errors or rule violations.

**Findings**

- **No model beats the baselines overall.** Gemma is the best of the three: it has the only win over a baseline, on `place-charger`, from a single run.
- **The models ran out of time before routing.** Each placement takes about 8 to 30 s and each net about 8 to 10 s, one call at a time. Model time was about a fifth of the run for MiMo, a third for Gemma and half for Bonsai. Bonsai placed all ten `place-interface` parts and never routed a net.
- **Order matters on a whole block.** Gemma placed all 12 charger parts and then routed. Mover routed each part as it went, and those tracks and the width rules blocked many later parts.
- **MiMo got stuck on one part.** On `place-interface` it tried the same part at several angles 20 times, although the `+1V8` width rule rejected every one.
- **Placement helps when it is finished.** On `place-camera`, Mover's routes cost 70.5 against 114.2 for Scripted, which never moves a part.

- **`camera-i2c` was dropped:** all six policies ended with two open connections. `tof-sensor` (routing only, 8 nets) replaced it, and was itself replaced by `camera-control` after Neon's second review.

These runs used the old loop, without stages or pictures.

### Picture check

Three routed blocks, one picture each, no lists. Each model named the net with the worst route out of 7 or 8, which guessing gets right about once in 8. The true answer is the largest `excess_mm`. Review times are for the first call of a transaction on `place-interface`, two boards each; later calls take 2 to 6 s.

| | MiMo | Gemma | Bonsai |
| --- | --- | --- | --- |
| Worst route named correctly | 0 of 3 | 1 of 3 | 1 of 3 |
| First review call, text only | 18 to 19 s | 32 s | 78 s |
| First review call, with picture | 47 and 187 s | 36 to 37 s | 190 s, nothing edited (one board) |

- No model reliably finds the worst route from the picture alone, so the exact lists stay essential.
- KRT draws every highlighted track in one colour, which hid layer changes. `render.py` now uses one colour per layer.
- MiMo and Bonsai kept asking for pictures after the limit. The refusal now tells them to make an edit. Neither has been rerun since.

### First run of the staged loop (since replaced)

Gemma with pictures on `place-camera`, one run of 5 minutes: 0 open connections (7 with the old loop). The first two stages took 121 s, and one review transaction then cut the score's routing cost from 329.1 to 299.9. That is about 101 for the block, against 70.5 for Mover and 114.2 for Scripted.

### Rework after Neon's review

**Faster edits.** On crowded boards a move took 25 to 45 s and often failed. It now takes 5 to 12 s without routing. Seven nets route in 14 s together against 46 s one by one.

**Starting boards** (`scripts/m2_tasks.py`). Blocks are ripped up, their parts moved, and everything routed once. `far`: parts pushed 2.5 mm or more away. `near`: parts placed by Mover's rule, so that rule has little left to gain.

| Board | Open | DRC errors | Block cost, % of designer's |
| --- | --- | --- | --- |
| `camera-far` | 0 | 8 (all in the original) | 193% |
| `interface-far` | 1 | 0 | 153% (incomplete) |
| `interface-near` | 4 | 0 | 194% (incomplete) |
| `charger-near` | 1 | 0 | 138% (incomplete) |
| `camera-control`, starts with the designer's placement | 0 | 8 (all in the original) | 101% |

Every net of a task now has a width decision: a rule, or a place in `no_width_rule`, which leaves it to KiCad's minimum. Three limits taken from the designer's layout were loosened because they were artificial: the `+1V8` width, necks narrower than the pin they enter, and the size of the allowed area.

**Focused picture, Gemma** (`scripts/m2_vision.py`, 20 questions each, development boards):

| Question | Picture | Text | Both | Guessing |
| --- | --- | --- | --- | --- |
| Which net crosses the direct line? | 18, 18 | | | 33% |
| Where is this part, within 1 mm? | 17, 15 | | | about 3% |
| Which side of this part is free? | 10, 8 | 6, 6 | 10, 9 | 25% |

The two numbers are before and after the part's tag moved from above the part to its corner. Neon suspected the tag hid the free space above, but Gemma still hardly ever answers "up", so that wasn't the cause. The first two questions pass clearly. The free-side question fails the bar of 10 set beforehand, so Gemma can find things in a picture but can't reliably judge free space from it. The comparison of Gemma with and without pictures decides whether they stay.

**Short run of the new loop:** Gemma on `interface-near`, 5 minutes: 4 open connections down to 2, in 3 transactions and 9 edits. The first call takes 28 s, the first call of later transactions 17 to 18 s, and the rest about 4 s. Rerouting the 14-pad `+1V8` net after every move takes most of the time.

### Fixes after Neon's second review

- **Errors in `charger-near`:** all 8 came from KRT's leftover wide pieces (§1.2), not from a missing DRC. The builder now also rips up any net that still collides, so a start never adds errors.
- **Blocked reroutes:** on `tof-sensor`, every attempt at `/MISO_1V8` was refused because KRT's retry also changed `+3V3`. The new switch stops that. KRT still can't route the net in any order tried, so the board can't separate policies and was dropped.
- **Replacement:** on `fpga-adc`, no edit of Scripted helped in 5 minutes. On `camera-control` it went from 267.1 to 257.7.
- **Focus:** the net drawn and described is now the worst one that wasn't routed in the last transaction. Before, a net that had been tried once was pushed to the back for the rest of the run.
- **Scripted and Mover:** open nets get all three methods first, and are only retried when something other than length improves.
- **Finding a free spot:** it now respects the board edge, the allowed area, through-hole pads and round courtyards. An extra 0.15 mm gap to other pads is gone.
- **Equal edits:** a policy that ran out of ideas no longer sets the number of edits, and the table shows how many edits were really counted.

**Short check on `charger-near`, 5 minutes:** Scripted went from 940.2 to 930.6. Gemma tried 10 edits and found no improvement. The one open connection, a ground pour cut in two, stayed open for both. This is one run each, not a result.

### First comparison (2026-12-17)

Five boards, 5 minutes each, up to 3 edits per transaction, **one run per policy**. Small differences are therefore not results. The three baselines ran side by side and Gemma ran alone, which if anything favours Gemma at equal time.

Best score at equal time, as open connections / signal cost (camera boards keep their 8 original errors, all others have none):

| Board | Start | Scripted | Mover | Random | Gemma, text | Gemma, pictures |
|---|---|---|---|---|---|---|
| camera-control | 0 / 267.1 | **0 / 257.7** | 0 / 259.7 | 0 / 259.3 | 0 / 266.8 | 0 / 261.0 |
| camera-far | 0 / 329.5 | 0 / 313.1 | **0 / 270.8** | 0 / 297.8 | 0 / 294.7 | 0 / 294.7 |
| charger-near | 1 / 940.2 | **1 / 930.6** | 1 / 937.5 | 1 / 939.5 | 1 / 940.2 | 1 / 940.2 |
| interface-far | 1 / 1154.8 | 1 / 1154.3 | 1 / 1144.2 | **1 / 1143.1** | 1 / 1154.7 | 1 / 1154.7 |
| interface-near | 4 / 1201.2 | 2 / 1221.1 | 2 / 1237.5 | **2 / 1177.4** | 2 / 1179.3 | 4 / 1162.7 |
| Sum of ranks, equal time (lower is better) | | 13 | 12 | 11 | 18.5 | 20.5 |
| Sum of ranks, equal edits | | 14.5 | 11 | 16.5 | 15 | 18 |

- **Gemma does not beat the baselines.** At equal time both versions rank below all three, including Random. At equal edits, text-only Gemma is level with Scripted and Random.
- **The baselines can't be separated** at equal time (11 to 13).
- **Pictures did not help.** Pictures won one board, text won one, three were ties. Pictures also cost more model time (7.9 s per edit against 6.4 s).
- **Time:** the model took 26% (text) and 35% (pictures) of the run. Most of the rest is routing and DRC, so a faster model alone would not close the gap.

What the logs show:

- **Wasted edits:** 27 of 66 (text) and 25 of 69 (pictures) were refused or changed nothing. 15 and 12 of those repeated an earlier call exactly. On `camera-far`, text-only Gemma spent its last five transactions on reroutes that changed nothing.
- **A gap in the loop lets this happen:** a useless edit is only remembered if it was alone in its transaction. Gemma used all 3 edits in 20 of its 25 (text) and 20 of 27 (pictures) transactions, so its no-change reroutes were run again.
- **Options hardly used:** 27 of 34 reroutes (text) were plain. Scripted's and Mover's gains on the camera boards came largely from `via_cost: 30`.
- **Large transactions:** with three edits scored together, a good edit can be hidden by a bad one. Mover submits after each edit.
- **Forbidden nets:** pictures-Gemma asked 7 times to reroute a net outside its scope, usually `+1V8`.

### Gemma rerun after three fixes (2026-12-17)

1. **Repeats:** the loop remembers every edit that changed nothing, also when it shared a transaction with others.
2. **Scoring:** Gemma's transaction is submitted as soon as an edit changes the board. Moves with `route=false` wait for the next edit that routes.
3. **Hint:** when a reroute changes nothing, the reply says to try `via_cost` 30 or move a part. The prompt says the same.

Only Gemma was rerun, one run per board. The baselines are the ones from the first comparison.

| Board | Best baseline | Gemma, text: before → after | Gemma, pictures: before → after |
|---|---|---|---|
| camera-control | **0 / 257.7** (Scripted) | 0 / 266.8 → 0 / 267.1 | 0 / 261.0 → 0 / 260.4 |
| camera-far | **0 / 270.8** (Mover) | 0 / 294.7 → 0 / 294.7 | 0 / 294.7 → 0 / 273.7 |
| charger-near | 1 / 930.6 (Scripted) | 1 / 940.2 → **1 / 916.5** | 1 / 940.2 → **1 / 916.5** |
| interface-far | 1 / 1143.1 (Random) | 1 / 1154.7 → **1 / 1136.5** | 1 / 1154.7 → 1 / 1136.8 |
| interface-near | **2 / 1177.4** (Random) | 2 / 1179.3 → 2 / 1185.3 | 4 / 1162.7 → 3 / 1121.0 |

Sum of ranks among the three baselines and the two new Gemma runs, lower is better:

| | Scripted | Mover | Random | Gemma, text | Gemma, pictures |
|---|---|---|---|---|---|
| Equal time | 17 | 16 | 15 | 12.5 | 14.5 |
| Equal edits | 16.5 | 15 | 17.5 | 13.5 | 12.5 |

- **Gemma went from last to level or slightly ahead.** It beat every baseline on `charger-near` and `interface-far`; a baseline was best on the other three.
- **This is not proof yet:** the gaps between the rank sums are small, there is one run each, the fixes came from watching these same five boards, and the baselines ran side by side while Gemma ran alone.
- **Wasted edits** fell from 27 of 66 to 7 of 64 (text) and from 25 of 69 to 11 of 72 (pictures). The number of edits stayed about the same.
- **Pictures:** still undecided. Pictures won two boards, text won two, one was a tie.
- **What still goes wrong:** 5 of 35 (text) and 7 of 38 (pictures) transactions ended on a part moved with `route=false`, so a half-routed board was scored. None of them became the best. Four were on `interface-near` with pictures, where it spent most of the run with 13 to 17 open connections.

### Repeat runs (2026-12-17)

**Fix first:** if a transaction ends by submit or by running out of edits, the loop now routes the nets that `route=false` moves left without tracks (`finish_moves`). It ran 35 times in these runs, and 15 of those transactions became the new best. Before the fix it was 0 of 12.

Random and both Gemma versions ran on all five boards with two new seeds, strictly one at a time. Scripted and Mover were not repeated; their numbers come from the first comparison, when the baselines ran side by side, so they may be slightly low.

Best score after 5 minutes, seed 1 and seed 2:

| Board | Scripted | Mover | Random | Gemma, text | Gemma, pictures |
|---|---|---|---|---|---|
| camera-control | **0 / 257.7** | 0 / 259.7 | 0 / 266.1, 0 / 259.7 | 0 / 267.1, 0 / 267.1 | 0 / 260.4, 0 / 260.4 |
| camera-far | 0 / 313.1 | **0 / 270.8** | 0 / 286.8, 0 / 314.9 | 0 / 273.7, 0 / 273.7 | 0 / 294.7, 0 / 274.3 |
| charger-near | 1 / 930.6 | 1 / 937.5 | 1 / 921.3, 0 / 932.8 | 1 / 916.5, 1 / 916.5 | 1 / 940.2, 1 / 940.2 |
| interface-far | 1 / 1154.3 | 1 / 1144.2 | 1 / 1144.5, 1 / 1153.9 | 1 / 1154.5, 1 / 1131.2 | 1 / 1154.1, 1 / 1136.9 |
| interface-near | 2 / 1221.1 | 2 / 1237.5 | 1 / 1168.8, 2 / 1213.8 | 3 / 1201.1, 0 / 1188.1 | 3 / 1176.2, 1 / 1217.8 |

Every Gemma run against every Random run on the same board (20 pairs from two seeds each, so the pairs are not independent):

| | Equal time | Equal edits |
|---|---|---|
| Gemma, text against Random | 10 won, 10 lost | 15 won, 5 lost |
| Gemma, pictures against Random | 8 won, 12 lost | 13 won, 5 lost, 2 tied |
| Gemma, pictures against text | 8 won, 12 lost | 8 won, 11 lost, 1 tied |

- **Gemma has no lead at equal time.** Text is level with Random, pictures are slightly behind it. Against Mover's single run, text won 4 and lost 6, pictures won 2 and lost 8. The small lead of the earlier rerun was luck or tuning.
- **Its choices are better than random ones.** At equal edits both versions clearly beat Random. Text is about level with Mover (6 won, 4 lost).
- **Speed cancels that out.** Gemma made 68 to 75 edits per five boards, Random 136. The model itself took 31% (text) and 39% (pictures) of the time; Gemma's edits are also larger and take longer to route.
- **Pictures don't pay off** with this model and prompt: they are no better at equal edits and cost about 25% more model time.
- **Luck is large:** on `interface-near`, Gemma with text closed all 4 open connections with one seed and only 1 with the other. On `charger-near`, one Random run was the only one ever to close the last open connection.

### Gemma rerun after the problem-text fixes (2026-12-17)

**What changed before the run:**

1. **Every open connection is listed**, wherever it is on the board (up to 40). Before, the list left out split pours whose corner lay outside the edit area and stopped after 8 entries, so in 14 of 125 scored Gemma transactions of the repeat runs the board had open connections and none was shown.
2. **Split pours name the layer and place** of the cut-off piece, found in the filled copper. This needs a second DRC, about 2 to 4 s per scoring of such a board.
3. **DRC errors that were there from the start** are only counted. New ones are listed.
4. **Prompt:** `via_cost` 30 is enough, when to use `place_at`, what to do about a split pour. Nets that may not be rerouted are marked `(locked)`.

Gemma ran again on the five boards with the same two seeds. Random is the one from the repeat runs; Scripted and Mover are the old single runs. Best score after 5 minutes (open connections / cost), seed 1 and seed 2:

| Board | Random | Text, before | Text, now | Pictures, before | Pictures, now |
|---|---|---|---|---|---|
| camera-control | 0 / 266.1, 0 / 259.7 | 0 / 267.1, 0 / 267.1 | 0 / 267.1, 0 / 267.1 | 0 / 260.4, 0 / 260.4 | 0 / 260.4, 0 / 260.4 |
| camera-far | 0 / 286.8, 0 / 314.9 | 0 / 273.7, 0 / 273.7 | 0 / 281.0, 0 / 273.7 | 0 / 294.7, 0 / 274.3 | 0 / 288.0, 0 / 288.0 |
| charger-near | 1 / 921.3, 0 / 932.8 | 1 / 916.5, 1 / 916.5 | 1 / 916.5, 1 / 916.5 | 1 / 940.2, 1 / 940.2 | 1 / 916.5, 1 / 916.5 |
| interface-far | 1 / 1144.5, 1 / 1153.9 | 1 / 1154.5, 1 / 1131.2 | 1 / 1136.5, 1 / 1136.9 | 1 / 1154.1, 1 / 1136.9 | 1 / 1136.9, 1 / 1136.5 |
| interface-near | 1 / 1168.8, 2 / 1213.8 | 3 / 1201.1, 0 / 1188.1 | 3 / 1192.1, 1 / 1188.5 | 3 / 1176.2, 1 / 1217.8 | 2 / 1195.7, 1 / 1188.5 |

Every pair of runs on the same board (won-lost-tied). The equal-edit limits are the smallest number of edits any run compared here made on that board, so they differ slightly from the earlier table:

| | Equal time | Equal edits |
|---|---|---|
| Text now against Random | 11-9-0 | 15-5-0 |
| Pictures now against Random | 12-8-0 | 18-2-0 |
| Pictures now against text now | 7-6-7 | 11-3-6 |
| Text now against text before | 4-6-10 | 7-4-9 |
| Pictures now against pictures before | 12-3-5 | 13-2-5 |
| Text now against Mover (10 pairs) | 5-5-0 | 6-4-0 |
| Pictures now against Mover (10 pairs) | 6-4-0 | 6-4-0 |

- **The text is right now, but Gemma hardly uses it.** In all 89 scored transactions that left something open, every open connection was listed. Of 27 further tries on a board with a split pour, 8 joined the pour again and only 1 of those became the best board. No edit used `layer_costs` to keep a track off the layer of the split pour.
- **Text did not get better.** Pictures did, most clearly on `charger-near`, where they now find the same board as text. With two seeds this may partly be luck.
- **Pictures are no longer behind text**, so the earlier "pictures don't pay off" does not hold for this prompt.
- **At equal time Gemma is still about level with Random and Mover.** At equal edits its choices are clearly better than random ones.
- **The inductor on `charger-near` stays disconnected** in all four runs. Gemma is shown that `/SW` is open and that `/SNS`, which it may reroute, is in the way. It then rerouted `/SW` alone or moved parts, never `/SW` with `/SNS`. Our own hint after a reroute without effect says "Try via_cost 30, or move a part" and does not mention the nets in the way.
- **`place_at`** was used once in 266 edits and was rejected. **`via_cost`:** text used 30 in most cases; pictures still used 99, which does no harm.
- **The two seeds are not independent:** on `charger-near` the first 4 to 5 edits are the same for both seeds.

### Hybrid test: Mover, then Gemma or Random (2026-12-17)

**Setup:** Mover's best board after 2 minutes, taken from its old runs, was the start for 3 more minutes of Random, Gemma with text or Gemma with pictures (two seeds, five boards). Before the run, the hint after a reroute without effect was changed to name the nets in the way that may be rerouted. Mover's own column is its old run, left alone to the end.

| Board | Start | Random | Text | Pictures | Mover alone |
|---|---|---|---|---|---|
| camera-control | 0 / 259.7 | 0 / 258.7, 0 / 259.7 | 0 / 259.4, 0 / 259.5 | 0 / 259.7, 0 / 259.7 | 0 / 259.7 |
| camera-far | 0 / 285.0 | 0 / 284.7, 0 / 284.6 | 0 / 285.0, 0 / 284.3 | 0 / 284.3, 0 / 285.0 | **0 / 270.8** |
| charger-near | 1 / 939.3 | 1 / 921.3, 1 / 938.5 | 1 / 939.3, 1 / 923.7 | 1 / 939.3, 1 / 939.3 | 1 / 937.5 |
| interface-far | 1 / 1144.2 | 1 / 1144.2, 1 / 1143.7 | 1 / 1120.4, 1 / 1126.4 | 1 / 1136.8, 1 / 1136.5 | 1 / 1144.2 |
| interface-near | 2 / 1237.5 | 2 / 1237.2, 2 / 1237.1 | 2 / 1237.5, 2 / 1237.5 | 2 / 1237.5, 1 / 1230.3 | 2 / 1237.5 |

| won-lost-tied | Equal time | Equal edits |
|---|---|---|
| Text against Random | 9-11-0 | 9-10-1 |
| Pictures against Random | 8-10-2 | 8-10-2 |
| Pictures against text | 3-11-6 | 3-9-8 |
| Random against Mover alone (10 pairs) | 5-3-2 | |
| Text against Mover alone (10 pairs) | 5-3-2 | |
| Pictures against Mover alone (10 pairs) | 3-4-3 | |

- **After Mover, Gemma is no better than Random**, not even at equal edits. A likely reason is that its lead at equal edits in the full runs came from the obvious first moves, which Mover also makes, without a model.
- **Gemma was better on one board:** on `interface-far` all four Gemma runs beat both Random runs, text by about 20 mm, by rerouting four nets together.
- **The hint was followed once** in the 10 cases where a reroute changed nothing: `/SW` was then rerouted with `/PMID` and `/SNS`. That gave a new best board, but `/SW` stayed open.
- **The harness accepts moves that destroy a net.** A move lifts the tracks of the part's nets first. If the router then fails, the net can be left without any track and the move still counts as done. On `interface-near` the first move of three of the four Gemma runs removed all 44.6 mm of `+1V8` (2 to 13 open connections). On `charger-near` three of the four runs moved parts with `route=false`, the closing reroute was rejected, and the board was kept with 7 open. Those six runs never beat their starting board. Random's moves lost a whole net 2 times in 34, but Random did not stay stuck in this test.

**Why the hybrid was unfair on `interface-near`** (checked in a side session): every best board starts with one transaction that moves `R18`, `R16` and `R15` next to `U5` with `route=false`, then reroutes their four nets together. Mover had already put `R15` where it blocks that move, and moving the parts one at a time cannot get it out of the way. Replayed from Mover's board, the same transaction gave 3 open instead of 1.

### Tool changes after the hybrid test (2026-12-17)

1. **No more wiped-out nets.** A move or reroute that leaves a routed net with no track at all is refused. The exception is a net with under 2 mm of track, which is a dead stub of an open connection. A transaction whose closing reroute after `route=false` moves fails, or leaves a net without tracks, is undone (verdict `finish_failed`).
2. **`place_group`** moves 2 to 4 parts as one edit, each to a pad or to x and y. All their tracks are lifted first. A part that has not moved yet is left out of the search for the others' free spots, so parts can swap places. KRT's placement script has no way to park parts, so each part is placed exactly on its chosen spot, and one DRC at the end checks the whole group. Random uses it in 5% of its edits; the prompt gives Gemma a one-line example.
3. **Signal pad in, rail pad out.** `place_near` now turns a part by the distance to its signal connections only. A pad on a shared rail (more than 4 pads) faces away from the target part. Before, the rail pad was pulled toward the nearest pad of the rail, which could be on the target chip itself.
4. **`avoid_layer`** on `reroute_net(s)` is a flat layer name, turned into a layer cost of 10.
5. **Shared rails are routed last** in one routing call, after the short signal nets. Before, the widest nets went first.
6. **Rerouting nearby nets with a move** is built but turned off (see below).

Replays through the real loop, with the moves that made the best boards so far (open / cost):

| Board, start | Edit | Result |
|---|---|---|
| interface-near, original (4 / 1201.2) | three `route=false` moves, then one reroute | 1 / 1191.3 |
| interface-near, original | the same three as one `place_group` | 1 / 1206.9 |
| interface-near, Mover's 2-minute board (2 / 1237.5) | three `route=false` moves, then one reroute | 3 / 1254.6 |
| interface-near, Mover's board | the same three as one `place_group` | **1 / 1239.7** |
| interface-near, Mover's board | `place_near R16` alone | refused (it wiped out `+1V8` in the hybrid) |
| interface-far, Mover's board (1 / 1144.2) | reroute of 4 nets, the hybrid's best edit | 1 / 1126.4 (the same) |
| camera-far, original (0 / 329.5) | first transaction of the best run | 0 / 294.7 (the same) |
| charger-near, original / Mover's board | move `R5`, reroute `/SW` with `/SNS` | 1 / 932.8 / 1 / 932.4 |

- **The group move gets out of Mover's trap** on `interface-near`: 1 open connection instead of 3. The open that is left is the same `GND` pad as on the best boards so far.
- **Mover blocks nothing on the other boards.** On `camera-control` its 2-minute board already equals the best one found. On `interface-far` and `charger-near` the best edits work as well from its board as from the original.
- **Rerouting nearby nets did not pay.** With up to 3 nets near the moved parts rerouted too, the router left something open in all four group moves on `interface-near`, so the move had to be routed a second time without them (about 125 s instead of 40 s). On `camera-far` it made one group move 9 mm worse; elsewhere it changed nothing. It is turned off.
- **Rails last** gave 1 open where rails first gave 2 open, or a refusal, in the two group moves on `interface-near`, and the same result in four other replays.
- These replays only show that the tools can make these edits. They say nothing about whether a policy finds them.

### First run with the new tools (2026-12-17)

One seed, three boards, 5 minutes each: Gemma with pictures or Random for 3.5 minutes, then Scripted for 1.5 minutes from its best board, and Mover alone for 5 minutes. Best score (open / cost) after the first stage and at the end:

| Board, start | Gemma | Gemma, then Scripted | Random | Random, then Scripted | Mover alone |
|---|---|---|---|---|---|
| interface-near, 4 / 1201.2 | 4 / 1201.2 | 2 / 1222.1 | 4 / 1178.5 | 3 / 1173.0 | **1 / 1132.6** |
| interface-far, 1 / 1154.8 | 1 / 1152.4 | **1 / 1126.5** | 1 / 1144.0 | 1 / 1136.8 | 1 / 1147.3 |
| charger-near, 1 / 940.2 | 1 / 926.7 | **1 / 925.2** | 1 / 939.7 | 1 / 930.7 | 1 / 937.5 |

- **Gemma, then Scripted won two boards out of three**, against both Random, then Scripted, and Mover. With one seed this is a hint, not a result.
- **Mover gained most from the new tools:** on `interface-near` it ended at 1 / 1132.6, against 2 / 1237.5 in its old run with the same moves in the same order. The changes that can explain this are the new turn rule in `place_near` and routing shared rails last. That is the lowest cost on this board so far, with one open connection; the only board with none is 0 / 1188.1.
- **Gemma used the new tools at once,** but they did not always work for it:
  - On `interface-near` its first edit was `place_group` with `R15`, `R16` and `R18`, the move behind the best boards, but it ended at 4 open instead of 1. The cause is the order: Gemma named `R15` first, and `R15` then takes the spot `R18` needs. Replayed in the order `R18`, `R16`, `R15`, the same call gives 1 / 1206.9. `place_group` must not depend on the order it is given.
  - Its second group, four capacitors on `GND`, was refused because the router removed `GND` copper elsewhere, as was a single move of `C15`. Its two transactions there took 100 s and 160 s, so it got only two.
  - On `charger-near` it followed the new hint: after `/SW` alone changed nothing, it rerouted `/SW` with `/PMID` and `/SNS` and made the best board of its stage.
- **On `interface-far` Scripted did the work** after Gemma (1152.4 to 1126.5).

**Fix:** `place_group` with routing now places the parts in the given order and in the reverse order, and keeps the board that leaves fewer nets open, then the one with less track and fewer vias; the result names the order used. Gemma's call from the run above, replayed: from the original board it now gives 1 / 1206.9 (reverse order, before 4 / 1234.8); from Mover's 2-minute board 1 / 1224.9 (given order). The extra routing pass made the edit take 61 s instead of about 40 s. With `route=false` only the given order is used, because nothing is routed to compare. Two orders out of up to 24 is a shortcut.

**Replaced by a search in Python**, which routes only once. On the lifted board, each part's nearest free spots are found once. Every order is then tried by checking those spots against the parts placed before it, depth first with a bound. The order kept is the one whose parts land nearest to where they were asked; a part with no spot counts as 100 mm. This also works with `route=false`. `place_group` now takes up to 6 parts, because Gemma had tried all 5 pull-ups at once. On `interface-near` the search takes 0.4 s for 3 parts, 0.65 s for 5 and 1.4 s for 6. Replays from the original board: Gemma's `R15`, `R16`, `R18` again gives 1 / 1206.9, in 47 s instead of 76 s for the whole transaction; the 5 pull-ups together give 1 / 1173.8.

**Why `GND` capacitor moves were refused.** After a move, a part's `GND` pad that no longer touches the pour was rejoined by asking KRT to route the whole `GND` net. KRT then reworks `GND` across the board. On Gemma's board in the run above, moving `C15` made it add 113 `GND` items, some far outside `allowed_bbox`, and remove 5 existing `GND` tracks (`C15` itself and the placing step removed nothing). The check on zone copper rightly refused that, so the whole move was lost; this routing is also why the 4-capacitor group took 135 s. Removing stitching vias would not help.

**Fix:** an open zone pad of a moved part is first joined in Python, with a straight track on the pad's layer to copper of its net within 3 mm, or else to one new through via beside the pad, offered only where the outline of a pour of that net lies on another layer; one DRC confirms it. This works for any pour net and any number of layers (blind and buried vias are left out), and the track is at least the net class's width, because the score leaves pour nets out and would not see a thin neck. Only if that finds no way, KRT routes the net, and its work is kept only if it removes no zone copper. New items it puts outside `allowed_bbox` are dropped, and a DRC checks that the pad is still joined. Otherwise the pad stays open and the move is kept, with the net in `maybe_open`, instead of being refused. Replays on `interface-near`: on Gemma's board both refused moves (`C15`, and `C14`/`C15`/`C17`/`C21`) now go through, with `C15.2` left open (it sits under `U1.12` on the other layer, boxed in by `+1V8` and `LPn` tracks). From the original board, the 3 pull-ups followed by `C15` give **0 / 0 / 0 / 1206.9**, the first board on this task with nothing open: KRT's path to `C15.2` is kept and one via it added at (12.8, 28.2) is dropped.

**Removing bare stitching vias does not help (tested, not adopted).** Inside `allowed_bbox` there are 45, 45 and 40 pour vias with no track on them (`interface-near`, `interface-far`, `charger-near`). Removing them all adds open connections on every board (4 → 5, 1 → 6, 1 → 3): many hold pieces of the pour together. Removing them one at a time and keeping a removal only when the DRC finds no new open leaves 3, 6 and 2 in place (`runs/m2/strip/`). On those boards, one transaction each, against the original:

| Replay | With the vias | Without |
|---|---|---|
| charger-near: reroute `/SW` | 1 / 940.7 | 1 / 940.7 |
| charger-near: reroute `/SW`, `/PMID`, `/SNS` | **1 / 932.1** | 1 / 935.8 |
| interface-far: reroute `SDA/MOSI` (via cost 100) | 1 / 1154.5 | 1 / 1154.5 |
| interface-far: reroute `SDA/MOSI`, `SCL/MCLK` | 1 / 1154.7 | 1 / 1154.7 |
| interface-near: `place_group` of the 3 pull-ups | **1 / 1206.9** | 3 / 1193.1 |
| interface-near: `place_group` of 4 capacitors | 5 / 1216.9 | 4 / 1214.3 |
| Mover, 2 min: charger-near / interface-far / interface-near | 1 / 939.3, 1 / 1154.8, **2 / 1176.4** | 1 / 938.9, 1 / 1154.8, 2 / 1208.5 |

Neither `/SW` nor `SDA/MOSI` is unlocked, and KRT takes as long. So the vias stay, and nothing is put back at the end.

**Review fixes before the next run.** The check that a pad is still open now matches whole part names, so pad 1 of `C1` no longer matches an open pad 1 of `C15`. A tap is refused on any DRC error the board did not already have (except starved thermals), anywhere along the tap, instead of only errors within a via's width of its ends. The KRT fallback has its own fast test. Rerouting nearby nets with a move, switched off since the hybrid replays, is removed. The 3 pull-ups followed by `C15` still give 0 / 0 / 0 / 1206.9.

**Run after the fixes** (same setup as the first run with the new tools: pictures only, three boards, seed 1; `runs/m2/cmp-table-7.txt`). Final scores, with the earlier run in brackets:

| Board | Gemma 3.5 min → Scripted 1.5 min | Random 3.5 min → Scripted 1.5 min | Mover 5 min |
|---|---|---|---|
| interface-near | 1 / 1157.8 (2 / 1222.1) | 2 / 1234.2 (3 / 1173.0) | **1 / 1131.9** (1 / 1132.6) |
| interface-far | **1 / 1126.5** (1 / 1126.5) | 1 / 1136.8 (1 / 1136.8) | 1 / 1147.3 (1 / 1147.3) |
| charger-near | **1 / 925.2** (1 / 925.2) | 1 / 930.7 (1 / 930.7) | 1 / 929.5 (1 / 937.5) |

- No refused edits for Gemma, no DRC errors, no failed finish.
- On `interface-near` Gemma's first edit was one `place_group` of six parts (`R14`, `R15`, `R16`, `R18`, `R19`, `R20`): 4 open to 1 in 38 s. It then moved `C15`, `C14` and `C21` one at a time; the `C14` move left a `GND` pad open (kept, not refused) and was not the best board.
- Gemma's transactions took 35 to 80 s (model 15 to 41 s, edit 16 to 52 s), against 100 to 160 s before.
- `interface-far` and `charger-near` repeat the earlier run's moves and scores, so the changes did not affect them; `/SW` and `SDA/MOSI` are still open everywhere.
- Gemma → Scripted wins 2 of 3 boards again; Mover keeps `interface-near`.

**Not done yet:** the comparison on more seeds and the held-out boards, longer runs, MiMo and Bonsai on the new picture, and thinking.

## 9. Held-out Tasks (2026-12-18)

Dev-board tuning is frozen at `d7fadb3`. The held-out boards were copied to `runs/heldout/` (originals untouched); `RP2350_80QFN_minimal`, a KiCad 7 file, was upgraded with `kicad-cli pcb upgrade` on the copy. Tasks are built by `scripts/m2_tasks.py` like the dev tasks, with one addition: a differential pair in a block gets a `diff_pair` rule taken from the designer's routing (the width and gap used most, the designer's uncoupled length + 2 mm, the designer's skew + 0.1 mm, the gap at least the clearance).

| Task | Board | Parts, nets | Build | Start: open / errors (original) | Block cost, % of designer's | One KRT pass + DRC |
|---|---|---|---|---|---|---|
| `acoustic-buck-near` | 4-layer | 6, 5 | 96 s | 0 / 0 (0) | 158% | 21 s + 4 s |
| `acoustic-buck-far` | 4-layer | 6, 5 | 110 s | 2 / 0 (0), both `GND` islands | 197% | 19 s + 4 s |
| `rp2350-clock-near` | 2-layer | 7, 8 | 310 s | 2 / 2 (2), the USB pair | 158% | 5 s + 3 s |
| `hat-charger-far` | 4-layer | 8, 6 | 253 s | 6 / 0 (0), `PMID` and `TS` open | 95% (incomplete) | 82 s + 9 s |
| `power-gate-far` | 6-layer | 4, 4 | 374 s | 2 / 1 (1), `DT` and `GHC` open | 75% (incomplete) | 113 s + 6 s |

No start adds a DRC error. Left out:

- `hdmi-adapter`: no movable parts, and KRT cannot route any TMDS pair within the designer's 0.12 mm width and 0.15 mm gap, so the start has 8 of 13 nets open and no policy could separate.
- `hat-charger-near`: placing the parts by Mover's rule caused hole-clearance errors, so 4 of 6 nets start open.
- `hat-boost-far`: stopped after 35 minutes, because `R110` had no legal spot 2.5 mm away.
- The first `power` block (bootstrap and GVDD capacitors): the designer locked copper on 79 of the board's 182 nets, including three of the block's, and the tools refuse to rip up locked copper. The block used has only unlocked nets.

On `power` and `hat` one routing pass takes 1.5 to 2 minutes, so each policy gets only a few transactions there.

---

## 10. Layout Quality, Throughput Optimizations, and `q-*` Benchmark (2026-12-18)

After `d7fadb3` and §9, four general layout-quality improvements and four throughput/speed optimizations were implemented on `master` in commit `54d070a` (`42` fast tests passing in `tests/test_fast.py`).

### 10.1 What changed in `54d070a`

**Layout quality improvements:**
- **Outward decoupling-cap orientation & directional `side` (`pcb_agent/tools.py`, `pcb_agent/model.py`, `pcb_agent/view.py`):** `_near()` separates non-rail signal pins (`<= 4` pads) from zone pads so decoupling caps on a shared rail + `GND` orient their `GND` pad away from the target chip. Both `place_near` and `place_group` accept `side="N"|"S"|"E"|"W"` to bias `_free_spots()` onto a chosen side of the target pad.
- **High-via move routing with targeted fallback (`pcb_agent/tools.py`):** `_poses()` routes with `MOVE_VIA_COST = 20` (`--via-cost 200`). If any routed net ends incomplete or lost, it tracks `_last_incomplete` from KRT's `report.json` and retries only that failed subset at default via cost before falling back to a full re-route.
- **Pre-route pour-pad fanout (`pcb_agent/tools.py`):** In `_poses()`, `_tap()` runs immediately after placement (`_hits`) and **before** `_route()` so signal traces do not box decoupling pads in before their `GND` track/via fanout is placed (`placed = s.board.text` is captured after `_tap()` so fallback preserves taps; `_mend()` remains as fallback after routing).
- **Radial landing orientation & 2-signal bridging (`pcb_agent/tools.py`):** For `0`/`1`-signal parts with unconstrained `angle`, `_radial_map()`, `_spot_turn()`, `_free_spots()`, `_order()`, and `_poses()` orient the part per cardinal landing sector relative to the target pad (signal in, rail/zone outward). For `>= 2`-signal bridging parts (`L1`, bootstrap caps, feedback dividers), `_near()` anchors at the midpoint between both signal targets, clamped within `2.5 mm` of the named pad.
- **Via-polish ordering for `Scripted` (`pcb_agent/evaluate.py`, `pcb_agent/policies.py`):** `triage()` adds `"pads": len(b.pads[n])`. `Scripted.act()` still finishes open nets first, then polishes connected nets with vias sorted by `(pads > 4, ideal_mm / max(vias, 1), -vias, net)`, trying blocker co-routing before solo `via_cost=30` on non-rails (`<= 4` pads) and solo `via_cost=30` first on shared rails.
- **Spatial cues & delta state (`pcb_agent/tools.py`, `pcb_agent/loop.py`, `pcb_agent/model.py`):** Added `Tools.corridor_parts()` (movable courtyards/pads within `0.3 mm` of a net's MST corridor) and `Tools.crossings()` (strict 2D segment intersections across movable parts' non-rail signal connections on overlapping copper layers). `Harness.observe()` and `model.state()` expose `movable parts in way`, `Crossing connections (swap parts with place_group)`, and `Far parts (>=2 mm from target)` (top 6). On transaction 2+, `Model` passes `prev_parts` so unchanged parts collapse to `Parts unchanged.` or `Parts moved/changed:` while keeping prior messages untouched for Ollama's KV prefix cache.

**Throughput & inference speedups:**
- **Skip redundant KRT audits (`pcb_agent/krt.py`):** `krt()` passes `--defer-audits` on `py_router/route.py` calls (not `route_diff.py`, which does not support that flag), skipping redundant final re-grade, pad-contact, and keep-out audits (~1.6–2.0 s saved per call).
- **Batched `place_group` placement (`pcb_agent/tools.py`):** `_place_batch()` computes non-overlapping group spots in Python and executes all `set` operations in a single `place_pose.py` call (~1.1 s vs ~1.2 s per part), with `_place_seq()` fallback on rejection.
- **Single-call non-rail + rail routing (`pcb_agent/tools.py`):** `_route()` merges same-`(width, neck)` non-rail and rail nets into one `route.py` call (non-rails ordered before rails with `--ordering original`), avoiding extra subprocess startup.
- **In-process 640 px rendering & compacted text (`pcb_agent/render.py`, `pcb_agent/model.py`, `pcb_agent/tools.py`):** Default render size reduced from `896` to `640` (`render_to_png()`), called in-process from `Model._picture()` instead of spawning a Python subprocess; `PROMPT`, `SCHEMAS`, and `describe_net()` coordinate/blocker text compacted.

### 10.2 Running Ollama with `scripts/ollama_fast.sh`

For Apple Silicon Macs (~18 GB unified memory), `scripts/ollama_fast.sh` sets Flash Attention, `q8_0` KV cache quantization, a 12k context limit, and single-slot serving to eliminate FP16 KV-cache swap thrashing:

- `OLLAMA_FLASH_ATTENTION=1`
- `OLLAMA_KV_CACHE_TYPE=q8_0`
- `OLLAMA_CONTEXT_LENGTH=12288`
- `OLLAMA_NUM_PARALLEL=1`
- `OLLAMA_MAX_LOADED_MODELS=1`
- `OLLAMA_KEEP_ALIVE=30m`

Two ways to run it:

```sh
# Option 1: run Ollama directly in the foreground
./scripts/ollama_fast.sh

# Option 2: persist env vars for Ollama.app via launchctl, then restart Ollama.app
./scripts/ollama_fast.sh --apply-launchctl
```

### 10.3 `q-*` Benchmark vs `p-*` (2026-12-18)

Re-ran the 3 dev boards (`gemma4:12b-it-qat`, images on, `seed=1`, `210 s` Gemma followed by `90 s` Scripted) under `q-gemma-vision` and `q-gemma-vision-scripted` (`runs/m2/cmp-table-8.txt`):

| Board (Start) | Designer block | `p-gemma-vision-scripted` | `q-gemma-vision` | `q-gemma-vision-scripted` | `p-mover` |
|---|---|---|---|---|---|
| `charger-near` (`1 / 940.2`) | `0 / 159.0` (8v) | `1 / 925.2` (129%, incomplete) | **`0 / 878.4`** (100%) | **`0 / 877.1`** (`157.0` = **99%**) | `1 / 929.5` (incomplete) |
| `interface-far` (`1 / 1154.8`) | `0 / 113.4` (6v) | **`1 / 1126.5`** (128%) | `1 / 1154.8` (153%) | `1 / 1131.6` (132%) | `1 / 1147.3` |
| `interface-near` (`4 / 1201.2`) | `0 / 113.4` (6v) | **`1 / 1157.8`** (155%) | `1 / 1193.0` (187%) | `1 / 1193.0` (187%) | **`1 / 1131.9`** (133%) |

- **`charger-near` breakthrough:** Gemma used `place_group` + `side` on `C3`/`C4`/`C6`/`C7` (`tx1` and `tx2`) followed by `place_near("L1", "U1.18", side="W")` (`tx3`) to close `/SW`, then rerouted `/CHG_BAT`, `/SW`, `/CHG_MID` (`tx4`) to reach `0 / 878.4`; Scripted polished to **`0 / 877.1`** (`157.0 mm` block cost = `99%` of designer).
- **KRT & Scripted speed:** On `interface-near`, Gemma's KRT time dropped from `100.5 s` / 4 edits (`25.1 s/edit`) to `45.4 s` / 6 edits (`7.6 s/edit`). On `charger-near`, Gemma's KRT time dropped from `125.7 s` / 4 edits (`31.4 s/edit`) to `75.2 s` / 6 real edits (`12.5 s/edit`), and Scripted throughput rose from `3` transactions (`89.1 s`) to `11` transactions (`66.2 s`).
- **Render & prompt overhead:** Per-image rendering dropped from `0.30–0.37 s` to `0.20–0.26 s`; on 1-request transactions (`interface-near` tx2–tx4), prompt tokens dropped 14%–21% (`6667→5742`, `8812→7136`, `11043→8702`).
- **Single-seed variance on `interface-near` & `interface-far`:** On `interface-near`, Gemma placed 4 parts with `route=false` in `tx1` (leaving `R14` and `R18` out of the group) and hit one `64.0 s` model call in `tx5`. On `interface-far`, Gemma hit `finish_failed` on its `tx2` group move, leaving Scripted to improve from the start board to `1 / 1131.6` (still ahead of `p-mover` and `p-random-scripted`).
