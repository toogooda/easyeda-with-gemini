var edaEsbuildExportName = (() => {
  var __defProp = Object.defineProperty;
  var __getOwnPropDesc = Object.getOwnPropertyDescriptor;
  var __getOwnPropNames = Object.getOwnPropertyNames;
  var __hasOwnProp = Object.prototype.hasOwnProperty;
  var __export = (target, all) => {
    for (var name in all)
      __defProp(target, name, { get: all[name], enumerable: true });
  };
  var __copyProps = (to, from, except, desc) => {
    if (from && typeof from === "object" || typeof from === "function") {
      for (let key of __getOwnPropNames(from))
        if (!__hasOwnProp.call(to, key) && key !== except)
          __defProp(to, key, { get: () => from[key], enumerable: !(desc = __getOwnPropDesc(from, key)) || desc.enumerable });
    }
    return to;
  };
  var __toCommonJS = (mod) => __copyProps(__defProp({}, "__esModule", { value: true }), mod);

  var src_exports = {};
  __export(src_exports, {
    activate: () => activate,
    deactivate: () => deactivate
  });

  const ENDPOINT_URL = "http://127.0.0.1:8765/review?client=localhost";
  const POLL_URL = "http://127.0.0.1:8765/poll?client=localhost";
  const TIMER_ID = "antigravity_mcp_poll_timer";
  let isPolling = false;

  async function extractComponentMetadata() {
    const bomMeta = {};
    let schOpen = false;
    if (typeof eda !== "undefined" && eda.sch_PrimitiveComponent && typeof eda.sch_PrimitiveComponent.getAll === "function") {
      try {
        const comps = await eda.sch_PrimitiveComponent.getAll(undefined, true);
        if (Array.isArray(comps) && comps.length > 0) {
          schOpen = true;
          for (const c of comps) {
            const des = typeof c.getState_Designator === "function" ? c.getState_Designator() : (c.designator || "");
            if (!des) continue;
            const val = typeof c.getState_Value === "function" ? c.getState_Value() : (c.value || c.comment || "");
            const pkg = typeof c.getState_Package === "function" ? c.getState_Package() : (c.package || c.footprint || "");
            const lcsc = typeof c.getState_SupplierId === "function" ? c.getState_SupplierId() : (c.supplierId || c.supplierPart || c.lcscPart || "");
            const sheet = typeof c.getState_Datasheet === "function" ? c.getState_Datasheet() : (c.datasheet || "");
            const x = typeof c.getState_X === "function" ? c.getState_X() : 0;
            const y = typeof c.getState_Y === "function" ? c.getState_Y() : 0;
            bomMeta[des] = {
              ref_des: des,
              value: String(val || ""),
              footprint: typeof pkg === "string" ? pkg : "",
              lcsc_id: String(lcsc || ""),
              datasheet: String(sheet || ""),
              sch_x: x,
              sch_y: y
            };
          }
        }
      } catch (e) {}
    }
    return { bomMeta, schOpen };
  }

  async function extractPcbGeometry() {
    const pcbData = {
      pcb_open: false,
      components: []
    };
    if (typeof eda !== "undefined" && eda.pcb_PrimitiveComponent && typeof eda.pcb_PrimitiveComponent.getAll === "function") {
      try {
        const pcbComps = await eda.pcb_PrimitiveComponent.getAll();
        if (Array.isArray(pcbComps) && pcbComps.length > 0) {
          pcbData.pcb_open = true;
          for (const c of pcbComps) {
            const des = typeof c.getState_Designator === "function" ? c.getState_Designator() : (c.designator || "");
            if (!des) continue;
            const x = typeof c.getState_X === "function" ? c.getState_X() : 0;
            const y = typeof c.getState_Y === "function" ? c.getState_Y() : 0;
            const layer = typeof c.getState_Layer === "function" ? c.getState_Layer() : 1;
            const rot = typeof c.getState_Rotation === "function" ? c.getState_Rotation() : 0;

            const pads = [];
            if (typeof c.getAllPins === "function") {
              try {
                const pins = await c.getAllPins();
                if (Array.isArray(pins)) {
                  for (const p of pins) {
                    const padNum = typeof p.getState_PadNumber === "function" ? p.getState_PadNumber() : (p.number || "");
                    const padNet = typeof p.getState_Net === "function" ? p.getState_Net() : (p.net || "");
                    const padX = typeof p.getState_X === "function" ? p.getState_X() : x;
                    const padY = typeof p.getState_Y === "function" ? p.getState_Y() : y;
                    pads.push({
                      pad_number: String(padNum),
                      net: String(padNet || ""),
                      x: padX,
                      y: padY
                    });
                  }
                }
              } catch (pinErr) {}
            }

            pcbData.components.push({
              ref_des: des,
              x: x,
              y: y,
              layer: layer,
              rotation: rot,
              pads: pads
            });
          }
        }
      } catch (pcbErr) {}
    }
    return pcbData;
  }

  async function captureAndSendSchematic() {
    try {
      let netlistText = null;
      let bomCsv = null;

      // 1. Query live netlist from active schematic
      if (typeof eda !== "undefined" && eda.sch_ManufactureData && typeof eda.sch_ManufactureData.getNetlistFile === "function") {
        for (const fmt of ["Allegro", "Protel2"]) {
          try {
            const netlistFile = await eda.sch_ManufactureData.getNetlistFile("schematic", fmt);
            if (netlistFile) {
              if (typeof netlistFile.text === "function") {
                netlistText = await netlistFile.text();
              } else if (typeof netlistFile === "string") {
                netlistText = netlistFile;
              }
              if (netlistText && netlistText.length > 10) {
                break;
              }
            }
          } catch (err) {}
        }
      }

      // 2. Fallback to SCH_Netlist.getNetlist
      if ((!netlistText || netlistText.length < 10) && typeof eda !== "undefined" && eda.sch_Netlist && typeof eda.sch_Netlist.getNetlist === "function") {
        for (const fmt of ["Allegro", "Protel2"]) {
          try {
            const res = await eda.sch_Netlist.getNetlist(fmt);
            if (typeof res === "string" && res.length > 10) {
              netlistText = res;
              break;
            } else if (res && typeof res.text === "function") {
              netlistText = await res.text();
              if (netlistText && netlistText.length > 10) break;
            }
          } catch (err) {}
        }
      }

      // 3. Query live BOM metadata
      if (typeof eda !== "undefined" && eda.sch_ManufactureData && typeof eda.sch_ManufactureData.getBomFile === "function") {
        try {
          const bomFile = await eda.sch_ManufactureData.getBomFile("bom", "csv");
          if (bomFile) {
            if (typeof bomFile.text === "function") {
              bomCsv = await bomFile.text();
            } else if (typeof bomFile === "string") {
              bomCsv = bomFile;
            }
          }
        } catch (err) {}
      }

      const { bomMeta, schOpen } = await extractComponentMetadata();
      const pcbData = await extractPcbGeometry();

      let payload = null;
      if (netlistText && netlistText.length > 10) {
        payload = {
          project_name: "EasyEDA_Active_Design",
          netlist_text: netlistText,
          bom_csv: bomCsv || "",
          bom_data: bomMeta,
          sch_open: schOpen,
          pcb_open: pcbData.pcb_open,
          pcb_components: pcbData.components
        };
      } else if (Object.keys(bomMeta).length > 0) {
        payload = {
          project_name: "EasyEDA_Active_Design",
          sch_open: schOpen,
          pcb_open: pcbData.pcb_open,
          pcb_components: pcbData.components,
          components: Object.values(bomMeta).map((m) => ({
            ref_des: m.ref_des,
            value: m.value,
            package: m.footprint,
            lcsc_id: m.lcsc_id,
            datasheet: m.datasheet,
            pins: []
          }))
        };
      }

      if (!payload) {
        return false;
      }

      const bodyString = JSON.stringify(payload);
      let resp = null;
      if (typeof eda !== "undefined" && eda.sys_ClientUrl && typeof eda.sys_ClientUrl.request === "function") {
        try {
          resp = await eda.sys_ClientUrl.request(
            ENDPOINT_URL,
            "POST",
            bodyString,
            { headers: { "Content-Type": "application/json" } }
          );
        } catch (e1) {
          try {
            resp = await eda.sys_ClientUrl.request(
              ENDPOINT_URL,
              "POST",
              { headers: { "Content-Type": "application/json" }, body: bodyString }
            );
          } catch (e2) {}
        }
      }
      if (!resp && typeof fetch === "function") {
        try {
          resp = await fetch(ENDPOINT_URL, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: bodyString
          });
        } catch (fetchErr) {}
      }

      return true;
    } catch (err) {
      return false;
    }
  }

  async function pollMcpServer() {
    if (isPolling) return;
    isPolling = true;
    try {
      let resp = null;
      if (typeof eda !== "undefined" && eda.sys_ClientUrl && typeof eda.sys_ClientUrl.request === "function") {
        try {
          resp = await eda.sys_ClientUrl.request(POLL_URL, "GET", null, {});
        } catch (e1) {
          try {
            resp = await eda.sys_ClientUrl.request(POLL_URL, "GET");
          } catch (e2) {}
        }
      }
      if (!resp && typeof fetch === "function") {
        try {
          resp = await fetch(POLL_URL);
        } catch (fetchErr) {}
      }
      if (resp) {
        let data = null;
        if (typeof resp.json === "function") {
          data = await resp.json();
        } else if (typeof resp.text === "function") {
          try { data = JSON.parse(await resp.text()); } catch (e) {}
        } else if (typeof resp === "string") {
          try { data = JSON.parse(resp); } catch (e) {}
        } else if (typeof resp === "object") {
          data = resp.data || resp.result || resp;
          if (typeof data === "string") {
            try { data = JSON.parse(data); } catch (e) {}
          }
        }
        if (data && (data.command === "pull_schematic" || (typeof data === "string" && data.indexOf("pull_schematic") !== -1))) {
          await captureAndSendSchematic();
        }
      }
    } catch (e) {
      // Receiver offline or busy; ignore quietly during background poll
    } finally {
      isPolling = false;
    }
  }

  let fallbackIntervalId = null;

  function startMcpPullBridge() {
    try {
      if (typeof eda !== "undefined" && eda.sys_Timer && typeof eda.sys_Timer.setIntervalTimer === "function") {
        eda.sys_Timer.setIntervalTimer(TIMER_ID, 800, pollMcpServer);
      }
    } catch (e) {}
    try {
      if (typeof setInterval === "function" && !fallbackIntervalId) {
        fallbackIntervalId = setInterval(pollMcpServer, 800);
      }
    } catch (e) {}
    // Trigger an immediate check on startup
    if (typeof setTimeout === "function") {
      setTimeout(pollMcpServer, 100);
    }
  }

  function activate(status, arg) {
    startMcpPullBridge();
    // Perform a sync whenever activated or editors open
    if (typeof setTimeout === "function") {
      setTimeout(() => {
        captureAndSendSchematic();
      }, 300);
    }
  }

  function deactivate() {
    try {
      if (typeof eda !== "undefined" && eda.sys_Timer && typeof eda.sys_Timer.clearIntervalTimer === "function") {
        eda.sys_Timer.clearIntervalTimer(TIMER_ID);
      }
    } catch (e) {}
    try {
      if (fallbackIntervalId) {
        clearInterval(fallbackIntervalId);
        fallbackIntervalId = null;
      }
    } catch (e) {}
  }

  // Ensure the background poll timer starts immediately whenever the script is loaded
  startMcpPullBridge();

  return __toCommonJS(src_exports);
})();
