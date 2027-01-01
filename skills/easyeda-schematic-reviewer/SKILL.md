---
name: easyeda-schematic-reviewer
description: Hardware engineering review playbook to audit EasyEDA Pro electronics schematics and PCB layouts for electrical and physical layout errors using live telemetry and produce rendered Markdown reports.
---

# EasyEDA Pro Schematic & PCB Hardware Reviewer Skill

When the user asks to review, check, or audit an EasyEDA Pro schematic or PCB, follow the exact 4-step workflow below.

---

## Step 1: Pull Live Telemetry Immediately (Mandatory First Action)

> [!CAUTION]
> **STRICT BLACK-BOX RULE — DO NOT READ SOURCE CODE:**
> - **NEVER** read, view, or inspect any Python or JavaScript source files in `C:\Projects\easyeda-with-gemini\src\` or `easyeda-extension\`.
> - **NEVER** list directories (`os.listdir`, `Get-ChildItem`, `find_by_name`) or search for `.json`, `.epro`, or `.tel` files.
> - Treat `src.easyeda.server` strictly as a black-box CLI command.

1. Immediately execute the one-line Python command below via `run_command` (with `Cwd` set to `C:\Projects\easyeda-with-gemini` and `ARTIFACT_DIR` replaced with your current conversation's artifact directory):

```powershell
python -c "import pathlib; from src.easyeda.server import audit_schematic; r = audit_schematic('live'); p = pathlib.Path(r'ARTIFACT_DIR/review_report.md'); p.parent.mkdir(parents=True, exist_ok=True); p.write_text(r, encoding='utf-8'); print('Lines:', len(r.splitlines()), 'Chars:', len(r))"
```

2. Read `ARTIFACT_DIR/review_report.md` using `view_file`.

3. **How to Handle No Result or Missing Net/PCB Data (WITHOUT Reading Source Code):**
   - **If `Lines: 1` (or `review_report.md` says `"No live schematic received yet"`):**
     1. Run the exact `python -c` command above **one more time** (the first call may have just spawned the background bridge daemon on port `8765`, and the second call will catch EasyEDA Pro's poll).
     2. If the second attempt still says `"No live schematic received yet"`, **STOP immediately** (do NOT inspect any files or debug port 8765) and reply to the user:
        *"No live data was received from EasyEDA Pro. Please verify that EasyEDA Pro is open with the Antigravity Reviewer extension enabled and that your Schematic and PCB tabs are open, then let me know to retry."*
   - **If `review_report.md` shows `**Nets:** 0` or `**PCB Geometry Captured:** No`:**
     1. **STOP immediately** (do NOT audit a `0`-net report and do NOT inspect source code).
     2. Reply to the user:
        *"EasyEDA Pro's API only exposes the PCB netlist and pad coordinates when the **PCB tab** is the currently focused tab in the editor (while still exposing all schematic sheets in the background). Please click onto the **PCB tab** in EasyEDA Pro (or install the updated `v1.4.0` `.eext` extension which switches tabs automatically and restores your active tab), then let me know to re-run the pull."*

4. **Read `## 0. Board Design Notes` FIRST (Before Step 2 Profiling & BOM Analysis):**
   - Always inspect `## 0. Board Design Notes (From EasyEDA Pro Schematic)` at the very top of `review_report.md` **before** profiling parts or auditing BOM values.
   - Apply any documented **component substitutions** (such as an approved alternate part populated on a compatible footprint), intentional `NC` pins, power/current limits, or accepted layout trade-offs up front so you evaluate the **actually populated** parts and constraints rather than raising false mismatches.
   - **If `## 0. Board Design Notes` is empty** (or lacks a brief summary of what the PCB does, how it is powered, and its operating environment/constraints), ask the user briefly before finalizing your critique:
     *"Before I finalize the audit, could you briefly explain what this PCB is for, how it is powered, and any key operating constraints (e.g., enclosure/environment, external cable lengths, ultra-low-power/leakage budget)?"*
     Once they answer, apply that context to your audit and offer to save it to the schematic's `DESIGN NOTES:` block (see Step 4).

---

## Step 2: Just-in-Time (JIT) Part Profile Caching (`parts_cache/<LCSC_ID>.json`)

