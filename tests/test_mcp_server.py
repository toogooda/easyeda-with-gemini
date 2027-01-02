from pathlib import Path
import json
import urllib.request
import pytest

from src.easyeda.server import (
    audit_schematic,
    reevaluate_live_report,
    get_part_profile,
    save_part_profile,
    get_datasheet,
    list_cached_parts,
    start_live_receiver,
    archive_stale_payload,
    _CACHE_PAYLOAD_FILE,
    _STALE_PAYLOAD_FILE,
    _CACHE_REPORT_FILE,
)

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "test_schematic.json"
REAL_TEL_PATH = Path(__file__).parent / "Netlist_Schematic_2026-10-17.tel"
REAL_BOM_PATH = Path(__file__).parent / "BOM_RemoteNode_Schematic_2026-10-17.xlsx"


def test_audit_schematic_fixture():
    report = audit_schematic(str(FIXTURE_PATH))
    assert isinstance(report, str)
    assert "# Schematic & PCB Telemetry Report: TestBench_Board" in report

    # Check provenance metadata
    assert "**Source:**" in report
    assert "**Components:**" in report
    assert "**Nets:**" in report
    assert "**PCB Geometry Captured:** `No`" in report

    # Pure factual telemetry: zero automated pass/fail judgments or issue summaries
    assert "## Summary of Issues" not in report
    assert "🔴" not in report
    assert "🟡" not in report
    assert "🟢" not in report

    # Check factual section headers in order (Board Design Notes MUST precede Profile Inventory)
    sec0_notes_pos = report.index("## 0. Board Design Notes (From EasyEDA Pro Schematic)")
    sec0_pos = report.index("## 0.5 Active Component Profile Inventory")
    sec1_pos = report.index("## 1. Diodes, LEDs & Protection Devices (Pin & Net Telemetry)")
    sec2_pos = report.index("## 2. Transistors & Switching FETs (Pin & Net Telemetry)")
    sec3_pos = report.index("## 3. Integrated Circuits, Regulators & Peripherals")
    sec4_pos = report.index("## 4. Microcontrollers & Clock Sources")
    assert sec0_notes_pos < sec0_pos < sec1_pos < sec2_pos < sec3_pos < sec4_pos

    # Check key components & nets are exposed factually
    assert "D2" in report
    assert "LED2" in report
    assert "Q2" in report
    assert "U1" in report
    assert "U2" in report
    assert "PA11" in report
    assert "0x48" in report


def test_audit_schematic_real_project():
    if not REAL_TEL_PATH.exists() or not REAL_BOM_PATH.exists():
        pytest.skip("Real project files not found")

    report = audit_schematic(str(REAL_TEL_PATH), str(REAL_BOM_PATH))
    assert isinstance(report, str)
    assert "# Schematic & PCB Telemetry Report:" in report
    assert "**Source:**" in report
    assert "**BOM:**" in report
    assert "## Summary of Issues" not in report
    assert "## 0. Board Design Notes (From EasyEDA Pro Schematic)" in report
    assert "## 0.5 Active Component Profile Inventory" in report
    assert report.index("## 0. Board Design Notes") < report.index("## 0.5 Active Component Profile Inventory")
    assert "## 1. Diodes, LEDs & Protection Devices (Pin & Net Telemetry)" in report
    assert "## 2. Transistors & Switching FETs (Pin & Net Telemetry)" in report
    assert "## 3. Integrated Circuits, Regulators & Peripherals" in report
    assert "## 4. Microcontrollers & Clock Sources" in report

    # Verify factual pin/net connections on real project
    assert "LORASCK" in report
    assert "Ra-01SCH-P" in report
    assert "8MHz" in report
    assert "32.768kHz" in report
    assert "R2" in report or "R4" in report


def test_get_part_profile_and_list():
    parts = list_cached_parts()
    assert "C8734" in parts
    assert "C62973" in parts

    p = get_part_profile("C8734")
    assert p["part_number"] == "STM32F103C8T6"


