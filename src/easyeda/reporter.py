from __future__ import annotations
import math
from typing import Any, Dict, List, Optional, Tuple

from .models import Component, Pin, SchematicGraph
from .parts_manager import PartsManager


def is_connector_or_mechanical(comp: Component) -> bool:
    """Returns True if component is a connector, header, testpoint, or mechanical fixture."""
    if comp.comp_type in ("MCU", "IC_I2C", "I2C_SENSOR", "REGULATOR", "TRANSCEIVER", "TVS_ARRAY"):
        return False
    ref_up = comp.ref_des.upper()
    if ref_up.startswith(("J", "H", "TP", "FID", "MH", "PAD", "CN", "CON")):
        return True
    pkg_up = (comp.package or "").upper()
    val_up = (comp.value or "").upper()
    type_up = (comp.comp_type or "").upper()
    keywords = (
        "CONN", "HEADER", "HDR-", "SOCKET", "TERMINAL", "PLUG", "JACK", "JST",
        "PH-SM", "SIP2P", "POGO", "REED", "TESTPOINT", "FIDUCIAL", "MOUNTING",
        "PINHEADER", "SOLDERPAD"
    )
    if any(kw in pkg_up for kw in keywords) or any(kw in val_up for kw in keywords) or any(kw in type_up for kw in keywords):
        return True
    return False


def _sort_key_ref(ref_des: str) -> Tuple[str, int, str]:
    prefix = "".join(ch for ch in ref_des if ch.isalpha())
    digits = "".join(ch for ch in ref_des if ch.isdigit())
    num = int(digits) if digits else 9999
    return (prefix, num, ref_des)


def _sort_key_pin(pin: Pin) -> Tuple[int, str]:
    return (int(pin.number) if pin.number.isdigit() else 9999, pin.number)


def _resolve_pin_name(pin: Pin, prof: Optional[Any]) -> str:
    p_name = pin.name if (pin.name and pin.name != pin.number) else ""
    if not p_name and prof and getattr(prof, "pin_map", None):
        mapped = prof.pin_map.get(str(pin.number))
        if mapped:
            p_name = str(mapped)
    return p_name or pin.number


def _format_peer_connections(comp_ref: str, net_name: str, graph: SchematicGraph, max_items: int = 8) -> str:
    """Lists other component pins connected to `net_name` along with their component values."""
    if not net_name or net_name.upper() in ("NC", "UNCONNECTED", ""):
        return "-"
    net_obj = graph.get_net(net_name)
    if not net_obj:
        return "-"

    peers: List[str] = []
    for p in net_obj.pins:
        if p.component_ref == comp_ref:
            continue
        other_comp = graph.get_component(p.component_ref)
        other_val = f" ({other_comp.value})" if (other_comp and other_comp.value) else ""
        p_label = f"{p.name}" if (p.name and p.name != p.number) else f"Pin{p.number}"
        peers.append(f"{p.component_ref}.{p_label}{other_val}")

    if not peers:
        return "-"
    peers.sort()
    if len(peers) > max_items:
        return ", ".join(peers[:max_items]) + f" (+{len(peers) - max_items} more)"
    return ", ".join(peers)


def _find_ground_nets(graph: SchematicGraph) -> List[str]:
    gnd_nets = [n.name for n in graph.nets.values() if n.is_ground]
    if "GND" not in gnd_nets and graph.get_net("GND"):
        gnd_nets.append("GND")
    return gnd_nets or ["GND"]


def _find_caps_to_ground(net_name: str, graph: SchematicGraph) -> List[Component]:
    if not net_name or net_name.upper() in ("NC", "UNCONNECTED", ""):
        return []
    gnd_nets = _find_ground_nets(graph)
    if net_name in gnd_nets:
        return []
    seen = set()
    caps: List[Component] = []
    for gnd in gnd_nets:
        for c in graph.find_capacitors_between(net_name, gnd):
            if c.ref_des not in seen:
                seen.add(c.ref_des)
                caps.append(c)
    caps.sort(key=lambda c: _sort_key_ref(c.ref_des))
    return caps