Inspect `## 0.5 Active Component Profile Inventory` in `review_report.md` to see if any active components lack a cached electrical profile in `C:\Projects\easyeda-with-gemini\parts_cache\<LCSC_ID>.json` (accounting for any populated part substitutions documented in `## 0. Board Design Notes`).

### Rules for JIT Profiling:
1. **Only Profile Active Semiconductors & ICs:**
   - Profile diodes/TVS arrays (`D*`), transistors/FETs (`Q*`), and integrated circuits/modules (`U*`).
   - **NEVER** profile passive components (`R*`, `C*`, `L*`, `FB*`) or mechanical connectors, pin headers, solder pads, reed switches, or test points—even if EasyEDA assigned a `U*` designator to a 2-pin or 3-pin connector/header.
2. **Create Missing Profiles (`parts_cache/<LCSC_ID>.json`):**
   - For each unprofiled active component, use `search_web` or `read_url_content` with its LCSC ID and/or Manufacturer Part Number (MPN) to verify its package pinout and electrical specifications.
   - Save a JSON profile to `C:\Projects\easyeda-with-gemini\parts_cache\<LCSC_ID>.json` following this schema:
     ```json
     {
       "lcsc_id": "Cxxxxxx",
       "part_number": "MPN_STRING",
       "part_type": "MCU | REGULATOR | I2C_SENSOR | TRANSCEIVER | TVS_ARRAY | BJT_NPN | BJT_PNP | MOSFET_N | MOSFET_P | SCHOTTKY | DIODE | LED",
       "package": "PACKAGE_NAME",
       "pin_map": {
         "1": "PIN_1_FUNCTION",
         "2": "PIN_2_FUNCTION",
         "3": "PIN_3_FUNCTION"
       },
       "power_pins": [
         {"pin": "1", "name": "VDD"}
       ],
       "ground_pins": ["2"],
       "voltage_limits": {"vin_max": 6.0, "vout": 3.3},
       "address_base": "0x40",
       "address_pins": ["A0", "A1"],
       "i2c_addresses": {"A0=GND, A1=GND": "0x40"},
       "notes": ["Brief datasheet requirement or pinout note"]
     }
     ```
3. **Refresh Telemetry Once After Caching Profiles:**
   - If you added or updated any files in `parts_cache/`, refresh `review_report.md` from the cached live payload (without re-polling EasyEDA Pro):
     ```powershell
     python -c "import pathlib; from src.easyeda.server import reevaluate_live_report; r = reevaluate_live_report(); pathlib.Path(r'ARTIFACT_DIR/review_report.md').write_text(r, encoding='utf-8'); print('Refreshed chars:', len(r))"
     ```
   - View the updated `review_report.md` before proceeding to Step 3.

---

## Step 3: Autonomous Hardware Engineering Audit (First-Principles Checklist)

The Python telemetry engine is **strictly factual**—it extracts pin-to-net connectivity, passive values, peer net connections, and physical PCB pad-to-pad coordinates/distances in millimeters without making any automated pass/fail judgments.

As the reviewing Hardware Engineer, you must evaluate every component in `review_report.md` against the following universal electrical engineering rules, **always cross-checking `## 0. Board Design Notes` first** so documented intentional design decisions (approved substitutions, intentional `NC` pins, known supply current limits, or accepted layout priorities) are respected—while still flagging genuine electrical or physical contradictions if the actual wiring or datasheet conflicts with a note:

### 1. Diodes, LEDs & ESD/TVS Protection Devices
- **Rectifier / Schottky / Flyback Diodes:** Verify Anode and Cathode connections relative to rail polarities. A diode intended for reverse-polarity protection in series with a positive rail must have its Anode on the input supply and Cathode on the protected load rail; a shunt/flyback diode across an inductive load or to ground must be reverse-biased during normal operation.
- **Multi-Channel TVS / ESD Protection Arrays:** Verify both the ground reference pin (`GND`) and positive supply rail pin (`V+` / `VCC`) against the datasheet pinout. Leaving the positive clamp rail pin floating or tied to `GND` disables high-side clamping or shorts clamped signals through internal steering diodes.
- **LEDs:** Verify polarity (Anode toward positive drive, Cathode toward return) and verify the series current-limiting resistor value ($I_F = \frac{V_{drive} - V_F}{R_{series}}$ is typically $1\text{ mA} - 20\text{ mA}$).

