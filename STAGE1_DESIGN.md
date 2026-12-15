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
- **Set `KICAD_RIP_PREEXISTING=0` and `KICAD_FINALIZE_RIP=0`.** Otherwise, KRT may rip up small nets the agent didn't name.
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

Zone nets without a rule get none of these checks.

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
│   └── policies.py     # Scripted, random and model policies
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

- `render_crop(bbox, layers, highlight_nets)`
- `render_schematic(sheet, bbox)`: uses `kicad-cli sch export svg`, then rasterizes the crop
- `query_net_graph(net, radius_mm)`
- `measure_clearance(net_a, net_b)`

**Edits**

- `rip_up_nets(nets)`
- `reroute_net(net, layer_costs, via_cost, waypoints)`
- `move_component(ref, dx, dy, with_cluster=true)`
- `rotate_component(ref, angle, with_cluster=true)`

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
- `rip_up_nets` refuses zone nets. `reroute_net` on a zone net only reconnects its unconnected pads and never rips up existing copper.

**Deferred:** `swap_pins`, because it must update the schematic too, and `rip_up_region`, because ripping up named nets covers the need.

### 3.3 Transaction Loop

1. Start from the current board and show the model a short text summary: score, top suspect areas (filtered to `scope` when set), KiCad's current open connections and errors, relevant intent and recent rejections. Listing the problems matters because a reroute can complete its own net and still cut a GND pour in two.
2. Let the model inspect and edit, up to `max_edits`. Reaching the limit submits automatically.
3. Skip the fast screen for now. `check_drc.py` takes about 2 s and misses clearance errors, while the full DRC takes 3–8 s. Revisit this in Milestone 2.
4. Evaluate with `kicad-cli`, then compute the score.
5. **Better than best:** save it as the new best and reset the stall counter.
6. **Not better:** keep it as the current board and add one to the non-improving count. After `max_non_improving` in a row, revert to the best board.
7. Drop old images from the model's context.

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

Run the agent and both baselines on the held-out boards, with at least three runs each. Everyone starts from the same autorouted board and gets the same wall-clock budget:

- **Baseline A:** the autorouter, keeping its best result within the time budget
- **Baseline B:** the random policy, using the same tools

Stage 1 succeeds when:

1. The agent's median score beats **both** baselines on most held-out boards.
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

If the agent doesn't beat the random policy on time, stop and fix the cause before starting Stage 2.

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

**Recommendation for the exit criteria:** add the scripted policy as a third baseline. It is cheap and did better than random on three of five boards. A model that beats random but not a simple script isn't adding much.