def generate_decoupling_proximity_section(
    comp: Component,
    graph: SchematicGraph,
    parts_manager: Optional[PartsManager] = None
) -> List[str]:
    """Generates factual pad-to-pad physical PCB decoupling proximity telemetry for an IC or MCU."""
    lines: List[str] = []
    prof = parts_manager.find_profile(comp.lcsc_id or "", comp.value or "") if parts_manager else None
    gnd_nets = set(_find_ground_nets(graph))

    candidate_pins: List[Pin] = []
    seen_pin_nums = set()

    # 1. Include any pins explicitly listed as power_pins in cached PartProfile
    if prof and getattr(prof, "power_pins", None):
        for p_spec in prof.power_pins:
            num = str(p_spec.get("pin", ""))
            name = str(p_spec.get("name", "")).upper()
            p = comp.get_pin(num) or (comp.get_pin_by_name(name) if name else None)
            if p and p.number not in seen_pin_nums and p.net not in gnd_nets:
                candidate_pins.append(p)
                seen_pin_nums.add(p.number)

    # 2. Include any non-ground pin whose pin name indicates supply/reference OR whose connected net has capacitors to GND
    supply_pin_tokens = ("VDD", "VCC", "VIN", "VOUT", "VBAT", "VS", "V+", "AVDD", "DVDD", "VREF", "VCAP")
    for pin in sorted(comp.pins.values(), key=_sort_key_pin):
        if pin.number in seen_pin_nums:
            continue
        net_name = pin.net or ""
        net_obj = graph.get_net(net_name) if net_name else None
        p_name_up = _resolve_pin_name(pin, prof).upper()

        if net_name in gnd_nets or (net_obj and net_obj.is_ground) or p_name_up in ("GND", "VSS", "AGND", "PGND", "0V"):
            continue

        rail_caps = _find_caps_to_ground(net_name, graph)
        is_supply_pin = any(tok in p_name_up for tok in supply_pin_tokens) or bool(net_obj and net_obj.is_power)

        if is_supply_pin or len(rail_caps) > 0:
            candidate_pins.append(pin)
            seen_pin_nums.add(pin.number)

    if not candidate_pins:
        return lines

    lines.append("#### Physical PCB Decoupling Proximity Telemetry")

    if not graph.pcb_open or not graph.pcb_components:
        lines.append("*PCB layout geometry not present in payload (open the PCB tab in EasyEDA Pro to capture pad-to-pad physical coordinates).*")
        lines.append("")
        return lines

    lines.append("| IC Pin | Net | Nearest PCB Cap (Pad-to-Pad) | Distance (mm) | Cap Value | PCB Layer | Schematic-Closest Cap | All Caps on Net (Pad-to-Pad mm) |")
    lines.append("| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |")

    pcb_ic = graph.get_pcb_component(comp.ref_des)

    for pin in sorted(candidate_pins, key=_sort_key_pin):
        p_name = _resolve_pin_name(pin, prof)
        pin_label = f"Pin {pin.number} ({p_name})" if p_name != pin.number else f"Pin {pin.number}"
        net_name = pin.net or "NC"
        rail_caps = _find_caps_to_ground(net_name, graph)

        if not rail_caps:
            lines.append(f"| {pin_label} | {net_name} | None | - | - | - | None | None connected between `{net_name}` and GND |")
            continue

        ic_x, ic_y = (0.0, 0.0)
        ic_layer = 1
        if pcb_ic:
            ic_layer = pcb_ic.layer
            ic_pad = pcb_ic.get_pad(pin.number) or pcb_ic.get_pad_on_net(net_name)
            if ic_pad:
                ic_x, ic_y = ic_pad.x, ic_pad.y
            else:
                ic_x, ic_y = pcb_ic.x, pcb_ic.y

        cap_distances: List[Tuple[Component, float, int]] = []
        for c in rail_caps:
            pcb_c = graph.get_pcb_component(c.ref_des)
            if pcb_c:
                c_pad = pcb_c.get_pad_on_net(net_name)
                c_x = c_pad.x if c_pad else pcb_c.x
                c_y = c_pad.y if c_pad else pcb_c.y
                c_layer = pcb_c.layer
                raw_dist = math.sqrt((c_x - ic_x) ** 2 + (c_y - ic_y) ** 2)
                # EasyEDA Pro PCB canvas coordinates > 50 are in mils (1 mil = 0.0254 mm)
                dist_mm = raw_dist * 0.0254 if raw_dist > 50.0 else raw_dist
                cap_distances.append((c, dist_mm, c_layer))

        if not cap_distances:
            cap_names = ", ".join(f"{c.ref_des} ({c.value})" for c in rail_caps)
            lines.append(f"| {pin_label} | {net_name} | Unplaced on PCB | - | - | - | - | {cap_names} |")
            continue

        cap_distances.sort(key=lambda item: item[1])
        nearest_c, nearest_dist, cap_layer = cap_distances[0]

        # Schematic-closest capacitor on the same rail (if schematic coordinates exist)
        sch_intent_label = "-"
        if comp.sch_x is not None and comp.sch_y is not None and (comp.sch_x != 0 or comp.sch_y != 0):
            sch_candidates: List[Tuple[Component, float]] = []
            for c in rail_caps:
                if c.sch_x is not None and c.sch_y is not None and (c.sch_x != 0 or c.sch_y != 0):
                    d_sch = math.sqrt((c.sch_x - comp.sch_x) ** 2 + (c.sch_y - comp.sch_y) ** 2)
                    sch_candidates.append((c, d_sch))
            if sch_candidates:
                sch_candidates.sort(key=lambda item: item[1])
                sch_c = sch_candidates[0][0]
                sch_pcb_dist = next((d for c_item, d, _ in cap_distances if c_item.ref_des == sch_c.ref_des), None)
                if sch_pcb_dist is not None:
                    sch_intent_label = f"{sch_c.ref_des} ({sch_pcb_dist:.2f} mm on PCB)"
                else:
                    sch_intent_label = sch_c.ref_des

        layer_label = f"L{cap_layer} (Same as IC L{ic_layer})" if cap_layer == ic_layer else f"L{cap_layer} (IC on L{ic_layer})"
        all_caps_str = ", ".join(
            f"{c_item.ref_des} ({c_item.value or '?'} @ {d:.2f} mm)"
            for c_item, d, _ in cap_distances[:6]
        )
        if len(cap_distances) > 6:
            all_caps_str += f" (+{len(cap_distances) - 6} more)"

        lines.append(
            f"| {pin_label} | {net_name} | {nearest_c.ref_des} | {nearest_dist:.2f} mm | {nearest_c.value or '-'} | {layer_label} | {sch_intent_label} | {all_caps_str} |"
        )

    lines.append("")
    return lines


