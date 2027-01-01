# Specification: Board-Level `DESIGN NOTES` (Read/Write) & Hardened `/poll` Bridge

**Target Repository:** `easyeda-with-gemini`  
**Status:** Draft for Approval  

---

## 1. Problem Statement & Goal

During iterative hardware reviews, engineers routinely establish intentional design context and engineering decisions that cannot be inferred from raw netlist, BOM, or PCB geometry alone:
- **Board-Level Context:** What the PCB is used for, how it is powered, operating environment (e.g., indoor vs. outdoor enclosure, external cable lengths affecting ESD/TVS requirements), and power/quiescent-leakage constraints.
- **Component & Circuit Clarifications:** Approved component substitutions populated on a compatible footprint, intentionally unconnected (`NC`) pins, known external supply current limits, or accepted layout/decoupling trade-offs.

Today, that context lives only in ephemeral chat history and must be re-explained in every new review session—and if a component substitution isn't read *before* BOM/part profiling, the reviewer wastes time checking the wrong part datasheet or raising false mismatches.

**Goal:** Store **one unified board-level `DESIGN NOTES:` block** natively inside the EasyEDA Pro `.epro` schematic file so all board context and component clarifications live in a single visible, human-editable place, and harden the `/poll` bridge to eliminate phantom tab jumps:
1. **Read FIRST on every pull:** Extract the `DESIGN NOTES:` schematic text block across all sheets and render it at the **very top** of the telemetry report (`## 0. Board Design Notes`), *before* Active Component Profile Inventory / BOM & datasheet profiling.
2. **Prompt when board context is missing:** If no `DESIGN NOTES:` block (or no board purpose/power/environment summary) is present, the reviewer skill prompts the user before completing the audit and offers to persist their summary.
3. **Write on demand (with user approval):** Allow the reviewing AI—only after explicit user confirmation—to create, append, replace, or clear the `DESIGN NOTES:` block in EasyEDA Pro without ever covering the circuit.
4. **Eliminate phantom tab jumps & restore focus:** Upgrade the unified `/poll` protocol with unique command IDs, TTL expiration, unconditional timeout cleanup, deduplication, and original-tab restoration after both live pulls and note writes.

---

## 2. Native EasyEDA Pro Storage & Placement Contract

EasyEDA Pro stores standalone text objects natively inside the `.epro` schematic via **`eda.sch_PrimitiveText`**:

- **Canonical Prefix:** `DESIGN NOTES:` (case-insensitive match on read, e.g., `/^\s*DESIGN\s*NOTES?\s*:/i`; canonical `DESIGN NOTES:\n` header on write).
- **One Unified Block for Everything:** Holds both the board summary (purpose, power source, environment, constraints) and any component/circuit notes (e.g., `U1: ...`, `J1: ...`, `C1: ...`) in one visible, double-click-editable block that travels permanently inside the `.epro` file.
- **Safe Non-Overlapping Placement (First-Time Creation):**
  - Before creating a new `DESIGN NOTES:` text primitive on Sheet 1, compute the bounding box (`minX`, `maxX`, `minY`, `maxY`) across all placed schematic components and wires on that sheet.
  - Place the new text block **outside the circuit bounding box** in clear whitespace (aligned at `minX`, offset cleanly outside the circuit margin, line-wrapped at ~90 characters per line) so it **never** overlaps any component, pin, label, or wire.
- **In-Place Updates (Subsequent Writes):**
  - Search all schematic sheets (`eda.dmt_Schematic.getAllSchematicPagesInfo()`) for an existing `DESIGN NOTES:` text primitive.
  - If found—wherever the user moved it (another corner of Sheet 1 or a dedicated `Notes` sheet)—update its text **in place** via `text.toAsync().setState_Content(updatedText); await asyncText.done();` without altering its sheet, coordinates, rotation, font, or color.
- **Never Auto-Save:** Writes preserve EasyEDA Pro's `Ctrl+Z` undo stack and never call document save APIs automatically. Tool responses and `SKILL.md` remind the user to press `Ctrl+S` in EasyEDA Pro once satisfied.
- **Mandatory User Confirmation:** `SKILL.md` forbids calling `set_design_notes` without first displaying the exact proposed note text and receiving explicit user approval.

