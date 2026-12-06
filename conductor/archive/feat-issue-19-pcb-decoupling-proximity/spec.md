# Track Spec: PCB Physical Decoupling Proximity, Headless Background Extension, and Dual Schematic/PCB Review Workflow

## Overview
In electronic hardware review, decoupling critiques based solely on schematic netlists are severely limited:
- Topologically, all decoupling capacitors on a power net (e.g. `3V3`, `LORAON`, `$1N3730`) are in parallel across the board. Netlists treat them as a single pool, listing dozens of capacitors for an IC regardless of whether they are 1mm away or 50mm away.
- For high-frequency noise and switching transients, trace/plane inductance ($\approx 1\,\text{nH/mm}$) dominates. A capacitor placed $>10\,\text{mm}$ away provides virtually zero high-frequency bypass.
- Furthermore, the EasyEDA Pro extension currently exposes a manual menu item in EasyEDA, whereas all review operations should be initiated headlessly and on-demand from the Antigravity skill.

This track implements:
1. **Headless Extension Operation:** Removes manual menu buttons and dialogs from the EasyEDA extension; operates purely as an on-demand background bridge.
2. **Dual Schematic + PCB Physical Geometry Capture:** Extracts both schematic netlist/components and PCB physical placement (coordinates, layers, and pad locations) via EasyEDA Pro APIs.
3. **Decoupling Physical Proximity Engine:** Computes real Euclidean distances on the PCB between IC power pins and decoupling capacitors on the same rail with ground returns, identifying true local bypass ($\le 3\,\text{mm}$) and detecting schematic vs PCB component swaps (e.g. C20 drawn on schematic, but C19 placed physically beside U8).
4. **Skill Updates (`SKILL.md`):** Instructs reviewing AI agents to prompt the user to open both Schematic and PCB tabs in EasyEDA Pro and provides senior engineering rules for evaluating physical bypass placement.

## Requirements

### 1. Headless Background Extension (`easyeda-extension`)
- In `easyeda-extension/extension.json`:
  - Remove `headerMenus` ("Audit Schematic with Antigravity").
  - Add `"onEditorPcb": true` to `activationEvents`.
- In `easyeda-extension/index.js`:
  - Remove manual audit UI dialogs and menu registration functions.
  - Retain the background polling mechanism (`/poll`) listening for on-demand pull requests from port 8765.
  - When a pull request is triggered:
    - Capture schematic netlist and component metadata.
    - Check if a PCB document is active; if active, query `eda.pcb_PrimitiveComponent.getAll()` to extract footprint designators, $(X, Y)$ coordinates, layer, and pad $(X, Y)$ coordinates and nets.
    - If either document is missing, include `sch_open` and `pcb_open` boolean flags in the payload.
  - Repackage extension into `easyeda-with-gemini.eext` and `easyeda-with-gemini.zip`.

### 2. Physical PCB Geometry Ingestion & Decoupling Proximity Engine (`models.py`, `reporter.py`, `server.py`)
- In `models.py`:
  - Define `PcbPad` (`pad_number`, `net`, `x`, `y`) and `PcbComponent` (`ref_des`, `x`, `y`, `layer`, `pads: List[PcbPad]`).
  - Add `pcb_components: Dict[str, PcbComponent]` and `pcb_open: bool` to `SchematicGraph`.
- In `server.py`:
  - Parse `pcb_components` and `pcb_open` from incoming live payload into the graph.
- In `reporter.py`:
  - For every IC power pin (identified by part profile or power pin heuristics):
    - Identify connected power net $N_{\text{pwr}}$.
    - Identify IC ground net $N_{\text{gnd}}$.
    - Find all capacitors connected between $N_{\text{pwr}}$ and $N_{\text{gnd}}$.
    - When PCB layout data is present, compute physical Euclidean distance between the IC power pin pad and each capacitor's power pad:
      $$D = \sqrt{(X_{\text{cap}} - X_{\text{pin}})^2 + (Y_{\text{cap}} - Y_{\text{pin}})^2}$$
    - Generate a structured **Decoupling Proximity Table**:
      `| IC & Pin | Power Net | Nearest PCB Cap | Distance (mm) | Cap Value | Layer | Schematic Intent Cap | Status & Analysis |`
    - Classify proximity:
      - $\le 3.0\,\text{mm}$ (Same Layer): 🟢 **Dedicated Local Bypass**
      - $3.0 - 8.0\,\text{mm}$: 🟡 **Secondary / Sub-circuit Decoupling**
      - $> 10.0\,\text{mm}$ or No Cap: 🔴 **Remote Rail / Missing Local Bypass**
    - Flag layout swaps where a different capacitor was drawn near the IC in schematic vs placed adjacent on the PCB.
  - If PCB editor was not open during live capture, clearly report that physical PCB geometry was not captured and instruct the user/agent to open the PCB tab in EasyEDA Pro.

### 3. Skill & Agent Guidance (`SKILL.md`)
- Update repository and global `SKILL.md`:
  - Instruct the AI: Before running `audit_schematic('live')`, check or prompt the user: *"Please ensure both your Schematic and PCB tabs are open in EasyEDA Pro so we can perform physical layout decoupling analysis alongside schematic rule checks."*
  - Add senior hardware engineering critique guidelines for evaluating the **Decoupling Proximity Table**:
    - Low-ESL / low loop inductance requirements for high-speed ICs, ADCs, and RF modules.
    - Assessing whether bulk capacitors ($10\,\mu\text{F}$) exist alongside high-frequency bypass ($100\,\text{nF}$).

### 4. Testing & Verification
- Unit tests verifying:
  - Ingestion of PCB layout geometry.
  - Calculation of pad-to-pad physical distance in millimeters.
  - Correct detection of nearest local bypass cap and layout swap detection (U8 / C19 / C20 scenario).
  - Proper warning when PCB data is absent.
  - 100% test suite pass rate.