def test_live_extension_http_receiver():
    # Start live server on port 8766 for testing
    server = start_live_receiver(port=8766)

    # Load fixture data and POST to /review
    with open(FIXTURE_PATH, "r", encoding="utf-8") as f:
        payload_bytes = f.read().encode("utf-8")

    req = urllib.request.Request(
        "http://127.0.0.1:8766/review",
        data=payload_bytes,
        headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=5) as resp:
        assert resp.status == 200
        res_data = json.loads(resp.read().decode("utf-8"))
        assert res_data["status"] == "success"
        assert res_data["components_count"] >= 15

    # Check that reevaluate_live_report now returns the telemetry report
    live_report = reevaluate_live_report()
    assert live_report is not None
    assert "# Schematic & PCB Telemetry Report: TestBench_Board" in live_report

    server.shutdown()


def test_live_extension_netlist_text_payload():
    if not REAL_TEL_PATH.exists():
        pytest.skip("Real tel file not found")

    server = start_live_receiver(port=8767)

    with open(REAL_TEL_PATH, "r", encoding="utf-8") as f:
        tel_text = f.read()

    payload_bytes = json.dumps({
        "project_name": "Live_RemoteNode",
        "netlist_text": tel_text
    }).encode("utf-8")

    req = urllib.request.Request(
        "http://127.0.0.1:8767/review",
        data=payload_bytes,
        headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=5) as resp:
        assert resp.status == 200
        res_data = json.loads(resp.read().decode("utf-8"))
        assert res_data["status"] == "success"
        assert res_data["components_count"] > 0

    live_report = reevaluate_live_report()
    assert live_report is not None
    assert "# Schematic & PCB Telemetry Report: Live_RemoteNode" in live_report

    server.shutdown()


def test_live_extension_chunked_encoding():
    import http.client
    if not REAL_TEL_PATH.exists():
        pytest.skip("Real tel file not found")

    server = start_live_receiver(port=8768)

    with open(REAL_TEL_PATH, "r", encoding="utf-8") as f:
        tel_text = f.read()

    raw_bytes = json.dumps({
        "project_name": "Chunked_RemoteNode",
        "netlist_text": tel_text
    }).encode("utf-8")

    # Encode as HTTP/1.1 chunked stream
    chunked_body = f"{len(raw_bytes):x}\r\n".encode("ascii") + raw_bytes + b"\r\n0\r\n\r\n"

    conn = http.client.HTTPConnection("127.0.0.1", 8768, timeout=5)
    conn.putrequest("POST", "/review?client=localhost")
    conn.putheader("Content-Type", "application/json")
    conn.putheader("Transfer-Encoding", "chunked")
    conn.endheaders()
    conn.send(chunked_body)

    resp = conn.getresponse()
    assert resp.status == 200
    res_data = json.loads(resp.read().decode("utf-8"))
    assert res_data["status"] == "success"
    assert res_data["components_count"] > 0
    conn.close()

    live_report = reevaluate_live_report()
    assert live_report is not None
    assert "# Schematic & PCB Telemetry Report: Chunked_RemoteNode" in live_report

    server.shutdown()


def test_antigravity_initiated_on_demand_pull():
    import threading
    import time
    from src.easyeda.server import request_live_pull

    if not REAL_TEL_PATH.exists():
        pytest.skip("Real tel file not found")

    server = start_live_receiver(port=8769)
    with open(REAL_TEL_PATH, "r", encoding="utf-8") as f:
        tel_text = f.read()

    stop_client = threading.Event()

    def simulated_easyeda_extension():
        while not stop_client.is_set():
            try:
                with urllib.request.urlopen("http://127.0.0.1:8769/poll?client=localhost", timeout=2) as r:
                    data = json.loads(r.read().decode("utf-8"))
                    if data.get("command") == "pull_schematic":
                        payload = json.dumps({
                            "project_name": "OnDemand_Pulled_Board",
                            "netlist_text": tel_text
                        }).encode("utf-8")
                        req = urllib.request.Request(
                            "http://127.0.0.1:8769/review?client=localhost",
                            data=payload,
                            headers={"Content-Type": "application/json"}
                        )
                        urllib.request.urlopen(req, timeout=2).read()
            except Exception:
                pass
            time.sleep(0.1)

    t = threading.Thread(target=simulated_easyeda_extension, daemon=True)
    t.start()
    time.sleep(0.25)  # allow first poll heartbeat

    report = request_live_pull(timeout=3.0, port=8769)
    stop_client.set()
    server.shutdown()

    assert report is not None
    assert "# Schematic & PCB Telemetry Report: OnDemand_Pulled_Board" in report


