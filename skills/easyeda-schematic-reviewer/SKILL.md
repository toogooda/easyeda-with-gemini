---
name: easyeda-schematic-reviewer
description: Hardware engineering review playbook to audit EasyEDA Pro electronics schematics for errors (reversed diodes, TVS arrays, LDO regulators, IC decoupling, dual crystals, I2C addressing, and bus crossovers) and produce rendered Markdown reports.
---

# EasyEDA Pro Schematic Reviewer Skill

This skill teaches the reviewing AI agent how to systematically audit an electronics schematic created in EasyEDA Pro, verify hardware design rules, examine component pinouts against datasheets, and author a comprehensive Markdown report artifact (`review_report.md`).

---

## 🚀 Fast-Start: Audit Execution (Run This First!)

When this skill is invoked, **execute this step immediately without hesitation**:
* 🚫 **DO NOT ask the user preliminary questions before running the audit.**
* 🚫 **DO NOT run filesystem exploration or directory checks (`Test-Path`).**
* 🚫 **DO NOT search for undeclared MCP tools.**

### Step 1: Run the Live Bridge Audit Command
Execute this exact PowerShell command immediately via `run_command`:
```powershell
python -c "import sys, pathlib; sys.path.insert(0, r'C:\Projects\easyeda-with-gemini'); from src.easyeda.server import audit_schematic; r = audit_schematic('live'); pathlib.Path('review_report.md').write_text(r, encoding='utf-8'); print('Live audit complete. Report bytes:', len(r))"
```
*(If the user explicitly provided file paths to exported netlist/BOM files, replace `'live'` with `r'<path-to-netlist>', r'<path-to-bom>'`).*

### Step 2: Check Audit Result & Gateway
Read `review_report.md`:
* **Case A: Live Session Captured (Report length > 1,000 bytes):**
  Both the schematic and physical PCB layout were successfully pulled! Proceed directly to **Step 3 (Hardware Engineering Critique)**.
* **Case B: No Live Session Detected (Contains `"No live schematic received yet..."`):**
  Inform the user and pause for their response:
  > *"No active live schematic session was detected from EasyEDA Pro.*
  > 
  > *Please verify:*
  > 1. *EasyEDA Pro is open with both your **Schematic** and **PCB** tabs loaded.*
  > 2. *In EasyEDA Pro, ensure **\"Allow External Interaction\" (允许外部交互)** is toggled **ON** under: **Advanced -> Extensions -> Extensions... -> Installed -> Antigravity Reviewer**.*
  > 
  > *Let me know once your tabs are open, or provide exported `.tel`/`.net` and BOM files to audit offline."*

---

## Architecture: Zero Suppression & JIT Part Caching

The reviewer operates on a **Zero-Suppression Architecture**:
* **100% Component Visibility:** Every active silicon, power device, protection array, and sensor in the design appears in the report with a structured **Pin Connection & Net Analysis Table**.
* **Automated Telemetry + Autonomous AI Review:** Deterministic checkers parse net connectivity, component types, and fast-path pinout math. The reviewing AI treats Python output as raw telemetry, applying senior hardware design principles to audit circuit operation, pin orientation, and electrical constraints.
* **JIT (Just-In-Time) Profile Caching:** When the AI encounters an unprofiled active IC, it reads the datasheet, extracts the pinout and electrical constraints, and saves the profile into `parts_cache/<LCSC_ID>.json`. That part is now permanently cached for all future audits!

---

## Strict Guardrails for the Reviewing Agent