def _render_ic_block(
    comp: Component,
    graph: SchematicGraph,
    parts_manager: PartsManager
) -> List[str]:
    """Renders factual metadata, pin-to-net table, and PCB decoupling proximity table for an IC or MCU."""
    lines: List[str] = []
    prof = parts_manager.find_profile(comp.lcsc_id or "", comp.value or "")
    val_display = comp.value or (prof.part_number if prof else "Unlabeled")
    desc = getattr(prof, "description", "") if prof else ""
    if not desc and prof and getattr(prof, "part_type", ""):
        desc = prof.part_type
    header_suffix = f" ({desc})" if desc else ""

    lines.append(f"### {comp.ref_des}: {val_display}{header_suffix}")

    meta_items: List[str] = []
    if comp.package:
        meta_items.append(f"**Package:** `{comp.package}`")
    if comp.lcsc_id:
        meta_items.append(f"**LCSC ID:** `{comp.lcsc_id}`")
    if prof:
        meta_items.append(f"**Cached Profile:** `{prof.part_number}` (`{prof.part_type}`)")
    else:
        meta_items.append("**Cached Profile:** `None`")
    if comp.datasheet:
        meta_items.append(f"**Datasheet:** [{comp.datasheet}]({comp.datasheet})")
    lines.append("* " + " | ".join(meta_items))

    if prof:
        if getattr(prof, "voltage_limits", None):
            v_str = ", ".join(f"{k}={v}" for k, v in prof.voltage_limits.items())
            lines.append(f"* **Profile Voltage Specs:** `{v_str}`")
        if getattr(prof, "address_base", None) or getattr(prof, "i2c_addresses", None):
            addr_info = []
            if getattr(prof, "address_base", None):
                addr_info.append(f"base={prof.address_base}")
            if getattr(prof, "address_pins", None):
                addr_info.append(f"pins={','.join(prof.address_pins)}")
            if getattr(prof, "i2c_addresses", None):
                addr_info.append(f"map={prof.i2c_addresses}")
            lines.append(f"* **Profile I2C Addressing:** `{'; '.join(addr_info)}`")
        if getattr(prof, "notes", None):
            for note in prof.notes:
                lines.append(f"* **Profile Note:** {note}")

    if comp.pins:
        lines.append("")
        lines.append("| Pin # | Pin Name | Connected Net | Capacitors to GND on Net | Peer Connections on Net |")
        lines.append("| :--- | :--- | :--- | :--- | :--- |")
        for pin in sorted(comp.pins.values(), key=_sort_key_pin):
            p_name = _resolve_pin_name(pin, prof)
            net_name = pin.net or "NC"
            caps = _find_caps_to_ground(net_name, graph)
            cap_str = ", ".join(f"{c.ref_des} ({c.value or '?'})" for c in caps[:4]) if caps else "-"
            if len(caps) > 4:
                cap_str += f" (+{len(caps) - 4} more)"
            peers_str = _format_peer_connections(comp.ref_des, net_name, graph)
            lines.append(f"| {pin.number} | {p_name} | {net_name} | {cap_str} | {peers_str} |")
        lines.append("")

    lines.extend(generate_decoupling_proximity_section(comp, graph, parts_manager))
    return lines


