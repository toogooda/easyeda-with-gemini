from __future__ import annotations
import json
import re
import sys
import threading
import time
import urllib.request
import uuid
from http.server import HTTPServer, ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from .models import SchematicGraph, PcbPad, PcbComponent, Component, Pin
from .parser import parse_schematic_json, parse_protel_netlist
from .datasheet_extractor import parse_bom, merge_bom_into_graph
from .parts_manager import PartsManager
from .reporter import generate_schematic_report

# Global live state & on-demand pull synchronization
_LAST_LIVE_GRAPH: Optional[SchematicGraph] = None
_LAST_LIVE_REPORT: Optional[str] = None
_CACHE_REPORT_FILE = Path(__file__).resolve().parents[2] / "parts_cache" / ".last_live_report.md"
_CACHE_PAYLOAD_FILE = Path(__file__).resolve().parents[2] / "parts_cache" / ".last_raw_payload.json"
_STALE_REPORT_FILE = Path(__file__).resolve().parents[2] / "parts_cache" / ".stale_live_report.md"
_STALE_PAYLOAD_FILE = Path(__file__).resolve().parents[2] / "parts_cache" / ".stale_raw_payload.json"


def archive_stale_payload() -> None:
    """
    Archives pre-existing cached payload and report files from prior sessions
    to .stale_raw_payload.json and .stale_live_report.md, resetting in-memory session graph.
    """
    global _LAST_LIVE_GRAPH, _LAST_LIVE_REPORT
    _LAST_LIVE_GRAPH = None
    _LAST_LIVE_REPORT = None
    try:
        if _CACHE_PAYLOAD_FILE.exists():
            _CACHE_PAYLOAD_FILE.replace(_STALE_PAYLOAD_FILE)
    except Exception:
        pass
    try:
        if _CACHE_REPORT_FILE.exists():
            _CACHE_REPORT_FILE.replace(_STALE_REPORT_FILE)
    except Exception:
        pass


_PULL_LOCK = threading.Lock()
_ACTIVE_PULL_CMD: Optional[Dict[str, Any]] = None
_PENDING_COMMANDS: Dict[str, Dict[str, Any]] = {}
_LAST_POLL_TIME: float = 0.0
_ACTIVE_SERVER_PORT: Optional[int] = None


def _evict_expired_locked() -> None:
    """Evicts expired pull and write commands. Caller must hold _PULL_LOCK."""
    global _ACTIVE_PULL_CMD
    now = time.monotonic()
    if _ACTIVE_PULL_CMD is not None and now > _ACTIVE_PULL_CMD["deadline"]:
        _ACTIVE_PULL_CMD = None
    expired_ids = [
        cid for cid, entry in _PENDING_COMMANDS.items()
        if now > entry["deadline"]
    ]
    for cid in expired_ids:
        _PENDING_COMMANDS.pop(cid, None)


def _extract_board_notes_from_dict(data: Dict[str, Any]) -> str:
    raw_notes = data.get("board_design_notes", "")
    if isinstance(raw_notes, list):
        parts = []
        for item in raw_notes:
            if isinstance(item, dict):
                txt = str(item.get("content") or item.get("text") or "").strip()
            else:
                txt = str(item or "").strip()
            if txt:
                parts.append(txt)
        return "\n\n".join(parts)
    return str(raw_notes or "").strip()