* 🚫 **NEVER blindly trust Python checker `PASS` badges (Zero-Trust Mandate):** Python checkers perform preliminary heuristics, but may fail to detect inverted pinouts, swapped collector/emitter pins, or logic race conditions. You are an autonomous Senior Hardware Design Engineer: treat Python checker outputs as **raw telemetry only** (pin net connections, component values, part profiles). You MUST personally verify physical pin connections against hardware engineering rules. Never invent justifications or assume a circuit is correct simply because an automated check returned `🟢 PASS`.
* 🚫 **DO NOT look up or create profiles for connectors, passives, or solder pads:**
  * **CONNECTORS & HEADERS:** Parts like JST-PH, USB, DC jacks, terminal blocks, pin headers (`J*`, `H*`, `PH*`, `SIP*`, `HDR*`, `ZX-PH*`) are passive mechanical connectors. Even if given a `U` prefix (e.g. `U3`, `U14`, `U15`, `U16`, `U17`), **NEVER search the web or create profiles for them**.
  * **PASSIVES & SOLDER PADS:** Resistors (`R*`), capacitors (`C*`), inductors (`L*`), supercap pads (`H5`), and jumper pins are passives.
  * Profile caching is **strictly and exclusively** for active integrated silicon (e.g. unprofiled MCUs, complex PMICs/regulators, digital sensors) where pin functions or decoupling rules are missing.
* 🚫 **DO NOT run git commands:** Under NO circumstances should you run `git status`, `git log`, `git checkout`, or `git restore`. You are acting strictly as a senior hardware design engineer auditing a circuit design, not managing software repository state.
* 🚫 **DO NOT inspect internal repository tracking:** Do NOT inspect `conductor/` tracks, previous commits, or PR notes to deduce component behavior.
* 🚫 **DO NOT inspect or read Python source files (`src/easyeda/*.py`, `tests/`):** You are acting strictly as an EE hardware review engineer. `audit_schematic` handles all parsing and report generation. Do NOT inspect, read, or reverse-engineer the Python source files.
* 🚫 **DO NOT print raw report text containing emojis to PowerShell stdout:** The Windows terminal encoding (`cp1252`) will throw `UnicodeEncodeError: 'charmap'` on status emojis (`🔴`, `🟡`, `🟢`). Always write the report output directly to `review_report.md` using UTF-8 encoding.
* 🚫 **NEVER re-run `audit_schematic('live')` after profile creation:** If you create a part profile in `parts_cache/`, refresh the report using `reevaluate_live_report()`, NEVER `audit_schematic('live')`:
  ```powershell
  python -c "import sys, pathlib; sys.path.insert(0, r'C:\Projects\easyeda-with-gemini'); from src.easyeda.server import reevaluate_live_report; r = reevaluate_live_report(); pathlib.Path('review_report.md').write_text(r, encoding='utf-8'); print('Report refreshed. Length:', len(r))"
  ```

---

## Step 3: Conduct a True Hardware Engineering Critique (Zero-Trust Review Checklist)
**Never leave boilerplate placeholders or accept automated PASS badges without verification.** As a Senior Electrical Engineer, you must actively audit the raw pin-to-net connectivity against the following zero-trust hardware checklist:

### 1. Transistors & Switching FETs (Section 1 & Raw Netlist)
* **High-Side PNP BJTs (e.g. Q1 / B772):**
  - **Physical Pin Orientation:** Pin assigned to **Emitter** MUST connect to the positive DC power rail (`3V3`, `5V`, `VIN`, etc.). Pin assigned to **Collector** MUST connect to the switched load net (e.g. `LORAON`).
  - 🔴 **CRITICAL DEFECT:** If Collector connects to a power rail or Emitter connects to the load, the BJT is **swapped/reversed**. In this inverted state, the base-collector junction acts as a forward diode to the base, breaking high-side gating, causing parasitic back-powering, and preventing cutoff. Flag this immediately as a Critical Design Error!
  - **Base Drive & Resistors:** Verify a series base resistor ($1\,\text{k}\Omega - 4.7\,\text{k}\Omega$) is present to limit GPIO sink current. Verify a pull-up resistor ($10\,\text{k}\Omega - 100\,\text{k}\Omega$) exists between Base and Emitter (Power rail) to guarantee clean cutoff during MCU reset/boot.
