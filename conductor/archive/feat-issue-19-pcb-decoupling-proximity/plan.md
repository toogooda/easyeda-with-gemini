# Track Plan: PCB Physical Decoupling Proximity, Headless Background Extension, and Dual Schematic/PCB Review Workflow

- [x] **Task 1: Headless Background Extension & Dual Layout Capture (`easyeda-extension`)**
  - Update `extension.json`:
    - Remove `headerMenus` (eliminate manual UI buttons).
    - Add `"onEditorPcb": true` to `activationEvents`.
  - Update `index.js`:
    - Remove manual dialogs and manual trigger functions.
    - Enhance `captureAndSendSchematic()` to query PCB components (`eda.pcb_PrimitiveComponent.getAll()`), pad coordinates, layers, and nets.
    - Include `sch_open` and `pcb_open` boolean flags in payload.
  - Repackage extension (`easyeda-with-gemini.eext` and `.zip`).

- [x] **Task 2: Physical PCB Geometry Ingestion & Decoupling Proximity Engine (`models.py`, `server.py`, `reporter.py`)**
  - Update `src/easyeda/models.py`:
    - Define `PcbPad` and `PcbComponent` data models.
    - Attach `pcb_components: Dict[str, PcbComponent]` and `pcb_open: bool` to `SchematicGraph`.
  - Update `src/easyeda/server.py`:
    - Parse `pcb_components` and `pcb_open` from JSON payload into `SchematicGraph`.
  - Update `src/easyeda/reporter.py`:
    - Implement pad-to-pad Euclidean physical distance calculation.
    - Replace raw capacitor list with **Decoupling Proximity Table** showing nearest capacitor, physical distance (mm), layer, and local bypass quality.
    - Detect layout swaps (e.g. C20 in schematic vs C19 on PCB).
    - Provide fallback message if PCB document was not open.

- [x] **Task 3: Skill & Agent Workflow Updates (`SKILL.md`)**
  - Update repository `skills/easyeda-schematic-reviewer/SKILL.md` and global `C:\Users\USER\.gemini\config\skills\easyeda-schematic-reviewer\SKILL.md`:
    - Instruct reviewing AI to prompt user to open both Schematic and PCB tabs in EasyEDA Pro before running live audit (or ask first).
    - Provide engineering critique guidelines for evaluating PCB physical decoupling proximity.

- [x] **Task 4: Testing & Verification**
  - Add unit tests in `tests/test_mcp_server.py` and `tests/test_mcu_checker.py`:
    - Verify ingestion of PCB component placement and pad coordinates.
    - Test Euclidean distance calculation and nearest bypass cap resolution.
    - Test layout swap detection scenario (U8 with C19 local vs C20 remote).
  - Verify 100% test suite pass rate (`python -m pytest`).