def _build_graph_from_payload(raw_text: str) -> SchematicGraph:
    """Parses raw payload text (JSON or Protel) into a SchematicGraph with BOM enrichment."""
    stripped = raw_text.strip()
    if stripped.startswith("{") or stripped.startswith("[{"):
        data = json.loads(stripped)
        if isinstance(data, dict) and "netlist_text" in data:
            graph = parse_protel_netlist(data["netlist_text"])
            if "project_name" in data:
                graph.project_name = data["project_name"]
            graph.source_path = f"EasyEDA Pro Live Bridge ({data.get('project_name', 'Active Session')})"
            if "bom_data" in data and isinstance(data["bom_data"], dict):
                merge_bom_into_graph(graph, data["bom_data"])
                graph.bom_path = "Live Session BOM"
            if "bom_csv" in data and isinstance(data["bom_csv"], str) and data["bom_csv"].strip():
                try:
                    merge_bom_into_graph(graph, parse_bom(data["bom_csv"]))
                    graph.bom_path = "Live Session BOM"
                except Exception:
                    pass
        else:
            graph = parse_schematic_json(data)
            graph.source_path = "EasyEDA Pro Live Bridge (JSON Payload)"

        if isinstance(data, dict):
            if "board_design_notes" in data and not graph.board_design_notes:
                graph.board_design_notes = _extract_board_notes_from_dict(data)
            if "bom_data" in data and isinstance(data["bom_data"], dict):
                merge_bom_into_graph(graph, data["bom_data"])
                graph.bom_path = "Live Session BOM"
            graph.sch_open = bool(data.get("sch_open", False))
            graph.pcb_open = bool(data.get("pcb_open", False))
            if "pcb_components" in data and isinstance(data["pcb_components"], list):
                from .parser import infer_component_type
                for p_comp in data["pcb_components"]:
                    if isinstance(p_comp, dict) and "ref_des" in p_comp:
                        ref_des = str(p_comp["ref_des"])
                        pcb_c = PcbComponent(
                            ref_des=ref_des,
                            x=float(p_comp.get("x", 0.0)),
                            y=float(p_comp.get("y", 0.0)),
                            layer=int(p_comp.get("layer", 1)),
                            rotation=float(p_comp.get("rotation", 0.0)),
                        )
                        for pad in p_comp.get("pads", []):
                            if isinstance(pad, dict) and "pad_number" in pad:
                                p_pad = PcbPad(
                                    pad_number=str(pad["pad_number"]),
                                    net=str(pad.get("net", "")),
                                    x=float(pad.get("x", pcb_c.x)),
                                    y=float(pad.get("y", pcb_c.y)),
                                )
                                pcb_c.pads[p_pad.pad_number] = p_pad
                        graph.pcb_components[pcb_c.ref_des] = pcb_c

                        p_val = str(p_comp.get("value", "") or "")
                        p_pkg = str(p_comp.get("package", "") or "")
                        p_lcsc = str(p_comp.get("lcsc_id", "") or "")
                        if ref_des not in graph.components:
                            comp = Component(
                                ref_des=ref_des,
                                value=p_val,
                                package=p_pkg,
                                lcsc_id=p_lcsc or None,
                                comp_type=infer_component_type(ref_des, p_val, p_lcsc, p_pkg),
                            )
                            graph.add_component(comp)
                        else:
                            comp = graph.components[ref_des]
                            if not comp.value and p_val:
                                comp.value = p_val
                            if not comp.package and p_pkg:
                                comp.package = p_pkg
                            if not comp.lcsc_id and p_lcsc:
                                comp.lcsc_id = p_lcsc
                            comp.comp_type = infer_component_type(comp.ref_des, comp.value, comp.lcsc_id or "", comp.package)

            # Enrich component pins and nets from PCB pads when schematic pins/nets are missing
            pm = PartsManager()
            for ref_des, comp in graph.components.items():
                if ref_des in graph.pcb_components:
                    pcb_c = graph.pcb_components[ref_des]
                    if not comp.pins and pcb_c.pads:
                        for pad in pcb_c.pads.values():
                            pin = Pin(
                                number=pad.pad_number,
                                name=pad.pad_number,
                                net=pad.net,
                            )
                            comp.add_pin(pin)
                            graph._register_pin_in_net(pin)
                    elif comp.pins and pcb_c.pads:
                        for pin in comp.pins.values():
                            if not pin.net and pin.number in pcb_c.pads:
                                pad = pcb_c.pads[pin.number]
                                pin.net = pad.net
                                graph._register_pin_in_net(pin)

            # Re-enrich pin functional names from cached PartProfiles if generic
            for ref_des, comp in graph.components.items():
                if comp.lcsc_id:
                    prof = pm.get_profile(comp.lcsc_id)
                    if prof and prof.pin_map:
                        for pin in comp.pins.values():
                            if (pin.name in (pin.number, "", None)) and str(pin.number) in prof.pin_map:
                                pin.name = str(prof.pin_map[str(pin.number)])
    else:
        graph = parse_protel_netlist(stripped)
        graph.source_path = "EasyEDA Pro Live Bridge (Protel Wirelist)"
    return graph


def reevaluate_live_report(pm: Optional[PartsManager] = None) -> Optional[str]:
    """Re-evaluates and returns the schematic report using the active live graph or cached payload and current PartsManager."""
    global _LAST_LIVE_GRAPH, _LAST_LIVE_REPORT
    if pm is None:
        pm = PartsManager()

    target_payload = None
    if _CACHE_PAYLOAD_FILE.exists():
        target_payload = _CACHE_PAYLOAD_FILE
    elif _STALE_PAYLOAD_FILE.exists():
        target_payload = _STALE_PAYLOAD_FILE

    if target_payload is not None:
        try:
            raw_text = target_payload.read_text(encoding="utf-8")
            if raw_text.strip():
                _LAST_LIVE_GRAPH = _build_graph_from_payload(raw_text)
        except Exception:
            pass

    if _LAST_LIVE_GRAPH is not None:
        report = generate_schematic_report(_LAST_LIVE_GRAPH, pm)
        _LAST_LIVE_REPORT = report
        try:
            _CACHE_REPORT_FILE.parent.mkdir(parents=True, exist_ok=True)
            _CACHE_REPORT_FILE.write_text(report, encoding="utf-8")
        except Exception:
            pass
        return report

    if _LAST_LIVE_REPORT:
        return _LAST_LIVE_REPORT
    if _CACHE_REPORT_FILE.exists():
        return _CACHE_REPORT_FILE.read_text(encoding="utf-8")
    if _STALE_REPORT_FILE.exists():
        return _STALE_REPORT_FILE.read_text(encoding="utf-8")
    return None