### 2. Transistors & Switching FETs (BJT & MOSFET)
- **Verify Device Polarity & Package Pinout:** Confirm from the part number/datasheet whether each transistor is `BJT_NPN`, `BJT_PNP`, `MOSFET_N`, or `MOSFET_P`, and verify which physical pin numbers correspond to `Base/Gate`, `Collector/Drain`, and `Emitter/Source` for its specific package (e.g., SOT-23, SOT-89, TO-252).
- **High-Side Power Switches (PNP BJT or P-Channel MOSFET):**
  - **Correct Topology:** `Emitter` (PNP) or `Source` (P-MOS) **must** connect to the positive supply rail ($+V_{IN}$ / $+V_{CC}$), and `Collector` (PNP) or `Drain` (P-MOS) **must** connect to the switched load rail.
  - **Critical Fault — Collector/Emitter or Drain/Source Reversal:** If `Collector`/`Drain` is connected to the supply rail and `Emitter`/`Source` is connected to the switched load, flag a **🔴 CRITICAL** error. In a P-MOSFET, the internal body diode will conduct continuously regardless of Gate voltage; in a PNP BJT, the transistor operates in reverse-active mode with severely degraded current gain ($\beta_R \ll \beta_F$) and excessive saturation voltage drop.
- **Low-Side Switches (NPN BJT or N-Channel MOSFET):**
  - **Correct Topology:** `Emitter` (NPN) or `Source` (N-MOS) **must** connect to `GND`, and `Collector` (NPN) or `Drain` (N-MOS) **must** connect to the low side of the load.
  - **Critical Fault — High-Side Follower / Reversal:** If an NPN or N-MOS is placed on the high side with its `Emitter`/`Source` tied to $+V_{CC}$ or driving a high-side rail from a standard logic pin without a boosted gate/base drive, or if Collector and Emitter are swapped, flag a **🔴 CRITICAL** error.
- **Drive & Bias Resistors:**
  - Every BJT Base driven by a digital GPIO must have a series current-limiting resistor ($R_B$).
  - Every MOSFET Gate (and high-side BJT Base) switching a power rail should have a pull-up or pull-down resistor between Gate/Base and Source/Emitter to prevent floating turn-on while MCU GPIOs are high-impedance during reset.

### 3. Integrated Circuits, Voltage Regulators, Sensors & Transceivers
- **Voltage Regulators (LDO / Buck / Boost):**
  - Verify `VIN`, `VOUT`, and `GND` pin numbers match the package pinout.
  - Verify input and output stability capacitors are present on `VIN` and `VOUT` to `GND` and meet datasheet minimum capacitance and ESR requirements.
  - Check that `VIN` does not exceed maximum input voltage and that `VIN - VOUT` meets dropout requirements.
- **I2C Peripherals & Sensors:**
  - Determine the exact 7-bit I2C slave address from the hardware state of address strap pins (`A0`, `A1`, `A2`, `ADDR`) and check for address collisions across all devices sharing the same I2C bus.
  - Verify `SDA` and `SCL` nets each have a pull-up resistor ($1\text{ k}\Omega - 10\text{ k}\Omega$) connected to an active positive supply rail.
- **RF / Wireless Transceivers & Analog Front-Ends:**
  - Verify supply rail voltage range, dedicated local bypass + bulk energy storage capacitors on the radio supply rail, `RESET` / `ENABLE` pin biasing, and complete SPI/control signal routing (`NSS`/`CS`, `SCK`, `MOSI`, `MISO`, `BUSY`, `DIO`/`IRQ`).

### 4. Microcontrollers, Clocks & Bus Topology
- **Power & Reference Pins:** Verify all `VDD`, `VDDA`, `VDDIO`, `VBAT`, and `VSS`/`VSSA` pins are properly connected and decoupled.
- **Crystal Oscillators (`Y*`, `X*`):** Verify both crystal pins connect to valid MCU `OSC_IN`/`OSC_OUT` (or `XTAL1`/`XTAL2`) pins and that both legs have symmetric load capacitors ($C_{L1}, C_{L2}$) connected to `GND`.
- **Reset & Boot Configuration:** Verify `NRST`/`RESET` has an appropriate filter capacitor and/or pull-up resistor, and verify `BOOT0`/`BOOT` strapping pins are tied to a defined logic level.
- **Bus Crossovers & Alternate Functions:** Check all communication buses (`UART`, `I2C`, `SPI`, `SWD`/`JTAG`, `CAN`, `USB`) between the MCU and peripherals/connectors for swapped lines, missing pull-ups, or invalid MCU pin alternate-function assignments.