def test_save_part_profile_and_reload():
    test_data = {
        "lcsc_part": "C999999",
        "part_number": "TEST_LDO_3V3",
        "part_type": "REGULATOR",
        "voltage_limits": {"vout": 3.3},
        "power_pins": [{"pin": "2", "name": "VOUT", "decoupling": "10uF"}],
        "ground_pins": ["1"]
    }
    res = save_part_profile(test_data)
    assert res["status"] == "success"
    assert res["lcsc_id"] == "C999999"

    loaded = get_part_profile("C999999")
    assert loaded["part_number"] == "TEST_LDO_3V3"
    assert loaded["part_type"] == "REGULATOR"

    # Clean up test file from parts_cache
    p_file = Path("parts_cache/C999999.json")
    if p_file.exists():
        p_file.unlink()


def test_zero_suppression_includes_d1_u4_u6_and_pin_tables():
    if not REAL_TEL_PATH.exists() or not REAL_BOM_PATH.exists():
        pytest.skip("Real project files not found")

    report = audit_schematic(str(REAL_TEL_PATH), str(REAL_BOM_PATH))
    # D1 TVS Array included in Section 1
    assert "D1" in report
    assert "SP720ABTG" in report
    assert "TVS_ARRAY" in report

    # U4 and U6 included in Section 3 with factual pin tables
    assert "### U4: HT7350-1" in report
    assert "### U6: HT7333" in report
    assert "| Pin # | Pin Name | Connected Net | Capacitors to GND on Net | Peer Connections on Net |" in report
    assert "| 2 | VIN |" in report
    assert "| 3 | VOUT |" in report


def test_transistor_telemetry_table_exposes_physical_pins():
    if not REAL_TEL_PATH.exists() or not REAL_BOM_PATH.exists():
        pytest.skip("Real project files not found")

    report = audit_schematic(str(REAL_TEL_PATH), str(REAL_BOM_PATH))
    # Section 2 Transistor table header asserts
    assert "## 2. Transistors & Switching FETs (Pin & Net Telemetry)" in report
    assert "Pin Connections (`Pin # (Role) -> Net`)" in report
    assert "Peer Connections per Pin Net" in report

    # Verify Q1 (B772) physical pinout telemetry is explicitly visible
    assert "Q1" in report
    assert "2SB772" in report or "B772" in report
    assert "BJT_PNP" in report
    assert "Pin 1" in report  # Base
    assert "Pin 2" in report  # Collector
    assert "Pin 3" in report  # Emitter


def test_archive_stale_payload_lifecycle():
    # Write a dummy payload
    _CACHE_PAYLOAD_FILE.parent.mkdir(parents=True, exist_ok=True)
    _CACHE_PAYLOAD_FILE.write_text('{"test": "stale_data"}', encoding="utf-8")
    assert _CACHE_PAYLOAD_FILE.exists()

    # Call archive_stale_payload
    archive_stale_payload()

    # Verify original is moved to stale
    assert not _CACHE_PAYLOAD_FILE.exists()
    assert _STALE_PAYLOAD_FILE.exists()

    # Clean up test stale file
    if _STALE_PAYLOAD_FILE.exists():
        _STALE_PAYLOAD_FILE.unlink()