def _wait_for_in_process_pull(timeout: float = 12.0) -> bool:
    """Queues a uniquely identified pull command with TTL and unconditionally clears it on exit."""
    global _ACTIVE_PULL_CMD
    cmd_id = f"pull_{uuid.uuid4().hex[:12]}"
    ev = threading.Event()
    deadline = time.monotonic() + max(0.1, float(timeout))
    with _PULL_LOCK:
        _evict_expired_locked()
        _ACTIVE_PULL_CMD = {
            "id": cmd_id,
            "deadline": deadline,
            "dispatched_until": 0.0,
            "event": ev,
        }
    try:
        return ev.wait(timeout=timeout)
    finally:
        with _PULL_LOCK:
            if _ACTIVE_PULL_CMD is not None and _ACTIVE_PULL_CMD["id"] == cmd_id:
                _ACTIVE_PULL_CMD = None


def _wait_for_in_process_command(
    command_name: str,
    payload: Dict[str, Any],
    timeout: float = 15.0,
) -> Dict[str, Any]:
    """Queues a uniquely identified write command with TTL and single-dispatch guarantee."""
    cmd_id = f"cmd_{uuid.uuid4().hex[:12]}"
    ev = threading.Event()
    deadline = time.monotonic() + max(0.1, float(timeout))
    entry: Dict[str, Any] = {
        "id": cmd_id,
        "command": command_name,
        "payload": payload,
        "deadline": deadline,
        "dispatched": False,
        "event": ev,
        "result": None,
    }
    with _PULL_LOCK:
        _evict_expired_locked()
        _PENDING_COMMANDS[cmd_id] = entry
    try:
        completed = ev.wait(timeout=timeout)
    finally:
        with _PULL_LOCK:
            popped = _PENDING_COMMANDS.pop(cmd_id, None) or entry

    if completed and isinstance(popped.get("result"), dict):
        return popped["result"]
    return {
        "ok": False,
        "id": cmd_id,
        "error": (
            "Timed out waiting for EasyEDA Pro extension to execute command. "
            "Make sure EasyEDA Pro is open with the Antigravity Reviewer v1.4.0+ extension enabled."
        ),
    }


def ensure_live_receiver_daemon(port: int = 8765) -> bool:
    """Ensures the EasyEDA live receiver is listening on port 8765. If not, spawns it as a background daemon and waits until ready."""
    import socket
    import subprocess
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        if s.connect_ex(('127.0.0.1', port)) == 0:
            return True

    root = Path(__file__).resolve().parents[2]
    cmd = [sys.executable, "-m", "src.easyeda.server", "--live"]
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    try:
        subprocess.Popen(cmd, cwd=str(root), creationflags=creationflags, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(40):
            time.sleep(0.15)
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.settimeout(0.2)
                if s.connect_ex(('127.0.0.1', port)) == 0:
                    return True
    except Exception:
        pass
    return False


def request_live_pull(timeout: float = 12.0, port: int = 8765) -> Optional[str]:
    """
    Initiates an on-demand schematic pull from EasyEDA Pro.
    Works both in-process (binding directly if port is free) and cross-process (via /trigger_pull).
    """
    global _LAST_LIVE_REPORT
    import socket
    target_port = _ACTIVE_SERVER_PORT if _ACTIVE_SERVER_PORT is not None else port

    if _ACTIVE_SERVER_PORT != target_port:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.2)
            port_in_use = (s.connect_ex(("127.0.0.1", target_port)) == 0)
        if not port_in_use:
            try:
                start_live_receiver(port=target_port)
            except Exception:
                pass

    if _ACTIVE_SERVER_PORT == target_port:
        _wait_for_in_process_pull(timeout=timeout)
        return _LAST_LIVE_REPORT

    ensure_live_receiver_daemon(port=target_port)
    # Cross-process: ask the running live receiver daemon on `target_port` to trigger a pull
    for attempt in range(2):
        try:
            url = f"http://127.0.0.1:{target_port}/trigger_pull?timeout={timeout}"
            req = urllib.request.Request(url, method="GET")
            with urllib.request.urlopen(req, timeout=timeout + 3.0) as resp:
                if resp.status == 200:
                    data = json.loads(resp.read().decode("utf-8", errors="replace"))
                    if data.get("report"):
                        _LAST_LIVE_REPORT = data["report"]
                        return _LAST_LIVE_REPORT
        except Exception:
            time.sleep(0.3)
    return None


