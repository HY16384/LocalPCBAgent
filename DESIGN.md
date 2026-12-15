# Design Document: Local Neuro-Symbolic PCB Layout Agent

**Status:** v2, revised 2026-12-15 (v1 is in `archive/DESIGN.v1.md`)
**Stage 1 detail:** `STAGE1_DESIGN.md`

## 1. Executive Summary

This document defines a local, iterative critique-and-refactor PCB layout agent. A local model decides what to change on a board. Deterministic tools make the change, check it, and undo it if it doesn't help.

The model never outputs raw copper geometry. Routing, placement legality, constraint checks and scoring are all deterministic.

The project builds on existing open-source placement and routing tools. Its own contribution is four things:

1. **Visual critique:** a local vision-language model (VLM) inspects the board and picks targeted refactors.
2. **Score-gated transactions:** a group of edits is kept or reverted as a unit.
3. **Locked constraints:** electrical rules are enforced in code, not remembered by the model.
4. **Diagnostic escalation:** when rules conflict, the agent reports the conflict and does not invent a trade-off.

**Scope:** the agent refines a board that already has a placement and copper planes. Initial placement and copper plane/pour topology come from the Manager (human or frontier model); the agent refills existing zones and reconnects pads to them rather than creating or reshaping pours.

## 2. System Architecture & Division of Labor

| | Manager (frontier model or human) | Local Layout Agent (local model + harness) |
| --- | --- | --- |
| **Domain** | Electrical engineering, physics, manufacturing | Placement and routing geometry |
| **Inputs** | Datasheets, schematics, BOM, fab rules, thermal budgets | Hybrid Layout Spec, KiCad project, netlist |
| **Responsibilities** | Component selection, schematic intent, impedance rules, resolving escalations | Refining placement and traces within the spec |
| **Outputs** | Hybrid Layout Spec | Routed, verified KiCad project |

### The Hybrid Layout Spec

1. **Hard constraints (JSON):** rules the harness enforces, such as proximity limits, differential pair rules (width, gap and skew), keepouts, net classes and minimum track widths for power nets. Intent that can be measured belongs here too, such as a maximum placement loop area, a maximum net length or a minimum distance between a switching node and a sensor net.
2. **Design intent (text):** one or two sentences per functional block explaining why a region matters. This guides the model but is never used for scoring.
3. **Macro floorplan (optional):** named zones such as Power, MCU and USB/IO.
4. **Edit scope (optional):** explicit lists of editable parts (`allowed_refs`), editable nets (`allowed_nets`) and an optional bounding box (`allowed_bbox`) so the Manager can restrict the agent to a specific functional block (e.g., a buck converter) without touching surrounding components or traces.

If an electrical requirement matters, it must be written as a hard constraint. The score cannot see anything that exists only as text.

## 3. Core Subsystems

### 3.1 Active Perception

- **Programmatic triage** ranks suspect areas after each transaction by detour ratio, via count and congestion (filtered to `scope` when set).
- **On-demand inspection** lets the model request a board crop, a schematic crop, a local net summary or an exact clearance measurement.

**Detour ratio** is routed length divided by an ideal length:

- For two-pin nets, the ideal is octilinear distance: `max(|dx|,|dy|) + (√2 − 1) · min(|dx|,|dy|)`. Manhattan distance is wrong here because a 45° route can be up to 29% shorter than it.
- For nets with three or more pins, the ideal is the length of an octilinear minimum spanning tree over the pads. This is an estimate, so ratios slightly below 1 are possible.
- Nets carried by a copper zone are excluded.

Whether images help a small local model is an open question. Stage 1 tests it by comparing text only against text plus images.

### 3.2 Constraint-Locked Placement

- **Clusters:** decoupling capacitors, crystals and termination resistors are bound to parent IC pins. Moving or rotating the IC moves its cluster.
- **Child moves:** a child part may also move on its own within its proximity limit, so a cluster can't permanently block its IC's escape routes.
- **Locked rules:** net classes and differential pair rules are read-only to the agent. Only the Manager can change them.

### 3.3 Guided Routing

The harness wraps KiCadRoutingTools (MIT-licensed, Rust A\* core) behind a small set of semantic tools: rip up, reroute with layer and via preferences, follow waypoints, and move or rotate a part. A custom router is out of scope unless the wrapped one proves to be the limiting factor.

Nets carried by a copper zone, such as GND, are never ripped up as a whole. When a part moves, the harness removes only the zone-net copper serving that part and reconnects its pads.

Pin swapping is deferred. It changes the netlist, so it must update the schematic and board together.

### 3.4 Transactional Optimization Loop

A single edit often makes a board temporarily worse. Ripping up a net always adds an unrouted connection. The harness therefore judges a **transaction**, not a tool call:

1. **Begin:** snapshot the whole KiCad project, including the board, project settings and custom rules.
2. **Edit:** the model makes a bounded number of edits, such as rip up, move and reroute.
3. **Screen:** a fast local check rejects illegal edits with a structured reason.
4. **Evaluate:** `kicad-cli` runs the authoritative DRC with zones refilled.
5. **Decide:** keep the result if it beats the best board so far. Otherwise, the agent may continue from it for a few transactions before the harness reverts to the best board.

The best board is always preserved, so the final result never scores worse than the starting board.

### 3.5 Board Score

Boards are compared in strict priority order. A lower tier matters only when every tier above it is tied:

1. Unrouted connections
2. DRC errors
3. Hard-constraint violations
4. Signal routing cost in mm: `track length + via_cost_mm × via count`, excluding zone nets so that GND stitching vias aren't penalized

A strict order replaces v1's weighted sum, which could accept a new DRC error in exchange for fewer vias. Detour ratio and congestion are used for triage and are not scored.

## 4. Diagnostic Escalation Protocol

The agent pauses and escalates when it stalls or finds hard constraints that conflict. The report is diagnostic, not prescriptive:

1. **Colliding constraints:** the exact rules in conflict.
2. **Attempted fixes:** what was tried and why each attempt was rejected.
3. **Visual evidence:** board and schematic crops of the area.

The Manager updates the spec and resumes the loop.

## 5. Roadmap

| Stage | Focus | Deliverables |
| --- | --- | --- |
| **1: Agent Harness** | Off-the-shelf local model and existing routing tools | Snapshots, transactions, score, constraints, agent loop, and a comparison against non-model baselines |
| **2: Data Flywheel** | Collecting trajectories from real boards | Board states, crops, tool calls, score changes and escalation resolutions |
| **3: Fine-Tuning** | Model specialization | Supervised or preference tuning on logged trajectories, then RL using the Board Score if the evaluation loop is fast enough |

**Gate between Stages 1 and 2:** the model must beat a random policy that uses the same tools and time budget. If it doesn't, fix the tools, prompts or model choice before collecting data.

**Stage 3 risk:** `kicad-cli` DRC with zone refill took about 3–8 seconds per run on the boards tested. RL needs many evaluations, so it will need a faster check that has been validated against KiCad's DRC.