* **Low-Side NPN BJTs (e.g. Q2 / 2SD965):**
  - **Physical Pin Orientation:** Pin assigned to **Emitter** MUST connect to ground (`GND`). Pin assigned to **Collector** MUST connect to the low side of the switched load.
  - 🔴 **CRITICAL DEFECT:** If Emitter connects to a positive rail or Collector connects to GND, flag as a reversed BJT.
  - **Base Drive & Resistors:** Verify a series base resistor ($220\,\Omega - 2.2\,\text{k}\Omega$) and a pull-down resistor to GND to keep the switch off during MCU boot.
* **P-Channel MOSFETs (High-Side Switch):**
  - Source MUST connect to the positive power rail; Drain MUST connect to the load. (Reversing Source and Drain leaves the internal body diode forward-biased, permanently conducting power!).
  - Gate MUST have a pull-up resistor to the source power rail.
* **N-Channel MOSFETs (Low-Side Switch):**
  - Source MUST connect to `GND`; Drain MUST connect to the load.
  - Gate MUST have a pull-down resistor to `GND`.

### 2. Diodes & Protection Devices (Section 2 & Raw Netlist)
* **Power & Rectifier Diodes (e.g. U5, D2):**
  - Anode MUST connect to the power input / driving source; Cathode MUST connect to the protected / downstream net.
  - 🔴 **CRITICAL DEFECT:** A reversed diode in series with power will block all current and completely deaden the circuit.
* **Indicator LEDs:**
  - Verify every LED has a dedicated series ballast current-limiting resistor ($100\,\Omega - 2.2\,\text{k}\Omega$).
  - 🔴 **CRITICAL DEFECT:** Direct connection of an LED between a logic pin/rail and GND without a ballast resistor will cause overcurrent damage to the diode or MCU GPIO!
* **TVS Protection Arrays (e.g. D1 / SP720):**
  - Ground/Anode pins MUST connect to solid `GND`.
  - Clamp/Cathode pins MUST tap the protected signal/bus lines.
  - Verify clamp voltage exceeds nominal bus operating voltage.

### 3. I2C Bus & Address Resolution (Section 3 & Raw Netlist)
* **Physical Address Strapping:**
  - Inspect the physical net connections on all address pins ($A_0, A_1, A_2, \text{ADD0}$) for every I2C device (e.g. INA226, EEPROM, TMP102).
  - Verify exact 7-bit slave addresses calculated from the strapping table in the device datasheet.
* **Address Collisions:**
  - 🔴 **CRITICAL DEFECT:** If two devices on the same I2C bus share the same 7-bit address, flag an immediate bus conflict.
* **Bus Pull-Up Resistors:**
  - Verify dedicated pull-up resistors ($2.2\,\text{k}\Omega - 4.7\,\text{k}\Omega$) are present on both `SCL` and `SDA` nets to the I2C $V_{\text{CC}}$ rail.

### 4. Microcontroller Clocks, Reset & Boot Strapping (Section 4)
* **Dual Oscillator Crystals:**
  - HSE (e.g. 8MHz) crystal pins wired to `OSC_IN` / `OSC_OUT` with matching load capacitors ($10\,\text{pF} - 22\,\text{pF}$) to GND.
  - LSE (e.g. 32.768kHz) crystal pins wired to `OSC32_IN` / `OSC32_OUT` with load capacitors ($6\,\text{pF} - 12\,\text{pF}$) to GND.
* **NRST Pin:**
  - MUST have a $100\,\text{nF}$ filter/decoupling capacitor directly to `GND` to suppress transient resets.
* **BOOT0 Pin:**
  - MUST have a pull-down resistor ($10\,\text{k}\Omega$) to `GND` for normal Flash memory execution.