---

## 3. Architecture & Component Design

### 3.1 EasyEDA Pro Extension (`easyeda-extension/index.js`)

#### A. Read Path (`extractDesignNotes()`)
1. Across schematic sheet(s), call `eda.sch_PrimitiveText.getAll()` and read `t.getState_Content()`.
2. Collect any text primitive matching `/^\s*DESIGN\s*NOTES?\s*:/i` along with its `sheet` name and `primitiveId`.
3. Include `board_design_notes` (canonical combined string, or `""` if none) and `board_design_note_blocks` (`[{ sheet, primitive_id, content }]`) at the root of the `POST /review` JSON payload.
4. Preserve `board_design_notes` in memory across PCB-tab pulls (never overwrite freshly read schematic notes with empty data when pulling from the PCB tab).

#### B. Hardened Unified `/poll` Command Channel
Keep the single 800ms `GET /poll` loop as the **sole** command channel between the local bridge (port `8765`) and EasyEDA Pro. Every actionable command carries a unique `id`:

- **Idle:** `{ "command": "idle" }`
- **Live pull:**
  ```json
  {
    "command": "pull_schematic",
    "id": "pull_uuid"
  }
  ```
- **Write board design notes:**
  ```json
  {
    "command": "set_design_notes",
    "id": "cmd_uuid",
    "notes": "Board summary and component clarifications...",
    "mode": "replace"
  }
  ```
  Supported `mode` values:
  - `"replace"` *(default)*: Replaces the `DESIGN NOTES:` block content with `DESIGN NOTES:\n<wrapped notes>` (if empty, behaves as `"clear"`).
  - `"append"`: Appends `<notes>` on a new line to the existing `DESIGN NOTES:` block (avoiding duplicate exact lines; creates the block if none exists yet).
  - `"clear"`: Deletes the `DESIGN NOTES:` text primitive via `eda.sch_PrimitiveText.delete([primitiveId])` (returns `ok: true` cleanly if already absent).

**Extension Guardrails (Eliminating Phantom Tab Jumps):**
- Track a bounded `Set` of recently handled command IDs (`handledCommandIds`); ignore any `/poll` response whose `id` is already in flight or already handled.
- **Restore Original Active Tab for BOTH `pull_schematic` and `set_design_notes`:**
  - Before switching tabs, record `const origDoc = await eda.dmt_SelectControl.getCurrentDocumentInfo()`.
  - Execute the cross-tab capture or note write.
  - In a `finally` block, restore `origDoc` via `eda.dmt_EditorControl.openDocument(origDoc.uuid)` / `activateDocument(origDoc.tabId)` so EasyEDA Pro always returns to whichever tab (Schematic or PCB) the user was editing.
- Attach `command_id` to `POST /review` so the Python bridge matches and clears the exact pull command immediately—even if the schematic has 0 nets or no PCB yet.
- Guard `isPolling` cleanly in `finally` with a 30-second safety watchdog (replacing the short 5-second watchdog that could re-enter mid-capture).

#### C. Executing `set_design_notes` in EasyEDA Pro
1. Record `origDoc` via `eda.dmt_SelectControl.getCurrentDocumentInfo()`.
2. Iterate all schematic pages (`eda.dmt_Schematic.getAllSchematicPagesInfo()`), opening each page as needed, to locate any existing `DESIGN NOTES:` primitive via `eda.sch_PrimitiveText.getAll()`.
3. Apply `replace`, `append`, or `clear`:
   - **Existing primitive found:** Update in place with `toAsync().setState_Content(...)` + `await asyncText.done()` (or `delete([id])` for `clear`).
   - **No existing primitive (for `replace`/`append`):** Open Sheet 1, compute the bounding box of all components (`sch_PrimitiveComponent.getAll()`) and wires (`sch_PrimitiveWire.getAll()`), place outside the bounding box in clear margin via `eda.sch_PrimitiveText.create(safeX, safeY, formattedContent, 0, null, null, null, false, false, false)`, and verify creation by re-fetching via `eda.sch_PrimitiveText.get(id)`.