def _merge_with_previous_payload(new_raw: str) -> str:
    """Preserves PCB components or Schematic coordinates across tab switches in EasyEDA Pro."""
    try:
        new_data = json.loads(new_raw)
        if not isinstance(new_data, dict):
            return new_raw
        prev_file = _CACHE_PAYLOAD_FILE if _CACHE_PAYLOAD_FILE.exists() else (_STALE_PAYLOAD_FILE if _STALE_PAYLOAD_FILE.exists() else None)
        if prev_file is None:
            return new_raw
        prev_data = json.loads(prev_file.read_text(encoding="utf-8"))
        if not isinstance(prev_data, dict):
            return new_raw

        # If PCB tab is not currently focused, retain previously captured pcb_components
        if (not new_data.get("pcb_open") or not new_data.get("pcb_components")) and prev_data.get("pcb_components"):
            new_data["pcb_open"] = True
            new_data["pcb_components"] = prev_data["pcb_components"]

        # If Schematic tab was not read on this pull, preserve previously captured board_design_notes
        if not new_data.get("sch_open") and not new_data.get("board_design_notes") and prev_data.get("board_design_notes"):
            new_data["board_design_notes"] = prev_data["board_design_notes"]
            if prev_data.get("board_design_note_blocks"):
                new_data["board_design_note_blocks"] = prev_data["board_design_note_blocks"]

        # Always preserve previously captured schematic coordinates and pin names if missing on a component
        prev_bom = prev_data.get("bom_data", {}) if isinstance(prev_data.get("bom_data"), dict) else {}
        prev_comps = {
            c["ref_des"]: c
            for c in prev_data.get("components", [])
            if isinstance(c, dict) and "ref_des" in c
        }
        if prev_bom or prev_comps:
            new_data["sch_open"] = new_data.get("sch_open") or prev_data.get("sch_open", True)
            cur_bom = new_data.setdefault("bom_data", {})
            for ref, meta in prev_bom.items():
                if ref not in cur_bom:
                    cur_bom[ref] = meta
                else:
                    if not cur_bom[ref].get("sch_x") and meta.get("sch_x"):
                        cur_bom[ref]["sch_x"] = meta["sch_x"]
                        cur_bom[ref]["sch_y"] = meta.get("sch_y", 0)
                    if not cur_bom[ref].get("pins") and meta.get("pins"):
                        cur_bom[ref]["pins"] = meta["pins"]

            if isinstance(new_data.get("components"), list):
                for comp in new_data["components"]:
                    if not isinstance(comp, dict) or "ref_des" not in comp:
                        continue
                    ref = comp["ref_des"]
                    p_c = prev_comps.get(ref) or prev_bom.get(ref) or {}
                    if not comp.get("sch_x") and p_c.get("sch_x"):
                        comp["sch_x"] = p_c["sch_x"]
                        comp["sch_y"] = p_c.get("sch_y", 0)
                    if not comp.get("pins") and p_c.get("pins"):
                        comp["pins"] = p_c["pins"]
        return json.dumps(new_data)
    except Exception:
        return new_raw