### 5. Silicon Peripheral Alternate Functions (AF)
* Cross-reference MCU pin assignments against the silicon alternate function table:
  - Verify MCU pins assigned to `I2C_SCL` / `I2C_SDA` support hardware I2C AF.
  - Verify MCU pins assigned to `SPI_SCK`, `SPI_MOSI`, `SPI_MISO`, `SPI_NSS` support hardware SPI AF.
  - Verify MCU pins assigned to `USART_TX` / `USART_RX` support hardware UART AF.
  - 🔴 **CRITICAL DEFECT:** If a peripheral signal is routed to an MCU pin lacking that alternate function in silicon, flag as an unroutable peripheral!

### 6. Power Distribution & Physical PCB Decoupling Proximity (Section 3 & Decoupling Table)
* **Decoupling is Pin-Driven, Not Name-Driven:**
  - Decoupling capacitors operate across the physical loop between the IC power pin pad and the IC ground pin pad, regardless of whether the net is named `3V3`, `LORAON`, `VS`, or an auto-generated net name like `$1N3730`.
* **Loop Inductance & Physical Distance Limits:**
  - High-frequency bypass relies on minimizing total loop inductance ($\approx 1\,\text{nH/mm}$). A capacitor $>8-10\,\text{mm}$ away provides almost zero high-frequency bypass for sub-nanosecond switching edges.
  - $\le 3.0\,\text{mm}$ (Same Layer): 🟢 **Dedicated Local Bypass**. Provides low ESL required for fast digital transients and RF power amplifier bursts.
  - $3.0 - 8.0\,\text{mm}$: 🟡 **Secondary / Sub-circuit Decoupling**. Acceptable for bulk charge storage ($10\,\mu\text{F}$), but inadequate on its own for high-speed digital clocks or ADC reference rails.
  - $> 8.0 - 10.0\,\text{mm}$: 🔴 **Remote Rail / Missing Local Bypass**. Trace inductance isolates the capacitor from fast transient currents. Flag as a critical decoupling omission!
* **Layer Transitions (Via Return):**
  - If a capacitor is placed on the opposite layer (e.g. IC on Top Layer, Cap on Bottom Layer), vias add $\approx 0.5 - 1.2\,\text{nH}$ inductance each. Verify that both the power via and the ground via are positioned immediately adjacent to their respective pads to minimize loop area.
* **Layout vs Schematic Swap Analysis:**
  - Inspect the **Decoupling Proximity Table** (`Schematic Intent Cap` vs `Nearest PCB Cap` columns).
  - When the designer drew a bulk capacitor (e.g. C20, $10\,\mu\text{F}$) adjacent to an IC pin in the schematic, but on the PCB placed a high-frequency bypass cap (e.g. C19, $100\,\text{nF}$) close to the pad ($1.8\,\text{mm}$) and the bulk cap further away ($14.1\,\text{mm}$):
    - 🟢 **Optimal PCB Layout:** This is good engineering practice! Smaller package/capacitance ($100\,\text{nF}$ in 0402/0603) has lower parasitic inductance and must be placed as close as possible to the IC power pin, while bulk storage ($10\,\mu\text{F}$) can tolerate a longer trace.
    - 🔴 **Inverted Swap:** If the designer placed a large $10\,\mu\text{F}$ electrolytic/tantalum or remote capacitor right at the pin while leaving the $100\,\text{nF}$ bypass capacitor $15\,\text{mm}$ away, flag this as an unfavorable placement that degrades high-frequency noise rejection.

---

### Step 4: Deliver the Visual Report Artifact
Write the complete output into a dedicated user-facing Markdown artifact:
* **Target File:** `review_report.md`
* Set `UserFacing: true` and `RequestFeedback: false`.
* Ensure every section uses descriptive functional titles (e.g. `### U6: HT7333 - 3.3V LDO Voltage Regulator`, `### U2: Ra-01SCH-P - Wireless Transceiver Module`).

### Step 5: Highlight Critical Findings in Chat
In your chat response:
* Provide a clickable link to `review_report.md` using the `file://` scheme.
* Call out any **🔴 CRITICAL** items (e.g. reversed power diodes, unballasted LEDs, or swapped TX/RX pins) and **🟡 WARNING** items that require design changes before PCB layout.