4. Restore `origDoc` in `finally`.
5. `POST /command_result` with `{ id, ok, mode, sheet, design_notes, created, error }` and re-arm `startMcpPullBridge()`.

> **Packaging Constraint:** Always build `easyeda-extension/easyeda-with-gemini.zip` and `.eext` using Python's `zipfile` with POSIX forward slashes (`dist/index.js`, `images/logo.png`, `extension.json`, `index.js`) and bump `extension.json` version.

---

### 3.2 Python Bridge, Data Model & MCP Server (`src/easyeda/`)

#### A. Data Model & Parser (`models.py`, `parser.py`)
- Add `board_design_notes: str = ""` to `SchematicGraph` in `src/easyeda/models.py`.
- Populate `graph.board_design_notes` in `parse_schematic_json()` and preserve it across `_merge_with_previous_payload()` in `src/easyeda/server.py`.

#### B. Bridge HTTP Endpoints (`src/easyeda/server.py`, Port `8765`)
- **Unified Pending Command State with IDs & TTL:**
  - Every queued pull or write command stores `{ "id": uuid, "command": ..., "deadline": time.monotonic() + timeout, ... }` alongside a `threading.Event` and result store.
  - **Unconditional `finally:` Cleanup:** `_wait_for_in_process_pull()` and `_wait_for_command()` *always* remove their command entry in a `finally:` block on completion or timeout—making it impossible for `_PULL_REQUESTED` to ever stay stuck `True` when idle.
  - **`GET /poll`:** Evicts expired entries (`time.monotonic() > deadline`) first, then returns a pending `set_design_notes` command, else a pending `pull_schematic` command, else `{ "command": "idle" }`.
- **`POST /review`:** Matches `command_id` (or active pull) and immediately clears the pull & signals completion (still ignoring legacy `v1.2` payloads lacking `bridge_diag` when `nets`/`pcb_components` are empty).
- **`POST /command_result`:** Stores the execution result for `id`, clears the queued command, patches `board_design_notes` in `_CACHE_PAYLOAD_FILE` and `_LAST_LIVE_GRAPH`, and signals the waiting event.
- **`POST /trigger_command`:** Allows cross-process CLI/MCP calls (when another process owns port `8765`) to enqueue a `set_design_notes` command on the running live receiver daemon and block until ACK or timeout—mirroring `/trigger_pull`.

#### C. MCP Tools & Python API (`src/easyeda/server.py`, `src/easyeda/__init__.py`)
Expose two MCP tools (and matching Python exports):
1. **`get_design_notes() -> dict`**
   - Reads the latest live telemetry payload and returns `{ "project_name": "...", "design_notes": "..." }` (empty string if none recorded).
2. **`set_design_notes(notes: str, mode: str = "replace", timeout_seconds: float = 15.0) -> dict`**
   - Validates `mode` in `{"replace", "append", "clear"}`.
   - Queues `set_design_notes` on the unified `/poll` bridge and waits up to `timeout_seconds` for ACK.
   - Returns `{ "ok": True, "mode": ..., "sheet": ..., "created": bool, "design_notes": ..., "reminder": "Press Ctrl+S in EasyEDA Pro to save changes to your .epro file." }` or a clean structured error (`ok: False`, `error: "..."`).

#### D. Telemetry Report Ordering (`src/easyeda/reporter.py`)
Keep `reporter.py` 100% factual and circuit-agnostic (zero automated pass/fail judgments):
- **New Top Section `## 0. Board Design Notes (From EasyEDA Pro Schematic)`** placed **FIRST**—immediately under the report title/metadata header and **above** `## 0.5 Active Component Profile Inventory`:
  - If `graph.board_design_notes` is non-empty, render it verbatim inside a clean Markdown blockquote or fenced text block so it is the very first thing the reviewing agent reads before inspecting BOM parts or unprofiled ICs.
  - If empty, render:
    `*No board design notes recorded in schematic (no `DESIGN NOTES:` text block found).*`

---