class EasyEDALiveHandler(BaseHTTPRequestHandler):
    """Bidirectional HTTP bridge for the EasyEDA Pro extension over localhost:8765."""

    def _read_body(self) -> str:
        transfer_encoding = self.headers.get("Transfer-Encoding", "").lower()
        if "chunked" in transfer_encoding:
            chunks: List[bytes] = []
            while True:
                line = self.rfile.readline()
                if not line:
                    break
                line_str = line.strip().split(b";")[0]
                if not line_str:
                    continue
                chunk_len = int(line_str, 16)
                if chunk_len == 0:
                    self.rfile.readline()
                    break
                chunks.append(self.rfile.read(chunk_len))
                self.rfile.readline()
            return b"".join(chunks).decode("utf-8", errors="replace")

        content_length = int(self.headers.get("Content-Length", 0))
        if content_length > 0:
            return self.rfile.read(content_length).decode("utf-8", errors="replace")
        return ""

    def do_GET(self):
        global _LAST_POLL_TIME
        if self.path.startswith("/poll"):
            _LAST_POLL_TIME = time.time()
            with _PULL_LOCK:
                _evict_expired_locked()
                now_mono = time.monotonic()
                undispatched_cmd = next(
                    (e for e in _PENDING_COMMANDS.values() if not e.get("dispatched")),
                    None,
                )
                if undispatched_cmd is not None:
                    undispatched_cmd["dispatched"] = True
                    resp_obj: Dict[str, Any] = {
                        "command": undispatched_cmd["command"],
                        "id": undispatched_cmd["id"],
                    }
                    if isinstance(undispatched_cmd.get("payload"), dict):
                        resp_obj.update(undispatched_cmd["payload"])
                elif _ACTIVE_PULL_CMD is not None and now_mono >= _ACTIVE_PULL_CMD.get("dispatched_until", 0.0):
                    _ACTIVE_PULL_CMD["dispatched_until"] = now_mono + 4.0
                    resp_obj = {
                        "command": "pull_schematic",
                        "id": _ACTIVE_PULL_CMD["id"],
                    }
                else:
                    resp_obj = {"command": "idle"}
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(json.dumps(resp_obj).encode("utf-8"))
        elif self.path.startswith("/trigger_pull"):
            wait_sec = 12.0
            if "timeout=" in self.path:
                try:
                    m = re.search(r"timeout=([0-9.]+)", self.path)
                    if m:
                        wait_sec = float(m.group(1))
                except Exception:
                    pass
            pulled = _wait_for_in_process_pull(timeout=wait_sec)
            report = reevaluate_live_report()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(json.dumps({
                "status": "success" if pulled else "cached",
                "pulled_live": pulled,
                "report": report or ""
            }).encode("utf-8"))
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        global _LAST_LIVE_GRAPH, _LAST_LIVE_REPORT, _ACTIVE_PULL_CMD
        if self.path.startswith("/review"):
            post_data = self._read_body()
            try:
                stripped = post_data.strip()
                if not stripped:
                    raise ValueError("Received empty schematic payload from client")
                command_id = None
                try:
                    raw_obj = json.loads(stripped)
                    if isinstance(raw_obj, dict):
                        command_id = raw_obj.get("command_id")
                except Exception:
                    pass
                merged_payload = _merge_with_previous_payload(stripped)
                graph = _build_graph_from_payload(merged_payload)
                has_full_data = bool(
                    graph.nets
                    or graph.pcb_components
                    or '"bridge_diag"' in stripped
                    or command_id
                )
                if has_full_data or _LAST_LIVE_GRAPH is None:
                    try:
                        _CACHE_PAYLOAD_FILE.parent.mkdir(parents=True, exist_ok=True)
                        _CACHE_PAYLOAD_FILE.write_text(merged_payload, encoding="utf-8")
                    except Exception:
                        pass
                    _LAST_LIVE_GRAPH = graph
                    pm = PartsManager()
                    report = reevaluate_live_report(pm)
                else:
                    report = _LAST_LIVE_REPORT

                if has_full_data:
                    with _PULL_LOCK:
                        active = _ACTIVE_PULL_CMD
                        if active is not None and (not command_id or active["id"] == command_id):
                            _ACTIVE_PULL_CMD = None
                            active["event"].set()

                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                response = {
                    "status": "success",
                    "components_count": len(graph.components),
                    "nets_count": len(graph.nets),
                    "report_preview": (report or "")[:500]
                }
                self.wfile.write(json.dumps(response).encode("utf-8"))
            except Exception as e:
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(json.dumps({"status": "error", "message": str(e)}).encode("utf-8"))
        elif self.path.startswith("/command_result"):
            post_data = self._read_body()
            try:
                res_obj = json.loads(post_data.strip() or "{}")
                if not isinstance(res_obj, dict):
                    raise ValueError("Invalid command_result JSON payload")
                cmd_id = str(res_obj.get("id") or "")
                if res_obj.get("ok") and "design_notes" in res_obj:
                    _patch_cached_board_design_notes(str(res_obj.get("design_notes") or ""))
                with _PULL_LOCK:
                    entry = _PENDING_COMMANDS.get(cmd_id)
                    if entry is not None:
                        entry["result"] = res_obj
                        entry["event"].set()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(json.dumps({"status": "ok", "id": cmd_id}).encode("utf-8"))
            except Exception as e:
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(json.dumps({"status": "error", "message": str(e)}).encode("utf-8"))
        elif self.path.startswith("/trigger_command"):
            post_data = self._read_body()
            try:
                req_obj = json.loads(post_data.strip() or "{}")
                if not isinstance(req_obj, dict) or not req_obj.get("command"):
                    raise ValueError("Missing required 'command' field")
                cmd_name = str(req_obj["command"])
                payload = req_obj.get("payload") if isinstance(req_obj.get("payload"), dict) else {}
                timeout_sec = float(req_obj.get("timeout", 15.0))
                result = _wait_for_in_process_command(cmd_name, payload, timeout=timeout_sec)
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(json.dumps(result).encode("utf-8"))
            except Exception as e:
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(json.dumps({"ok": False, "error": str(e)}).encode("utf-8"))
        else:
            self.send_response(404)
            self.end_headers()

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "POST, GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def log_message(self, format, *args):
        # Suppress noisy HTTP request logging to stderr
        pass


