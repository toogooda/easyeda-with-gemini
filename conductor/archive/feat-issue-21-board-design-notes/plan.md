# Implementation Plan: Board-Level `DESIGN NOTES` & Hardened `/poll` Bridge (#21)

## Section 1: Data Model, Parser & Telemetry Report Ordering (`src/easyeda/`)
- [x] Add `board_design_notes: str = ""` to `SchematicGraph` in `src/easyeda/models.py`.
- [x] Populate `graph.board_design_notes` in `parse_schematic_json()` (`src/easyeda/parser.py`).
- [x] Update `generate_schematic_report()` (`src/easyeda/reporter.py`) to render `## 0. Board Design Notes (From EasyEDA Pro Schematic)` at the very top of the report **above** `## 0.5 Active Component Profile Inventory`.

## Section 2: Hardened Unified `/poll` Bridge & MCP Tools (`src/easyeda/server.py`, `__init__.py`)
- [x] Replace bare `_PULL_REQUESTED` flag with a thread-safe pending command/pull manager supporting unique command `id`s, TTL `deadline` eviction on `GET /poll`, and unconditional `finally:` cleanup on timeout or completion (eliminating phantom tab jumps).
- [x] Preserve `board_design_notes` across `_merge_with_previous_payload()` and support `command_id` matching in `POST /review`.
- [x] Add `POST /command_result` (unblocking waiting callers and patching `board_design_notes` in cached payload & active graph) and cross-process `POST /trigger_command`.
- [x] Expose `get_design_notes()` and `set_design_notes(notes, mode="replace", timeout_seconds=15.0)` in `src/easyeda/server.py` (both Python API and MCP `TOOLS`/`tools/call`) and re-export from `src/easyeda/__init__.py`.

## Section 3: EasyEDA Pro Extension `v1.4.0` (`easyeda-extension/`)
- [x] Add `extractDesignNotes()` reading `eda.sch_PrimitiveText.getAll()` for `DESIGN NOTES:` text blocks across schematic sheets and attaching `board_design_notes` + `board_design_note_blocks` in `POST /review` (preserving notes across PCB-tab pulls).
- [x] Implement `executeSetDesignNotes(cmd)` supporting `replace`, `append`, and `clear`: locate existing `DESIGN NOTES:` text primitive across all sheets and update in place (`toAsync().setState_Content(...)` + `done()`), or on first-time creation compute the Sheet 1 component/wire bounding box and place cleanly outside it (`eda.sch_PrimitiveText.create(...)`, line-wrapped ~90 chars/line, never auto-saving).
- [x] Harden `/poll` loop: deduplicate command IDs (`handledCommandIds`), 30s safety watchdog, restore original active tab (`eda.dmt_SelectControl.getCurrentDocumentInfo()`) in `finally` for **both** `pull_schematic` and `set_design_notes`, and attach `command_id` to `POST /review`.
- [x] Bump `easyeda-extension/extension.json` to `1.4.0` and package `dist/index.js`, `.zip`, and `.eext` using Python `zipfile` with POSIX forward-slash paths.

## Section 4: Reviewer Skill Playbook (`skills/easyeda-schematic-reviewer/SKILL.md`)
- [x] Update `SKILL.md` (and sync to `C:\Users\USER\.gemini\config\skills\easyeda-schematic-reviewer\SKILL.md`) to:
  - Read `## 0. Board Design Notes` **before** Step 2 JIT part profiling / BOM evaluation.
  - Prompt the user for a brief board purpose/power/environment summary if missing.
  - Honor documented design intent in Step 3 while still catching genuine wiring/datasheet contradictions.
  - Require explicit user confirmation before calling `set_design_notes` and remind the user to press `Ctrl+S`.

## Section 5: Automated Unit Tests & Manual Verification
- [x] Add `pytest` tests covering `board_design_notes` parsing/merging, report ordering (`## 0. Board Design Notes` before `## 0.5 Active Component Profile Inventory`), `/poll` command IDs/TTL/timeout cleanup (no stuck pulls), `set_design_notes` / `get_design_notes` round-trip, and mode validation.
- [x] Run full `pytest -v` and zero-hardcoding check, then pause for manual EasyEDA Pro `v1.4.4` testing with the user.