def test_pcb_geometry_ingestion_and_decoupling_proximity():
    from src.easyeda.server import _build_graph_from_payload
    from src.easyeda.reporter import generate_schematic_report
    from src.easyeda.parts_manager import PartsManager

    payload = {
        "project_name": "Decoupling_Proximity_Test",
        "sch_open": True,
        "pcb_open": True,
        "components": [
            {
                "ref_des": "U8",
                "value": "INA226",
                "package": "VSSOP-10",
                "pins": [
                    {"number": "1", "name": "IN+", "net": "SENSE_P"},
                    {"number": "2", "name": "GND", "net": "GND"},
                    {"number": "6", "name": "VS", "net": "3V3"}
                ]
            },
            {
                "ref_des": "C19",
                "value": "100nF",
                "package": "0402",
                "pins": [
                    {"number": "1", "name": "1", "net": "3V3"},
                    {"number": "2", "name": "2", "net": "GND"}
                ]
            },
            {
                "ref_des": "C20",
                "value": "10uF",
                "package": "0805",
                "pins": [
                    {"number": "1", "name": "1", "net": "3V3"},
                    {"number": "2", "name": "2", "net": "GND"}
                ]
            }
        ],
        "bom_data": {
            "U8": {"ref_des": "U8", "value": "INA226", "sch_x": 100.0, "sch_y": 100.0},
            "C19": {"ref_des": "C19", "value": "100nF", "sch_x": 200.0, "sch_y": 100.0},
            "C20": {"ref_des": "C20", "value": "10uF", "sch_x": 105.0, "sch_y": 100.0}
        },
        "pcb_components": [
            {
                "ref_des": "U8",
                "x": 50.0,
                "y": 50.0,
                "layer": 1,
                "rotation": 0.0,
                "pads": [
                    {"pad_number": "2", "net": "GND", "x": 50.0, "y": 52.0},
                    {"pad_number": "6", "net": "3V3", "x": 50.0, "y": 50.0}
                ]
            },
            {
                "ref_des": "C19",
                "x": 51.5,
                "y": 51.0,
                "layer": 1,
                "rotation": 0.0,
                "pads": [
                    {"pad_number": "1", "net": "3V3", "x": 51.5, "y": 51.0},
                    {"pad_number": "2", "net": "GND", "x": 52.5, "y": 51.0}
                ]
            },
            {
                "ref_des": "C20",
                "x": 60.0,
                "y": 60.0,
                "layer": 1,
                "rotation": 0.0,
                "pads": [
                    {"pad_number": "1", "net": "3V3", "x": 60.0, "y": 60.0},
                    {"pad_number": "2", "net": "GND", "x": 62.0, "y": 60.0}
                ]
            }
        ]
    }

    graph = _build_graph_from_payload(json.dumps(payload))
    assert graph.pcb_open is True
    assert "U8" in graph.pcb_components
    assert "C19" in graph.pcb_components
    assert "C20" in graph.pcb_components

    report = generate_schematic_report(graph, PartsManager())

    # Proximity table headers (factual telemetry, zero automated judgments)
    assert "#### Physical PCB Decoupling Proximity Telemetry" in report
    assert "| IC Pin | Net | Nearest PCB Cap (Pad-to-Pad) | Distance (mm) | Cap Value | PCB Layer | Schematic-Closest Cap | All Caps on Net (Pad-to-Pad mm) |" in report

    # Verify U8 pin 6 distance and nearest cap
    assert "Pin 6 (VS)" in report
    assert "3V3" in report
    assert "C19" in report
    assert "1.80 mm" in report
    assert "L1 (Same as IC L1)" in report

    # Verify schematic-closest cap C20 is factually reported alongside its actual PCB distance
    assert "C20 (14.14 mm on PCB)" in report