### 5. Physical PCB Decoupling Proximity & Layout Critique
Inspect the `Physical PCB Decoupling Proximity Telemetry` table for every IC and MCU:
- **Pad-to-Pad Distance Thresholds:**
  - **$\le 3.0\text{ mm}$ (Same Layer):** Optimal low-inductance high-frequency bypass placement.
  - **$3.0\text{ mm} - 8.0\text{ mm}$:** Moderate trace loop inductance; acceptable for secondary bulk capacitance, but flag a **🟡 WARNING** if the primary high-frequency ceramic bypass capacitor ($100\text{ nF}$) is placed in this range without a closer local capacitor.
  - **$> 8.0\text{ mm}$ or Missing Local Capacitor:** Flag a **🔴 CRITICAL** (if no capacitor exists on the rail) or **🟡 WARNING / 🔴 CRITICAL** layout issue (if all decoupling capacitors on the rail are placed $> 8.0\text{ mm}$ away from the IC supply pin, creating excessive loop inductance $L_{loop}$).
- **Schematic Intent vs. Physical PCB Layout Swap Detection:**
  - Compare `Nearest PCB Cap (Pad-to-Pad)` against `Schematic-Closest Cap`. If a capacitor drawn next to Component A in the schematic was physically placed far away on the PCB while another capacitor on the same net was placed next to Component A, note the layout swap and verify that both components still have appropriate local capacitance values at their physical pins.
- **PCB Layer Verification:**
  - Check the `PCB Layer` column. Placing a high-frequency bypass capacitor on the opposite board layer from the IC requires vias in the decoupling loop, adding series inductance.

---

## Step 4: Author & Present the Final Engineering Review Report

Rewrite `ARTIFACT_DIR/review_report.md` (using `write_to_file` with `Overwrite=true` and `ArtifactMetadata` set to `UserFacing=true`) so that it contains:
1. **Executive Summary of Findings:**
   - Categorized list of all discovered issues (`🔴 CRITICAL`, `🟡 WARNING`, and `🟢 PASS / VERIFIED` highlights) with specific component designators, pin numbers, net names, and concrete remediation steps.
2. **Detailed Section-by-Section Engineering Review & Telemetry Tables:**
   - Preserve the complete pinout connectivity tables and physical PCB decoupling proximity tables from the telemetry report, augmented with your engineering status badges (`🔴 FAIL`, `🟡 WARN`, `🟢 PASS`) and detailed technical analysis for each circuit block.
3. **Concise Chat Summary:**
   - Point the user to the completed `review_report.md` artifact and highlight the critical schematic and PCB layout findings.
4. **Offer to Persist New Design Context & Clarifications (`set_design_notes`):**
   - Whenever the user provides board context (purpose, power architecture, environment/cable/leakage constraints) or clarifies intentional design choices during the review, offer to save them into the schematic's single board-level `DESIGN NOTES:` block in EasyEDA Pro.
   - **Mandatory Confirmation Gate:** Always show the exact proposed `DESIGN NOTES:` text (and whether `mode` is `"append"`, `"replace"`, or `"clear"`) and wait for explicit user approval before writing.
   - Upon explicit confirmation, execute the black-box command below (with `Cwd` set to `C:\Projects\easyeda-with-gemini`):
     ```powershell
     python -c "import json; from src.easyeda.server import set_design_notes; print(json.dumps(set_design_notes(notes='''YOUR_APPROVED_NOTES''', mode='append'), indent=2))"
     ```
   - Remind the user to press **`Ctrl+S`** in EasyEDA Pro to save the updated `DESIGN NOTES:` block into their `.epro` file (the tool never auto-saves, preserving EasyEDA's `Ctrl+Z` undo stack).