def _patch_cached_board_design_notes(notes_text: str) -> None:
    """Updates cached payload and live graph with newly written board design notes."""
    global _LAST_LIVE_GRAPH, _LAST_LIVE_REPORT
    cleaned = str(notes_text or "").strip()
    if _LAST_LIVE_GRAPH is not None:
        _LAST_LIVE_GRAPH.board_design_notes = cleaned
    if _CACHE_PAYLOAD_FILE.exists():
        try:
            payload = json.loads(_CACHE_PAYLOAD_FILE.read_text(encoding="utf-8"))
            if isinstance(payload, dict):
                payload["board_design_notes"] = cleaned
                _CACHE_PAYLOAD_FILE.write_text(json.dumps(payload), encoding="utf-8")
        except Exception:
            pass
    try:
        reevaluate_live_report()
    except Exception:
        pass


def start_live_receiver(port: int = 8765) -> HTTPServer:
    """Starts the background threaded HTTP receiver for EasyEDA Pro live extensions (starts idle)."""
    global _ACTIVE_SERVER_PORT, _ACTIVE_PULL_CMD
    archive_stale_payload()
    with _PULL_LOCK:
        _ACTIVE_PULL_CMD = None
        _PENDING_COMMANDS.clear()
    server = ThreadingHTTPServer(("127.0.0.1", port), EasyEDALiveHandler)
    _ACTIVE_SERVER_PORT = port
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


# ==========================================
# MCP Tool Functions (Callable by Antigravity)
# ==========================================

def audit_schematic(schematic_path: Optional[str] = None, bom_path: Optional[str] = None) -> str:
    """
    Audits an EasyEDA schematic and returns a rendered Markdown report.
    If schematic_path is omitted or 'live', initiates an on-demand live pull from EasyEDA Pro.
    """
    global _LAST_LIVE_REPORT
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    pm = PartsManager()

    if not schematic_path or schematic_path.lower() == "live":
        pulled_report = request_live_pull(timeout=12.0)
        if pulled_report:
            return pulled_report
        report = reevaluate_live_report(pm)
        if report:
            return report
        return "No live schematic received yet from EasyEDA Pro in this session. (Previous session data has been archived to '.stale_raw_payload.json'). Make sure EasyEDA Pro is open with the Antigravity extension enabled, or specify a file path."

    path = Path(schematic_path)
    if not path.exists():
        return f"Error: Schematic file not found: {schematic_path}"

    if path.suffix.lower() in (".tel", ".net"):
        graph = parse_protel_netlist(path)
    else:
        graph = parse_schematic_json(path)

    graph.source_path = str(path)
    if bom_path and Path(bom_path).exists():
        bom_data = parse_bom(bom_path)
        merge_bom_into_graph(graph, bom_data)
        graph.bom_path = str(bom_path)

    report = generate_schematic_report(graph, pm)
    return report


def get_part_profile(lcsc_id: str) -> Dict[str, Any]:
    """Retrieves the cached electrical profile for a part by LCSC ID."""
    pm = PartsManager()
    profile = pm.get_profile(lcsc_id)
    if profile:
        return profile.to_dict()
    return {"status": "not_found", "lcsc_id": lcsc_id}


def list_cached_parts() -> List[str]:
    """Returns a list of all part IDs currently cached in the JIT part library."""
    pm = PartsManager()
    return pm.list_cached_parts()


def save_part_profile(profile_data: Union[Dict[str, Any], str]) -> Dict[str, Any]:
    """Saves or updates a component profile in the local parts cache."""
    pm = PartsManager()
    if isinstance(profile_data, str):
        try:
            profile_data = json.loads(profile_data)
        except Exception as e:
            return {"status": "error", "message": f"Invalid JSON profile data: {e}"}
    if not isinstance(profile_data, dict):
        return {"status": "error", "message": "profile_data must be a dictionary or JSON object"}
    lcsc = profile_data.get("lcsc_part") or profile_data.get("lcsc_id")
    if not lcsc:
        return {"status": "error", "message": "Missing required field 'lcsc_part' (or 'lcsc_id')"}
    profile_data["lcsc_part"] = str(lcsc).strip().upper()
    from .parts_manager import PartProfile
    prof = PartProfile.from_dict(profile_data)
    path = pm.save_profile(prof)
    return {"status": "success", "lcsc_id": prof.lcsc_part, "path": str(path)}