def generate_schematic_report(graph: SchematicGraph, parts_manager: Optional[PartsManager] = None) -> str:
    """
    Formats a 100% factual, circuit-agnostic engineering telemetry and PCB proximity report.
    Contains zero hardcoded component/net judgments or automated pass/fail badges.
    """
    if parts_manager is None:
        parts_manager = PartsManager()

    md: List[str] = []
    title = graph.project_name or "Untitled Board"
    md.append(f"# Schematic & PCB Telemetry Report: {title}")

    meta_info: List[str] = []
    if getattr(graph, "source_path", None):
        meta_info.append(f"**Source:** `{graph.source_path}`")
    elif graph.project_name:
        meta_info.append(f"**Project:** `{graph.project_name}`")
    if getattr(graph, "bom_path", None):
        meta_info.append(f"**BOM:** `{graph.bom_path}`")
    meta_info.append(f"**Components:** {len(graph.components)}")
    meta_info.append(f"**Nets:** {len(graph.nets)}")
    meta_info.append(f"**PCB Geometry Captured:** `{'Yes' if (graph.pcb_open and graph.pcb_components) else 'No'}`")
    md.append(" | ".join(meta_info))
    md.append("")

    # Categorize components
    diodes_and_leds: List[Component] = []
    transistors: List[Component] = []
    mcus: List[Component] = []
    ics: List[Component] = []
    crystals: List[Component] = []
    connectors: List[Component] = []
    unprofiled_active: List[Component] = []

    for comp in sorted(graph.components.values(), key=lambda c: _sort_key_ref(c.ref_des)):
        if is_connector_or_mechanical(comp):
            connectors.append(comp)
            continue

        ref_up = comp.ref_des.upper()
        c_type = (comp.comp_type or "").upper()
        prof = parts_manager.find_profile(comp.lcsc_id or "", comp.value or "")
        prof_type = (prof.part_type.upper() if (prof and prof.part_type) else "")

        if ref_up.startswith(("R", "C", "L", "FB")) and c_type in ("RESISTOR", "CAPACITOR", "INDUCTOR", "FERRITE_BEAD"):
            continue

        if ref_up.startswith(("Y", "X", "XTAL")) or c_type == "CRYSTAL":
            crystals.append(comp)
            continue

        if ref_up.startswith(("D", "LED", "TVS", "ZD", "CR")) or c_type in ("DIODE", "LED") or prof_type in ("DIODE", "LED", "SCHOTTKY", "ZENER", "TVS", "TVS_ARRAY"):
            diodes_and_leds.append(comp)
            if not prof and comp.lcsc_id:
                unprofiled_active.append(comp)
            continue

        if ref_up.startswith(("Q", "VT", "TR")) or "BJT" in c_type or "MOSFET" in c_type or c_type == "TRANSISTOR" or "BJT" in prof_type or "MOSFET" in prof_type:
            transistors.append(comp)
            if not prof and comp.lcsc_id:
                unprofiled_active.append(comp)
            continue

        if ref_up.startswith(("U", "IC")) or "IC" in c_type or "MCU" in c_type:
            if not prof and comp.lcsc_id:
                unprofiled_active.append(comp)
            is_mcu = (
                prof_type == "MCU"
                or c_type == "MCU"
                or len(comp.pins) >= 20
            )
            if is_mcu:
                mcus.append(comp)
            else:
                ics.append(comp)
            continue

    # 0. Board-Level Design Notes (Read FIRST before BOM / part profiling)
    md.append("## 0. Board Design Notes (From EasyEDA Pro Schematic)")
    notes_text = (getattr(graph, "board_design_notes", "") or "").strip()
    if notes_text:
        md.append("```text")
        md.append(notes_text)
        md.append("```")
    else:
        md.append("*No board design notes recorded in schematic (no `DESIGN NOTES:` text block found).*")
    md.append("")
    md.append("---")
    md.append("")

    # 0.5 Unprofiled Active Component Inventory (for JIT Part Profile Caching)
    md.append("## 0.5 Active Component Profile Inventory")
    if not unprofiled_active:
        md.append("All active components (`D*`, `Q*`, `U*`) with LCSC IDs have cached electrical profiles in `parts_cache/`.")
    else:
        md.append("The following active components do not yet have a cached profile in `parts_cache/<LCSC_ID>.json`:")
        md.append("")
        md.append("| Designator | Value / MPN | Package | LCSC ID | Datasheet |")
        md.append("| :--- | :--- | :--- | :--- | :--- |")
        for c in unprofiled_active:
            ds = f"[Link]({c.datasheet})" if c.datasheet else "-"
            md.append(f"| {c.ref_des} | {c.value or '-'} | {c.package or '-'} | `{c.lcsc_id}` | {ds} |")
    md.append("")
    md.append("---")
    md.append("")

    # 1. Diodes, LEDs & Protection Devices
    md.append("## 1. Diodes, LEDs & Protection Devices (Pin & Net Telemetry)")
    if not diodes_and_leds:
        md.append("*No diodes, LEDs, or protection arrays identified.*")
    else:
        md.append("| Designator | Value / MPN | Package | LCSC ID | Profile Type | Pin Connections (`Pin # (Name) -> Net`) | Peer Connections on Nets |")
        md.append("| :--- | :--- | :--- | :--- | :--- | :--- | :--- |")
        for comp in diodes_and_leds:
            prof = parts_manager.find_profile(comp.lcsc_id or "", comp.value or "")
            p_type = prof.part_type if (prof and prof.part_type) else comp.comp_type
            val_str = comp.value or (prof.part_number if prof else "-")
            pin_strs: List[str] = []
            peer_strs: List[str] = []
            for pin in sorted(comp.pins.values(), key=_sort_key_pin):
                p_name = _resolve_pin_name(pin, prof)
                net_name = pin.net or "NC"
                pin_strs.append(f"Pin {pin.number} ({p_name}) -> `{net_name}`")
                peers = _format_peer_connections(comp.ref_des, net_name, graph, max_items=4)
                if peers != "-":
                    peer_strs.append(f"`{net_name}`: {peers}")
            md.append(
                f"| {comp.ref_des} | {val_str} | {comp.package or '-'} | {comp.lcsc_id or '-'} | {p_type} | {'; '.join(pin_strs) or '-'} | {' / '.join(peer_strs) or '-'} |"
            )
    md.append("")

    # 2. Transistors & Switching FETs
    md.append("## 2. Transistors & Switching FETs (Pin & Net Telemetry)")
    if not transistors:
        md.append("*No transistors or switching FETs identified.*")
    else:
        md.append("| Designator | Value / MPN | Package | LCSC ID | Profile Type | Pin Connections (`Pin # (Role) -> Net`) | Peer Connections per Pin Net |")
        md.append("| :--- | :--- | :--- | :--- | :--- | :--- | :--- |")
        for comp in transistors:
            prof = parts_manager.find_profile(comp.lcsc_id or "", comp.value or "")
            p_type = prof.part_type if (prof and prof.part_type) else comp.comp_type
            val_str = comp.value or (prof.part_number if prof else "-")
            pin_strs = []
            peer_strs = []
            for pin in sorted(comp.pins.values(), key=_sort_key_pin):
                p_name = _resolve_pin_name(pin, prof)
                net_name = pin.net or "NC"
                pin_strs.append(f"Pin {pin.number} ({p_name}) -> `{net_name}`")
                peers = _format_peer_connections(comp.ref_des, net_name, graph, max_items=5)
                if peers != "-":
                    peer_strs.append(f"Pin {pin.number} (`{net_name}`): {peers}")
            md.append(
                f"| {comp.ref_des} | {val_str} | {comp.package or '-'} | {comp.lcsc_id or '-'} | {p_type} | {'; '.join(pin_strs) or '-'} | {' / '.join(peer_strs) or '-'} |"
            )
    md.append("")

    # 3. Integrated Circuits, Regulators, Sensors & Peripherals
    md.append("## 3. Integrated Circuits, Regulators & Peripherals")
    if not ics:
        md.append("*No discrete ICs, regulators, or peripherals identified.*")
        md.append("")
    else:
        for comp in ics:
            md.extend(_render_ic_block(comp, graph, parts_manager))

    # 4. Microcontrollers & Crystal Oscillators
    md.append("## 4. Microcontrollers & Clock Sources")
    if not mcus and not crystals:
        md.append("*No microcontrollers or crystal oscillators identified.*")
        md.append("")
    else:
        for comp in mcus:
            md.extend(_render_ic_block(comp, graph, parts_manager))

        if crystals:
            md.append("### Crystal / Oscillator Connections")
            md.append("| Designator | Value / MPN | Package | LCSC ID | Pin Connections (`Pin # (Name) -> Net`) | Load Capacitors to GND | Peer Connections on Nets |")
            md.append("| :--- | :--- | :--- | :--- | :--- | :--- | :--- |")
            for comp in crystals:
                prof = parts_manager.find_profile(comp.lcsc_id or "", comp.value or "")
                pin_strs = []
                cap_strs = []
                peer_strs = []
                for pin in sorted(comp.pins.values(), key=_sort_key_pin):
                    p_name = _resolve_pin_name(pin, prof)
                    net_name = pin.net or "NC"
                    pin_strs.append(f"Pin {pin.number} ({p_name}) -> `{net_name}`")
                    caps = _find_caps_to_ground(net_name, graph)
                    if caps:
                        cap_strs.append(f"`{net_name}`: " + ", ".join(f"{c.ref_des} ({c.value or '?'})" for c in caps))
                    peers = _format_peer_connections(comp.ref_des, net_name, graph, max_items=4)
                    if peers != "-":
                        peer_strs.append(f"`{net_name}`: {peers}")
                md.append(
                    f"| {comp.ref_des} | {comp.value or '-'} | {comp.package or '-'} | {comp.lcsc_id or '-'} | {'; '.join(pin_strs) or '-'} | {'; '.join(cap_strs) or '-'} | {' / '.join(peer_strs) or '-'} |"
                )
            md.append("")

    # 5. Connectors & Mechanical Interfaces
    if connectors:
        md.append("## 5. Connectors, Headers & Board Interfaces")
        md.append("| Designator | Value / Description | Package | LCSC ID | Pin-to-Net Connections |")
        md.append("| :--- | :--- | :--- | :--- | :--- |")
        for comp in connectors:
            pin_strs = [
                f"Pin {p.number} -> `{p.net or 'NC'}`"
                for p in sorted(comp.pins.values(), key=_sort_key_pin)
            ]
            md.append(
                f"| {comp.ref_des} | {comp.value or '-'} | {comp.package or '-'} | {comp.lcsc_id or '-'} | {'; '.join(pin_strs) or '-'} |"
            )
        md.append("")

    return "\n".join(md)