def test_pcb_not_open_warning():
    from src.easyeda.server import _build_graph_from_payload
    from src.easyeda.reporter import generate_schematic_report
    from src.easyeda.parts_manager import PartsManager

    payload = {
        "project_name": "No_PCB_Test",
        "sch_open": True,
        "pcb_open": False,
        "components": [
            {
                "ref_des": "U8",
                "value": "INA226",
                "pins": [
                    {"number": "2", "name": "GND", "net": "GND"},
                    {"number": "6", "name": "VS", "net": "3V3"}
                ]
            },
            {
                "ref_des": "C19",
                "value": "100nF",
                "pins": [
                    {"number": "1", "name": "1", "net": "3V3"},
                    {"number": "2", "name": "2", "net": "GND"}
                ]
            }
        ]
    }

    graph = _build_graph_from_payload(json.dumps(payload))
    assert graph.pcb_open is False

    report = generate_schematic_report(graph, PartsManager())
    assert "**PCB Geometry Captured:** `No`" in report
    assert "PCB layout geometry not present in payload" in report


def test_board_design_notes_read_first_and_merge_preservation():
    from src.easyeda.server import _build_graph_from_payload, _merge_with_previous_payload
    from src.easyeda.reporter import generate_schematic_report
    from src.easyeda.parts_manager import PartsManager

    sch_payload = {
        "project_name": "Outdoor_Sensor_Node",
        "sch_open": True,
        "pcb_open": False,
        "board_design_notes": "DESIGN NOTES:\nOutdoor enclosure; 5V USB powered.\nU1: Alternate SKU populated on same footprint.",
        "components": [
            {
                "ref_des": "U1",
                "value": "TEST_IC",
                "lcsc_id": "C12345",
                "pins": [{"number": "1", "name": "VDD", "net": "3V3"}]
            }
        ],
    }
    graph = _build_graph_from_payload(json.dumps(sch_payload))
    assert "Outdoor enclosure; 5V USB powered." in graph.board_design_notes

    report = generate_schematic_report(graph, PartsManager())
    notes_pos = report.index("## 0. Board Design Notes (From EasyEDA Pro Schematic)")
    inv_pos = report.index("## 0.5 Active Component Profile Inventory")
    assert notes_pos < inv_pos
    assert "Outdoor enclosure; 5V USB powered." in report
    assert "U1: Alternate SKU populated on same footprint." in report

    # Verify a subsequent PCB-only payload preserves previously captured board_design_notes
    _CACHE_PAYLOAD_FILE.parent.mkdir(parents=True, exist_ok=True)
    _CACHE_PAYLOAD_FILE.write_text(json.dumps(sch_payload), encoding="utf-8")
    try:
        pcb_only = {
            "project_name": "Outdoor_Sensor_Node",
            "sch_open": False,
            "pcb_open": True,
            "pcb_components": [{"ref_des": "U1", "x": 10, "y": 10, "layer": 1, "pads": []}],
            "components": [],
        }
        merged = json.loads(_merge_with_previous_payload(json.dumps(pcb_only)))
        assert "Outdoor enclosure; 5V USB powered." in merged.get("board_design_notes", "")

        # Verify a fresh schematic pull with empty notes clears them (respects user deleting notes)
        cleared_sch = {
            "project_name": "Outdoor_Sensor_Node",
            "sch_open": True,
            "pcb_open": True,
            "board_design_notes": "",
            "components": [],
        }
        merged_cleared = json.loads(_merge_with_previous_payload(json.dumps(cleared_sch)))
        assert merged_cleared.get("board_design_notes", "") == ""
    finally:
        if _CACHE_PAYLOAD_FILE.exists():
            _CACHE_PAYLOAD_FILE.unlink()


def test_poll_starts_idle_and_clears_unconditionally_on_timeout():
    from src.easyeda.server import request_live_pull

    server = start_live_receiver(port=8770)
    try:
        # 1. Server must start strictly idle (never auto-triggering phantom pulls)
        with urllib.request.urlopen("http://127.0.0.1:8770/poll?client=localhost", timeout=2) as r:
            assert json.loads(r.read().decode("utf-8")) == {"command": "idle"}

        # 2. A timed-out pull must unconditionally reset /poll back to idle
        res = request_live_pull(timeout=0.25, port=8770)
        assert res is None

        with urllib.request.urlopen("http://127.0.0.1:8770/poll?client=localhost", timeout=2) as r:
            assert json.loads(r.read().decode("utf-8")) == {"command": "idle"}
    finally:
        server.shutdown()