### 3.3 Reviewer Skill Playbook (`skills/easyeda-schematic-reviewer/SKILL.md`)

Sync both `skills/easyeda-schematic-reviewer/SKILL.md` and `C:\Users\USER\.gemini\config\skills\easyeda-schematic-reviewer\SKILL.md`:
1. **Read `## 0. Board Design Notes` FIRST (Before Step 2 Profiling & BOM Analysis):**
   - Check `## 0. Board Design Notes` before running Step 2 JIT Part Profiling or evaluating BOM part numbers, so approved component substitutions (e.g., an alternate part populated on a compatible footprint) and board-level constraints are applied before fetching datasheets or raising flags.
2. **Prompt for Missing Board Context:**
   - If `## 0. Board Design Notes` is empty (or does not describe what the PCB is for, how it is powered, and its operating environment/constraints), ask the user briefly before finalizing the review:
     *"Before I finalize the audit, could you briefly explain what this PCB is for, how it is powered, and any key operating constraints (e.g., enclosure/environment, external cable lengths, power/leakage budget)?"*
   - Once the user answers, offer to save the summary to the schematic's `DESIGN NOTES:` block via `set_design_notes`.
3. **Honor Documented Design Intent (Step 3):**
   - Respect documented intentional decisions (substitutions, intentional `NC` pins, power limits, layout priorities) while still flagging genuine physical/electrical contradictions if the wiring or datasheet conflicts with the note.
4. **Closed-Loop Persistence (Post-Review):**
   - Whenever the user clarifies new intentional decisions during a review, show the exact proposed `DESIGN NOTES:` update, ask for explicit confirmation, call `set_design_notes(..., mode="append" | "replace")`, and remind the user to press `Ctrl+S` in EasyEDA Pro.
5. **Strict Black-Box & Zero-Hardcoding Rules Preserved:** No circuit-specific part numbers, designators, or net names anywhere in `SKILL.md`.

---

## 4. Verification & Acceptance Criteria

### Automated Unit Tests (`pytest`)
- `SchematicGraph.board_design_notes` parsing from live JSON payloads and preservation across `_merge_with_previous_payload()` (including when a subsequent PCB-only payload arrives without `board_design_notes`).
- `reporter.py` renders `## 0. Board Design Notes` **before** `## 0.5 Active Component Profile Inventory` (both populated and empty states) with zero pass/fail badges.
- Bridge `/poll` returns unique `id`s, prioritizes queued `set_design_notes` commands, evicts expired commands past TTL, and **unconditionally returns `idle` after a pull or command times out** (regression test for phantom tab jumps).
- `/command_result` unblocks `set_design_notes` and patches `board_design_notes` in the cached payload; timeouts return clean structured errors.
- Input validation for `mode` (`replace`, `append`, `clear`).

### Manual EasyEDA Pro Integration Tests
- **No Phantom Jumps & Tab Restore on Pull:** Leave EasyEDA Pro on the Schematic tab, run a live pull (and simulate a timed-out pull); verify EasyEDA returns to the Schematic tab after pulling and never spontaneously jumps to PCB when idle.
- **First-Time Non-Overlapping Creation (From PCB Tab):** Call `set_design_notes(...)` while focused on the PCB tab on a schematic with no `DESIGN NOTES:` block; verify it switches to Sheet 1, places the `DESIGN NOTES:` text box cleanly outside the circuit bounding box (covering zero components or wires), restores the PCB tab, and returns `ok: true`.
- **In-Place Update Across Sheets/Moves:** Drag the `DESIGN NOTES:` box to a new position (or a dedicated sheet), call `set_design_notes(..., mode="append")`, and verify it updates the text **in place** without moving it.
- **Undo, Save & Persistence:** Verify `Ctrl+Z` undoes cleanly; re-apply, press `Ctrl+S`, close and reopen the `.epro` project, and confirm `DESIGN NOTES:` persists.
- **Read-First End-to-End Pull:** Run `audit_schematic('live')` and confirm `## 0. Board Design Notes` appears at the very top of the report above `## 0.5 Active Component Profile Inventory`.