def get_datasheet(lcsc_id: str, url: Optional[str] = None) -> Dict[str, Any]:
    """Downloads and caches a datasheet PDF locally if URL provided, returning cached path."""
    dest = Path(__file__).resolve().parents[2] / "datasheets"
    clean_id = lcsc_id.strip().upper()
    if url:
        from .datasheet_extractor import download_datasheet
        cached = download_datasheet(url, clean_id, dest_dir=dest)
        if cached and cached.exists():
            return {"status": "success", "lcsc_id": clean_id, "file_path": str(cached)}
    local_pdf = dest / f"{clean_id}.pdf"
    if local_pdf.exists():
        return {"status": "success", "lcsc_id": clean_id, "file_path": str(local_pdf)}
    return {"status": "not_found", "lcsc_id": clean_id, "message": "Datasheet not cached and no valid download URL supplied"}


def get_design_notes() -> Dict[str, Any]:
    """Returns the current board-level DESIGN NOTES text from the latest live telemetry session."""
    if _LAST_LIVE_GRAPH is not None:
        return {
            "project_name": _LAST_LIVE_GRAPH.project_name or "",
            "design_notes": _LAST_LIVE_GRAPH.board_design_notes or "",
        }
    target = _CACHE_PAYLOAD_FILE if _CACHE_PAYLOAD_FILE.exists() else (
        _STALE_PAYLOAD_FILE if _STALE_PAYLOAD_FILE.exists() else None
    )
    if target is not None:
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {
                    "project_name": str(data.get("project_name") or ""),
                    "design_notes": _extract_board_notes_from_dict(data),
                }
        except Exception:
            pass
    return {"project_name": "", "design_notes": ""}


def set_design_notes(
    notes: str = "",
    mode: str = "replace",
    timeout_seconds: float = 15.0,
    port: int = 8765,
) -> Dict[str, Any]:
    """
    Creates, updates, appends to, or clears the board-level DESIGN NOTES schematic text block
    in EasyEDA Pro over the unified /poll bridge. Never auto-saves the .epro file.
    """
    import socket

    norm_mode = str(mode or "replace").strip().lower()
    if norm_mode not in ("replace", "append", "clear"):
        return {
            "ok": False,
            "error": f"Invalid mode '{mode}'. Must be one of: 'replace', 'append', 'clear'.",
        }

    notes_str = str(notes or "").strip()
    if norm_mode == "append" and not notes_str:
        return {"ok": False, "error": "Cannot append empty design notes."}
    if norm_mode == "replace" and not notes_str:
        norm_mode = "clear"

    target_port = _ACTIVE_SERVER_PORT if _ACTIVE_SERVER_PORT is not None else port
    if _ACTIVE_SERVER_PORT != target_port:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.2)
            port_in_use = (s.connect_ex(("127.0.0.1", target_port)) == 0)
        if not port_in_use:
            try:
                start_live_receiver(port=target_port)
            except Exception:
                pass

    cmd_payload = {"notes": notes_str, "mode": norm_mode}
    if _ACTIVE_SERVER_PORT == target_port:
        result = _wait_for_in_process_command("set_design_notes", cmd_payload, timeout=timeout_seconds)
    else:
        ensure_live_receiver_daemon(port=target_port)
        url = f"http://127.0.0.1:{target_port}/trigger_command"
        body = json.dumps({
            "command": "set_design_notes",
            "payload": cmd_payload,
            "timeout": timeout_seconds,
        }).encode("utf-8")
        result = {"ok": False, "error": "Could not reach local EasyEDA bridge daemon."}
        try:
            req = urllib.request.Request(
                url,
                data=body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=timeout_seconds + 3.0) as resp:
                if resp.status == 200:
                    result = json.loads(resp.read().decode("utf-8", errors="replace"))
        except Exception as e:
            result = {"ok": False, "error": f"Bridge communication error: {e}"}

    if isinstance(result, dict) and result.get("ok"):
        result.setdefault("reminder", "Press Ctrl+S in EasyEDA Pro to save changes to your .epro file.")
    return result


# ==========================================
# Standard MCP JSON-RPC Stdio Server Loop
# ==========================================