def test_set_and_get_design_notes_roundtrip_and_validation():
    import threading
    import time
    from src.easyeda.server import get_design_notes, set_design_notes

    # Input validation tests (no server needed)
    bad_mode = set_design_notes("Some note", mode="invalid_mode")
    assert bad_mode["ok"] is False
    assert "Invalid mode" in bad_mode["error"]

    empty_append = set_design_notes("   ", mode="append")
    assert empty_append["ok"] is False

    # End-to-end /poll -> set_design_notes -> /command_result round-trip
    server = start_live_receiver(port=8771)
    stop_client = threading.Event()
    received_commands = []

    def simulated_extension():
        while not stop_client.is_set():
            try:
                with urllib.request.urlopen("http://127.0.0.1:8771/poll?client=localhost", timeout=2) as r:
                    data = json.loads(r.read().decode("utf-8"))
                    if data.get("command") == "set_design_notes":
                        received_commands.append(data)
                        ack = json.dumps({
                            "id": data["id"],
                            "ok": True,
                            "mode": data.get("mode", "replace"),
                            "sheet": "Sheet1",
                            "created": True,
                            "design_notes": "DESIGN NOTES:\n" + data.get("notes", ""),
                        }).encode("utf-8")
                        req = urllib.request.Request(
                            "http://127.0.0.1:8771/command_result?client=localhost",
                            data=ack,
                            headers={"Content-Type": "application/json"},
                        )
                        urllib.request.urlopen(req, timeout=2).read()
            except Exception:
                pass
            time.sleep(0.05)

    t = threading.Thread(target=simulated_extension, daemon=True)
    t.start()
    try:
        # Seed a cached payload so _patch_cached_board_design_notes can patch it
        _CACHE_PAYLOAD_FILE.parent.mkdir(parents=True, exist_ok=True)
        _CACHE_PAYLOAD_FILE.write_text(json.dumps({"project_name": "Notes_Board", "components": []}), encoding="utf-8")

        result = set_design_notes("Outdoor weatherproof sensor board; 5V regulated.", mode="replace", timeout_seconds=3.0, port=8771)
        assert result["ok"] is True
        assert result["created"] is True
        assert "Ctrl+S" in result["reminder"]
        assert len(received_commands) == 1
        assert received_commands[0]["id"].startswith("cmd_")

        # After ACK, /poll must immediately be back to idle
        with urllib.request.urlopen("http://127.0.0.1:8771/poll?client=localhost", timeout=2) as r:
            assert json.loads(r.read().decode("utf-8")) == {"command": "idle"}

        # get_design_notes() must immediately return the newly patched notes
        stored = get_design_notes()
        assert "Outdoor weatherproof sensor board; 5V regulated." in stored["design_notes"]

        # Verify single-dispatch lease: if two pollers query /poll before ACK, only the first receives the write command
        second_poll_responses = []

        def enqueue_and_check():
            set_design_notes("Single dispatch check", mode="replace", timeout_seconds=1.5, port=8771)

        stop_client.set()
        t.join(timeout=1.0)
        writer_thread = threading.Thread(target=enqueue_and_check, daemon=True)
        writer_thread.start()
        time.sleep(0.15)
        with urllib.request.urlopen("http://127.0.0.1:8771/poll?client=localhost", timeout=2) as r1:
            first_resp = json.loads(r1.read().decode("utf-8"))
        with urllib.request.urlopen("http://127.0.0.1:8771/poll?client=localhost", timeout=2) as r2:
            second_resp = json.loads(r2.read().decode("utf-8"))
        second_poll_responses.extend([first_resp, second_resp])
        assert first_resp["command"] == "set_design_notes"
        assert second_resp == {"command": "idle"}
        writer_thread.join(timeout=2.5)
    finally:
        stop_client.set()
        server.shutdown()
        for f in (_CACHE_PAYLOAD_FILE, _CACHE_REPORT_FILE, _STALE_PAYLOAD_FILE):
            if f.exists():
                f.unlink()