TOOLS = [
    {
        "name": "audit_schematic",
        "description": "Performs a hardware audit on an EasyEDA schematic and returns a detailed Markdown review report with tables and issue summaries.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "schematic_path": {
                    "type": "string",
                    "description": "Path to the schematic export (.json, .tel, or .net) or 'live' for the active EasyEDA editor document."
                },
                "bom_path": {
                    "type": "string",
                    "description": "Optional path to the exported BOM (.xlsx or .csv) for datasheet links and LCSC part numbers."
                }
            }
        }
    },
    {
        "name": "get_part_profile",
        "description": "Returns the cached pinout, decoupling, crystal, and alternate function profile for a component by LCSC part ID.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "lcsc_id": {
                    "type": "string",
                    "description": "The LCSC part number (e.g. C8734, C62973)."
                }
            },
            "required": ["lcsc_id"]
        }
    },
    {
        "name": "save_part_profile",
        "description": "Caches or updates a structured electrical part profile (pinout, power rails, decoupling, I2C addresses) into parts_cache/<LCSC_ID>.json for permanent reuse across future schematic reviews.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "profile_data": {
                    "type": "object",
                    "description": "Structured component profile containing lcsc_part, part_number, part_type, power_pins, pin_map, voltage_limits, etc."
                }
            },
            "required": ["profile_data"]
        }
    },
    {
        "name": "get_datasheet",
        "description": "Downloads and caches a component datasheet PDF locally in datasheets/<LCSC_ID>.pdf or returns the path to an already cached datasheet.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "lcsc_id": {
                    "type": "string",
                    "description": "The LCSC part number (e.g. C22466409, C434726)."
                },
                "url": {
                    "type": "string",
                    "description": "Optional datasheet download URL (from BOM or LCSC)."
                }
            },
            "required": ["lcsc_id"]
        }
    },
    {
        "name": "list_cached_parts",
        "description": "Lists all component part profiles currently cached in the local library.",
        "inputSchema": {
            "type": "object",
            "properties": {}
        }
    },
    {
        "name": "get_design_notes",
        "description": "Returns the board-level DESIGN NOTES text captured from the active EasyEDA Pro schematic.",
        "inputSchema": {
            "type": "object",
            "properties": {}
        }
    },
    {
        "name": "set_design_notes",
        "description": "Creates, replaces, appends to, or clears the board-level DESIGN NOTES schematic text block in EasyEDA Pro (only call after explicit user confirmation; never auto-saves).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "notes": {
                    "type": "string",
                    "description": "Board summary and/or component clarification notes to store in the DESIGN NOTES schematic block."
                },
                "mode": {
                    "type": "string",
                    "enum": ["replace", "append", "clear"],
                    "description": "Write mode: 'replace' (default), 'append', or 'clear'."
                },
                "timeout_seconds": {
                    "type": "number",
                    "description": "Maximum seconds to wait for EasyEDA Pro confirmation (default 15.0)."
                }
            }
        }
    }
]


def run_mcp_server():
    """Runs the MCP server over stdio, also launching the live extension receiver."""
    start_live_receiver(port=8765)

    for line in sys.stdin:
        line_clean = line.strip()
        if not line_clean:
            continue
        try:
            req = json.loads(line_clean)
            method = req.get("method")
            msg_id = req.get("id")

            if method == "initialize":
                res = {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "easyeda-with-gemini", "version": "1.0.0"}
                    }
                }
                sys.stdout.write(json.dumps(res) + "\n")
                sys.stdout.flush()

            elif method == "tools/list":
                res = {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {"tools": TOOLS}
                }
                sys.stdout.write(json.dumps(res) + "\n")
                sys.stdout.flush()

            elif method == "tools/call":
                params = req.get("params", {})
                tool_name = params.get("name")
                args = params.get("arguments", {})

                if tool_name == "audit_schematic":
                    out = audit_schematic(args.get("schematic_path"), args.get("bom_path"))
                    content = [{"type": "text", "text": out}]
                elif tool_name == "get_part_profile":
                    out = get_part_profile(args.get("lcsc_id", ""))
                    content = [{"type": "text", "text": json.dumps(out, indent=2)}]
                elif tool_name == "save_part_profile":
                    out = save_part_profile(args.get("profile_data", {}))
                    content = [{"type": "text", "text": json.dumps(out, indent=2)}]
                elif tool_name == "get_datasheet":
                    out = get_datasheet(args.get("lcsc_id", ""), args.get("url"))
                    content = [{"type": "text", "text": json.dumps(out, indent=2)}]
                elif tool_name == "list_cached_parts":
                    out = list_cached_parts()
                    content = [{"type": "text", "text": json.dumps(out, indent=2)}]
                elif tool_name == "get_design_notes":
                    out = get_design_notes()
                    content = [{"type": "text", "text": json.dumps(out, indent=2)}]
                elif tool_name == "set_design_notes":
                    out = set_design_notes(
                        args.get("notes", ""),
                        args.get("mode", "replace"),
                        float(args.get("timeout_seconds", 15.0)),
                    )
                    content = [{"type": "text", "text": json.dumps(out, indent=2)}]
                else:
                    content = [{"type": "text", "text": f"Unknown tool: {tool_name}"}]

                res = {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {"content": content}
                }
                sys.stdout.write(json.dumps(res) + "\n")
                sys.stdout.flush()

        except Exception as e:
            err_res = {
                "jsonrpc": "2.0",
                "id": req.get("id") if "req" in locals() else None,
                "error": {"code": -32603, "message": str(e)}
            }
            sys.stdout.write(json.dumps(err_res) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    if "--live" in sys.argv:
        server = start_live_receiver(port=8765)
        print("EasyEDA Live Receiver listening on http://127.0.0.1:8765/review...")
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            server.shutdown()
    else:
        run_mcp_server()
