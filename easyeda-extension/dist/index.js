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
  const COMMAND_RESULT_URL = "http://127.0.0.1:8765/command_result?client=localhost";
  const TIMER_ID = "antigravity_mcp_poll_timer";
  const DESIGN_NOTES_REGEX = /^\s*DESIGN\s*NOTES?\s*:/i;
  let isPolling = false;
  const handledCommandIds = new Set();

  function markCommandHandled(cmdId) {
    if (!cmdId) return;
    handledCommandIds.add(cmdId);
    if (handledCommandIds.size > 50) {
      const oldest = handledCommandIds.values().next().value;
      if (oldest !== undefined) handledCommandIds.delete(oldest);
    }
  }

  async function postJson(url, payloadObj) {
    const bodyString = JSON.stringify(payloadObj);
    let resp = null;
    if (typeof eda !== "undefined" && eda.sys_ClientUrl && typeof eda.sys_ClientUrl.request === "function") {
      try {
        resp = await eda.sys_ClientUrl.request(
          url,
          "POST",
          bodyString,
          { headers: { "Content-Type": "application/json" } }
        );
      } catch (e1) {}
    }
    if (!resp && typeof fetch === "function") {
      try {
        resp = await fetch(url, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: bodyString
        });
      } catch (fetchErr) {}
    }
    return resp;
  }

  async function getCurrentActiveDocument() {
    try {
      if (typeof eda !== "undefined" && eda.dmt_SelectControl && typeof eda.dmt_SelectControl.getCurrentDocumentInfo === "function") {
        const doc = await eda.dmt_SelectControl.getCurrentDocumentInfo();
        if (doc && (doc.uuid || doc.tabId)) {
          return {
            uuid: doc.uuid || "",
            tabId: doc.tabId || "",
            documentType: doc.documentType
          };
        }
      }
    } catch (e) {}
    return null;
  }

  async function openDocumentAndWait(docUuid, fallbackTabId) {
    let tabId = fallbackTabId || "";
    try {
      if (docUuid && typeof eda !== "undefined" && eda.dmt_EditorControl && typeof eda.dmt_EditorControl.openDocument === "function") {
        const opened = await eda.dmt_EditorControl.openDocument(docUuid);
        if (opened) tabId = opened;
      }
      if (tabId && typeof eda !== "undefined" && eda.dmt_EditorControl && typeof eda.dmt_EditorControl.activateDocument === "function") {
        try { await eda.dmt_EditorControl.activateDocument(tabId); } catch (eAct) {}
      }
      if (tabId && typeof eda !== "undefined" && eda.dmt_EditorControl && typeof eda.dmt_EditorControl.waitForDocumentReady === "function") {
        try { await eda.dmt_EditorControl.waitForDocumentReady(tabId); } catch (eWait) {}
      } else {
        await new Promise((r) => setTimeout(r, 300));
      }
    } catch (e) {}
    return tabId;
  }

  async function restoreActiveDocument(origDoc) {
    if (!origDoc || (!origDoc.uuid && !origDoc.tabId)) return;
    try {
      const cur = await getCurrentActiveDocument();
      if (cur && ((origDoc.uuid && cur.uuid === origDoc.uuid) || (origDoc.tabId && cur.tabId === origDoc.tabId))) {
        return;
      }
      await openDocumentAndWait(origDoc.uuid, origDoc.tabId);
    } catch (e) {}
  }

  function wrapLine(line, maxChars = 90) {
    const trimmedRight = String(line || "").replace(/\s+$/, "");
    if (trimmedRight.length <= maxChars) return [trimmedRight];
    const words = trimmedRight.split(/\s+/);
    const out = [];
    let current = "";
    for (const w of words) {
      if (!current) {
        current = w;
      } else if (current.length + 1 + w.length <= maxChars) {
        current += " " + w;
      } else {
        out.push(current);
        current = w;
      }
    }
    if (current) out.push(current);
    return out;
  }

  function formatBoardDesignNotes(rawNotes, maxChars = 90) {
    let body = String(rawNotes || "").replace(/\r\n/g, "\n").trim();
    body = body.replace(DESIGN_NOTES_REGEX, "").trim();
    if (!body) return "";
    const wrappedLines = [];
    for (const rawLine of body.split("\n")) {
      if (!rawLine.trim()) {
        wrappedLines.push("");
      } else {
        wrappedLines.push(...wrapLine(rawLine, maxChars));
      }
    }
    return "DESIGN NOTES:\n" + wrappedLines.join("\n");
  }

  function extractCompProps(c) {
    const des = typeof c.getState_Designator === "function" ? c.getState_Designator() : (c.designator || "");
    const nameStr = typeof c.getState_Name === "function" ? c.getState_Name() : (c.name || "");
    const mfgId = typeof c.getState_ManufacturerId === "function" ? c.getState_ManufacturerId() : (c.manufacturerId || "");
    const lcsc = typeof c.getState_SupplierId === "function" ? c.getState_SupplierId() : (c.supplierId || c.supplierPart || c.lcscPart || "");
    let other = {};
    if (typeof c.getState_OtherProperty === "function") {
      try {
        other = c.getState_OtherProperty() || {};
      } catch (e) {}
    } else if (c.otherProperty && typeof c.otherProperty === "object") {
      other = c.otherProperty;
    }

    const propVal = other.Value || other.value || other.Capacitance || other.Resistance || other.Inductance || other.Comment || other.comment || "";
    const propMpn = other["Manufacturer Part"] || other.MPN || other.mpn || other["Part Number"] || "";
    const rawVal = typeof c.getState_Value === "function" ? c.getState_Value() : (c.value || c.comment || "");

    const effectiveMpn = String(mfgId || propMpn || "").trim();
    const effectiveName = String(rawVal || propVal || nameStr || effectiveMpn || "").trim();
    let valueStr = effectiveName;
    if (effectiveMpn && effectiveName && effectiveName !== effectiveMpn && !effectiveName.includes(effectiveMpn)) {
      valueStr = `${effectiveName} (${effectiveMpn})`;
    } else if (!valueStr && effectiveMpn) {
      valueStr = effectiveMpn;
    }

    let pkgRaw = "";
    if (typeof c.getState_Footprint === "function") {
      try { pkgRaw = c.getState_Footprint(); } catch (e) {}
    }
    if (!pkgRaw && typeof c.getState_Package === "function") {
      try { pkgRaw = c.getState_Package(); } catch (e) {}
    }
    if (!pkgRaw) {
      pkgRaw = c.package || c.footprint || "";
    }
    let pkgStr = "";
    if (typeof pkgRaw === "string") {
      pkgStr = pkgRaw;
    } else if (pkgRaw && typeof pkgRaw === "object") {
      pkgStr = pkgRaw.name || pkgRaw.title || pkgRaw.footprintName || pkgRaw.displayName || "";
    }
    if (!pkgStr) {
      pkgStr = String(other.Footprint || other.footprint || other.Package || other.package || "");
    }

    let sheetStr = "";
    if (typeof c.getState_Datasheet === "function") {
      try { sheetStr = c.getState_Datasheet(); } catch (e) {}
    }
    if (!sheetStr) {
      sheetStr = c.datasheet || other.Datasheet || other.datasheet || other["Data Sheet"] || "";
    }

    return {
      des: String(des || "").trim(),
      value: String(valueStr || "").trim(),
      mpn: effectiveMpn,
      footprint: String(pkgStr || "").trim(),
      lcsc_id: String(lcsc || other["Supplier Part"] || other.LCSC || "").trim(),
      datasheet: String(sheetStr || "").trim()
    };
  }

  let cachedPcbComponents = [];
  let cachedBomMeta = {};
  let cachedBoardDesignNotes = "";
  let cachedBoardDesignNoteBlocks = [];

  async function getAllSchematicPages() {
    const pages = [];
    if (typeof eda === "undefined" || !eda.dmt_Schematic) return pages;

    const addPage = (item, idx) => {
      if (!item) return;
      const uuid = (item && (item.uuid || item.pageUuid)) || (typeof item === "string" ? item : "");
      const name = (item && (item.name || item.title || item.friendlyName)) || `Sheet${idx + 1}`;
      if (uuid && !pages.some((p) => p.uuid === String(uuid))) {
        pages.push({ uuid: String(uuid), name: String(name) });
      }
    };

    try {
      // 1. If a schematic sheet is currently focused, ONLY use that sheet and its sibling pages
      if (typeof eda.dmt_Schematic.getCurrentSchematicPageInfo === "function") {
        try {
          const curPage = await eda.dmt_Schematic.getCurrentSchematicPageInfo();
          if (curPage && (curPage.uuid || curPage.pageUuid)) {
            addPage(curPage, 0);
            const parentSchUuid = curPage.parentSchematicUuid || "";
            if (typeof eda.dmt_Schematic.getCurrentSchematicInfo === "function") {
              try {
                const curSch = await eda.dmt_Schematic.getCurrentSchematicInfo();
                if (curSch && Array.isArray(curSch.page)) {
                  curSch.page.forEach((p, idx) => addPage(p, idx));
                }
              } catch (eCurSch) {}
            }
            if (pages.length === 1 && parentSchUuid && typeof eda.dmt_Schematic.getAllSchematicPagesInfo === "function") {
              try {
                const allInfo = await eda.dmt_Schematic.getAllSchematicPagesInfo();
                if (Array.isArray(allInfo)) {
                  allInfo
                    .filter((p) => p && p.parentSchematicUuid === parentSchUuid)
                    .forEach((p, idx) => addPage(p, idx));
                }
              } catch (eSib) {}
            }
            if (pages.length > 0) return pages;
          }
        } catch (eCurPage) {}
      }

      // 2. If a PCB tab is currently focused, resolve ONLY its paired schematic via dmt_Board
      if (eda.dmt_Pcb && typeof eda.dmt_Pcb.getCurrentPcbInfo === "function") {
        try {
          const curPcb = await eda.dmt_Pcb.getCurrentPcbInfo();
          if (curPcb && eda.dmt_Board && typeof eda.dmt_Board.getAllBoardsInfo === "function") {
            const boards = await eda.dmt_Board.getAllBoardsInfo();
            if (Array.isArray(boards)) {
              const matchedBoard = boards.find((b) => {
                if (!b) return false;
                const bPcbUuid = b.pcb && (b.pcb.uuid || b.pcb);
                return (curPcb.uuid && bPcbUuid === curPcb.uuid) ||
                  (curPcb.parentBoardName && b.name === curPcb.parentBoardName);
              });
              const pairedSchUuid = matchedBoard && matchedBoard.schematic && (matchedBoard.schematic.uuid || matchedBoard.schematic);
              if (pairedSchUuid && typeof eda.dmt_Schematic.getSchematicInfo === "function") {
                const schInfo = await eda.dmt_Schematic.getSchematicInfo(pairedSchUuid);
                if (schInfo && Array.isArray(schInfo.page)) {
                  schInfo.page.forEach((p, idx) => addPage(p, idx));
                  if (pages.length > 0) return pages;
                }
              }
              if (pairedSchUuid && typeof eda.dmt_Schematic.getAllSchematicPagesInfo === "function") {
                const allInfo = await eda.dmt_Schematic.getAllSchematicPagesInfo();
                if (Array.isArray(allInfo)) {
                  allInfo
                    .filter((p) => p && p.parentSchematicUuid === pairedSchUuid)
                    .forEach((p, idx) => addPage(p, idx));
                  if (pages.length > 0) return pages;
                }
              }
            }
          }
        } catch (ePcbMatch) {}
      }

      // 3. Fallback to current schematic info if available
      if (typeof eda.dmt_Schematic.getCurrentSchematicInfo === "function") {
        try {
          const curSch = await eda.dmt_Schematic.getCurrentSchematicInfo();
          if (curSch && Array.isArray(curSch.page)) {
            curSch.page.forEach((p, idx) => addPage(p, idx));
            if (pages.length > 0) return pages;
          }
        } catch (eFallbackSch) {}
      }
    } catch (e) {}
    return pages;
  }

  async function readDesignNotesOnActiveSheet(sheetName) {
    const found = [];
    if (typeof eda === "undefined" || !eda.sch_PrimitiveText || typeof eda.sch_PrimitiveText.getAll !== "function") {
      return found;
    }
    try {
      const texts = await eda.sch_PrimitiveText.getAll();
      if (Array.isArray(texts)) {
        for (const t of texts) {
          const content = typeof t.getState_Content === "function" ? t.getState_Content() : (t.content || "");
          const textStr = String(content || "").trim();
          if (textStr && DESIGN_NOTES_REGEX.test(textStr)) {
            const primId = typeof t.getState_PrimitiveId === "function" ? t.getState_PrimitiveId() : (t.primitiveId || "");
            found.push({
              sheet: sheetName || "Sheet1",
              primitive_id: String(primId || ""),
              content: textStr
            });
          }
        }
      }
    } catch (e) {}
    return found;
  }

  async function extractBoardDesignNotes(schOpen, diag) {
    if (!schOpen) {
      return {
        boardDesignNotes: cachedBoardDesignNotes,
        blocks: cachedBoardDesignNoteBlocks
      };
    }
    const blocks = [];
    try {
      const pages = await getAllSchematicPages();
      let activeSheetName = pages.length > 0 ? pages[0].name : "Sheet1";
      const curDoc = await getCurrentActiveDocument();
      if (curDoc && curDoc.uuid) {
        const matched = pages.find((p) => p.uuid === curDoc.uuid);
        if (matched) activeSheetName = matched.name;
      }
      const activeBlocks = await readDesignNotesOnActiveSheet(activeSheetName);
      blocks.push(...activeBlocks);

      if (blocks.length === 0 && pages.length > 1) {
        for (const page of pages) {
          if (curDoc && curDoc.uuid === page.uuid) continue;
          await openDocumentAndWait(page.uuid, "");
          const sheetBlocks = await readDesignNotesOnActiveSheet(page.name);
          blocks.push(...sheetBlocks);
        }
      }
    } catch (e) {
      if (diag) diag.notes_read_err = String(e && e.message ? e.message : e);
    }

    const combined = blocks.map((b) => b.content).join("\n\n").trim();
    cachedBoardDesignNotes = combined;
    cachedBoardDesignNoteBlocks = blocks;
    return {
      boardDesignNotes: combined,
      blocks
    };
  }

  async function computeSafeNotesPosition(formattedText = "") {
    let minX = Infinity;
    let minY = Infinity;
    let maxX = -Infinity;
    let maxY = -Infinity;
    const includePoint = (xVal, yVal) => {
      if (xVal === null || xVal === undefined || xVal === "" || yVal === null || yVal === undefined || yVal === "") {
        return;
      }
      const x = Number(xVal);
      const y = Number(yVal);
      if (Number.isFinite(x) && Number.isFinite(y) && !(x === 0 && y === 0)) {
        if (x < minX) minX = x;
        if (y < minY) minY = y;
        if (x > maxX) maxX = x;
        if (y > maxY) maxY = y;
      }
    };
    try {
      if (typeof eda !== "undefined" && eda.sch_PrimitiveComponent && typeof eda.sch_PrimitiveComponent.getAll === "function") {
        const comps = await eda.sch_PrimitiveComponent.getAll();
        if (Array.isArray(comps)) {
          for (const c of comps) {
            const x = typeof c.getState_X === "function" ? c.getState_X() : c.x;
            const y = typeof c.getState_Y === "function" ? c.getState_Y() : c.y;
            includePoint(x, y);
          }
        }
      }
    } catch (e1) {}
    try {
      if (typeof eda !== "undefined" && eda.sch_PrimitiveWire && typeof eda.sch_PrimitiveWire.getAll === "function") {
        const wires = await eda.sch_PrimitiveWire.getAll();
        if (Array.isArray(wires)) {
          for (const w of wires) {
            const line = typeof w.getState_Line === "function" ? w.getState_Line() : (w.line || []);
            if (Array.isArray(line)) {
              if (Array.isArray(line[0])) {
                for (const pt of line) {
                  if (Array.isArray(pt) && pt.length >= 2) includePoint(pt[0], pt[1]);
                }
              } else {
                for (let i = 0; i + 1 < line.length; i += 2) {
                  includePoint(line[i], line[i + 1]);
                }
              }
            }
          }
        }
      }
    } catch (e2) {}

    // EasyEDA Pro sch_PrimitiveText anchors (x, y) at the BOTTOM-LEFT and grows UPWARD (+Y).
    // Place the entire text block cleanly BELOW the bottom sheet border (y = 0) and lowest circuit element.
    const lineCount = Math.max(1, String(formattedText || "").split("\n").length);
    const estHeight = Math.max(120, lineCount * 22);
    const baseBottomY = Number.isFinite(minY) ? Math.min(0, minY) : 0;
    const safeX = Number.isFinite(minX) ? Math.max(0, Math.round(minX)) : 40;
    const safeY = Math.round(baseBottomY - estHeight - 100);
    return { x: safeX, y: safeY };
  }

  async function executeSetDesignNotes(cmd) {
    const cmdId = String((cmd && cmd.id) || "");
    const mode = String((cmd && cmd.mode) || "replace").trim().toLowerCase();
    const incomingNotes = String((cmd && cmd.notes) || "").trim();
    const origDoc = await getCurrentActiveDocument();

    let resultObj = {
      id: cmdId,
      ok: false,
      mode: mode,
      sheet: "",
      created: false,
      design_notes: "",
      error: ""
    };

    try {
      if (typeof eda === "undefined" || !eda.sch_PrimitiveText) {
        throw new Error("EasyEDA Pro sch_PrimitiveText API is unavailable.");
      }

      const pages = await getAllSchematicPages();
      const foundList = [];

      // Check if we are already focused on a schematic sheet (avoid ANY openDocument calls on single-sheet schematics)
      let curSchPage = null;
      if (eda.dmt_Schematic && typeof eda.dmt_Schematic.getCurrentSchematicPageInfo === "function") {
        try {
          curSchPage = await eda.dmt_Schematic.getCurrentSchematicPageInfo();
        } catch (eCurP) {}
      }
      const curSchPageUuid = curSchPage && (curSchPage.uuid || curSchPage.pageUuid) ? String(curSchPage.uuid || curSchPage.pageUuid) : "";
      const curSchPageName = curSchPage && (curSchPage.name || curSchPage.title) ? String(curSchPage.name || curSchPage.title) : "";

      const orderedPages = [];
      if (curSchPageUuid) {
        const curEntry = pages.find((p) => p.uuid === curSchPageUuid) || { uuid: curSchPageUuid, name: curSchPageName || "Sheet1" };
        orderedPages.push(curEntry);
      }
      for (const p of pages) {
        if (!orderedPages.some((o) => o.uuid === p.uuid)) {
          orderedPages.push(p);
        }
      }

      if (curSchPageUuid && orderedPages.length <= 1) {
        // Already on the only schematic sheet of this board: read directly without calling openDocument
        const activeFound = await readDesignNotesOnActiveSheet(curSchPageName || "Sheet1");
        for (const blk of activeFound) {
          foundList.push({ ...blk, pageUuid: curSchPageUuid });
        }
      } else if (orderedPages.length === 0) {
        const activeFound = await readDesignNotesOnActiveSheet(curSchPageName || "Sheet1");
        for (const blk of activeFound) {
          foundList.push({ ...blk, pageUuid: curSchPageUuid });
        }
      } else {
        for (let i = 0; i < orderedPages.length; i++) {
          const page = orderedPages[i];
          const isAlreadyActive = (i === 0 && curSchPageUuid && page.uuid === curSchPageUuid);
          if (!isAlreadyActive) {
            await openDocumentAndWait(page.uuid, "");
          }
          const sheetBlocks = await readDesignNotesOnActiveSheet(page.name);
          for (const blk of sheetBlocks) {
            foundList.push({ ...blk, pageUuid: page.uuid });
          }
        }
      }

      const foundInfo = foundList.length > 0 ? foundList[0] : null;
      const deletePrimitiveOnPage = async (blk) => {
        if (!blk || !blk.primitive_id) return;
        if (blk.pageUuid) {
          const nowDoc = await getCurrentActiveDocument();
          if (!nowDoc || nowDoc.uuid !== blk.pageUuid) {
            await openDocumentAndWait(blk.pageUuid, "");
          }
        }
        let deleted = false;
        if (typeof eda.sch_PrimitiveText.delete === "function") {
          try {
            await eda.sch_PrimitiveText.delete([blk.primitive_id]);
            deleted = true;
          } catch (delErr) {}
        }
        if (!deleted) {
          const texts = await eda.sch_PrimitiveText.getAll();
          const target = Array.isArray(texts)
            ? texts.find((t) => (typeof t.getState_PrimitiveId === "function" ? t.getState_PrimitiveId() : t.primitiveId) === blk.primitive_id)
            : null;
          if (target && typeof target.toAsync === "function") {
            const asyncT = target.toAsync();
            asyncT.setState_Content("");
            await asyncT.done();
          }
        }
      };

      if (mode === "clear" || (mode === "replace" && !incomingNotes)) {
        for (const blk of foundList) {
          await deletePrimitiveOnPage(blk);
        }
        cachedBoardDesignNotes = "";
        cachedBoardDesignNoteBlocks = [];
        resultObj = {
          id: cmdId,
          ok: true,
          mode: "clear",
          sheet: foundInfo ? foundInfo.sheet : (pages[0] ? pages[0].name : "Sheet1"),
          created: false,
          design_notes: ""
        };
      } else {
        let combinedRaw = incomingNotes;
        if (mode === "append" && foundInfo && foundInfo.content) {
          const existingBody = foundInfo.content.replace(DESIGN_NOTES_REGEX, "").trim();
          const newBody = incomingNotes.replace(DESIGN_NOTES_REGEX, "").trim();
          if (existingBody && existingBody.includes(newBody)) {
            combinedRaw = existingBody;
          } else if (existingBody) {
            combinedRaw = existingBody + "\n" + newBody;
          } else {
            combinedRaw = newBody;
          }
        }

        const formattedText = formatBoardDesignNotes(combinedRaw, 90);
        if (!formattedText) {
          throw new Error("Formatted design notes text is empty.");
        }

        if (foundInfo && foundInfo.primitive_id) {
          // Clean up any duplicate DESIGN NOTES blocks if more than one existed
          for (let dupIdx = 1; dupIdx < foundList.length; dupIdx++) {
            await deletePrimitiveOnPage(foundList[dupIdx]);
          }
          if (foundInfo.pageUuid) {
            const nowDoc = await getCurrentActiveDocument();
            if (!nowDoc || nowDoc.uuid !== foundInfo.pageUuid) {
              await openDocumentAndWait(foundInfo.pageUuid, "");
            }
          }
          let targetPrim = null;
          if (typeof eda.sch_PrimitiveText.get === "function") {
            try {
              const res = await eda.sch_PrimitiveText.get(foundInfo.primitive_id);
              targetPrim = Array.isArray(res) ? res[0] : res;
            } catch (eGet) {}
          }
          if (!targetPrim && typeof eda.sch_PrimitiveText.getAll === "function") {
            const allT = await eda.sch_PrimitiveText.getAll();
            if (Array.isArray(allT)) {
              targetPrim = allT.find((t) => (typeof t.getState_PrimitiveId === "function" ? t.getState_PrimitiveId() : t.primitiveId) === foundInfo.primitive_id) || null;
            }
          }
          if (!targetPrim || typeof targetPrim.toAsync !== "function") {
            throw new Error("Could not acquire editable handle for existing DESIGN NOTES text block.");
          }
          const asyncText = targetPrim.toAsync();
          asyncText.setState_Content(formattedText);
          await asyncText.done();

          cachedBoardDesignNotes = formattedText;
          cachedBoardDesignNoteBlocks = [{
            sheet: foundInfo.sheet,
            primitive_id: foundInfo.primitive_id,
            content: formattedText
          }];
          resultObj = {
            id: cmdId,
            ok: true,
            mode: mode,
            sheet: foundInfo.sheet,
            created: false,
            design_notes: formattedText
          };
        } else {
          // First-time creation on active schematic sheet outside component/wire bounding box
          const targetPage = orderedPages[0] || pages[0] || null;
          if (targetPage && !(curSchPageUuid && targetPage.uuid === curSchPageUuid && orderedPages.length <= 1)) {
            let activePageUuid = "";
            if (eda.dmt_Schematic && typeof eda.dmt_Schematic.getCurrentSchematicPageInfo === "function") {
              try {
                const nowSch = await eda.dmt_Schematic.getCurrentSchematicPageInfo();
                activePageUuid = nowSch && (nowSch.uuid || nowSch.pageUuid) ? String(nowSch.uuid || nowSch.pageUuid) : "";
              } catch (eNow) {}
            }
            if (!activePageUuid || activePageUuid !== targetPage.uuid) {
              await openDocumentAndWait(targetPage.uuid, "");
            }
          }
          const pos = await computeSafeNotesPosition(formattedText);
          const createdText = await eda.sch_PrimitiveText.create(
            pos.x,
            pos.y,
            formattedText,
            0,
            "#0066CC",
            null,
            12,
            false,
            false,
            false
          );
          if (!createdText) {
            throw new Error("eda.sch_PrimitiveText.create() returned empty result.");
          }
          try {
            if (typeof createdText.toAsync === "function") {
              const styled = createdText.toAsync();
              if (typeof styled.setState_TextColor === "function") styled.setState_TextColor("#0066CC");
              if (typeof styled.setState_FontSize === "function") styled.setState_FontSize(12);
              await styled.done();
            }
          } catch (styleErr) {}
          const createdId = typeof createdText.getState_PrimitiveId === "function" ? createdText.getState_PrimitiveId() : "";
          const sheetName = targetPage ? targetPage.name : "Sheet1";
          cachedBoardDesignNotes = formattedText;
          cachedBoardDesignNoteBlocks = [{
            sheet: sheetName,
            primitive_id: String(createdId || ""),
            content: formattedText
          }];
          resultObj = {
            id: cmdId,
            ok: true,
            mode: mode,
            sheet: sheetName,
            created: true,
            position: pos,
            design_notes: formattedText
          };
        }
      }
    } catch (err) {
      resultObj.ok = false;
      resultObj.error = String(err && err.message ? err.message : err);
    } finally {
      await restoreActiveDocument(origDoc);
    }

    await postJson(COMMAND_RESULT_URL, resultObj);
    return resultObj.ok;
  }

  async function extractWireNetMap() {
    const wirePointNets = {};
    if (typeof eda !== "undefined" && eda.sch_PrimitiveWire && typeof eda.sch_PrimitiveWire.getAll === "function") {
      try {
        let wires = [];
        try {
          const allWires = await eda.sch_PrimitiveWire.getAll(undefined, true);
          if (Array.isArray(allWires) && allWires.length > 0) wires = allWires;
        } catch (ew1) {}
        try {
          const activeWires = await eda.sch_PrimitiveWire.getAll();
          if (Array.isArray(activeWires) && activeWires.length > wires.length) wires = activeWires;
        } catch (ew2) {}

        for (const w of wires) {
          const netName = typeof w.getState_Net === "function" ? w.getState_Net() : (w.net || "");
          if (!netName) continue;
          const line = typeof w.getState_Line === "function" ? w.getState_Line() : (w.line || []);
          if (Array.isArray(line)) {
            if (Array.isArray(line[0])) {
              for (const pt of line) {
                if (Array.isArray(pt) && pt.length >= 2) {
                  wirePointNets[`${Math.round(Number(pt[0]))},${Math.round(Number(pt[1]))}`] = String(netName);
                }
              }
            } else {
              for (let i = 0; i + 1 < line.length; i += 2) {
                wirePointNets[`${Math.round(Number(line[i]))},${Math.round(Number(line[i + 1]))}`] = String(netName);
              }
            }
          }
        }
      } catch (e) {}
    }
    return wirePointNets;
  }

  async function extractComponentMetadata(diag) {
    const bomMeta = {};
    let schOpen = false;
    if (typeof eda !== "undefined" && eda.sch_PrimitiveComponent && typeof eda.sch_PrimitiveComponent.getAll === "function") {
      try {
        const compLists = [];
        try {
          const allPageComps = await eda.sch_PrimitiveComponent.getAll(undefined, true);
          if (Array.isArray(allPageComps) && allPageComps.length > 0) {
            compLists.push(allPageComps);
          }
        } catch (eAll) {
          if (diag) diag.sch_getAll_all_err = String(eAll && eAll.message ? eAll.message : eAll);
        }
        try {
          const activeComps = await eda.sch_PrimitiveComponent.getAll();
          if (Array.isArray(activeComps) && activeComps.length > 0) {
            compLists.push(activeComps);
          }
        } catch (eActive) {
          if (diag) diag.sch_getAll_active_err = String(eActive && eActive.message ? eActive.message : eActive);
        }

        if (compLists.length === 0 && eda.dmt_Schematic && eda.dmt_EditorControl && typeof eda.dmt_EditorControl.openDocument === "function") {
          try {
            let schUuid = null;
            if (typeof eda.dmt_Schematic.getAllSchematicPagesInfo === "function") {
              const pages = await eda.dmt_Schematic.getAllSchematicPagesInfo();
              if (Array.isArray(pages) && pages.length > 0) {
                schUuid = pages[0].uuid || pages[0].pageUuid || pages[0];
              }
            }
            if (!schUuid && typeof eda.dmt_Schematic.getAllSchematicPagesUuid === "function") {
              const uuids = await eda.dmt_Schematic.getAllSchematicPagesUuid();
              if (Array.isArray(uuids) && uuids.length > 0) {
                schUuid = uuids[0];
              }
            }
            if (schUuid) {
              const tabId = await eda.dmt_EditorControl.openDocument(schUuid);
              if (tabId && typeof eda.dmt_EditorControl.activateDocument === "function") {
                try { await eda.dmt_EditorControl.activateDocument(tabId); } catch (eActSch) {}
              }
              for (let attempt = 0; attempt < 5; attempt++) {
                await new Promise((r) => setTimeout(r, 250));
                try {
                  const retryComps = await eda.sch_PrimitiveComponent.getAll(undefined, true);
                  if (Array.isArray(retryComps) && retryComps.length > 0) {
                    compLists.push(retryComps);
                    break;
                  }
                } catch (eRetrySch1) {}
                try {
                  const retryActive = await eda.sch_PrimitiveComponent.getAll();
                  if (Array.isArray(retryActive) && retryActive.length > 0) {
                    compLists.push(retryActive);
                    break;
                  }
                } catch (eRetrySch2) {}
              }
            }
          } catch (schSwitchErr) {
            if (diag) diag.sch_switch_err = String(schSwitchErr && schSwitchErr.message ? schSwitchErr.message : schSwitchErr);
          }
        }

        const wirePointNets = await extractWireNetMap();
        for (const comps of compLists) {
          schOpen = true;
          for (const c of comps) {
            const props = extractCompProps(c);
            if (!props.des) continue;
            const x = typeof c.getState_X === "function" ? c.getState_X() : 0;
            const y = typeof c.getState_Y === "function" ? c.getState_Y() : 0;
            const schPins = [];
            let pins = null;
            if (typeof c.getAllPins === "function") {
              try {
                pins = await c.getAllPins();
              } catch (pinErr1) {}
            }
            if ((!Array.isArray(pins) || pins.length === 0) && typeof eda.sch_PrimitiveComponent.getAllPinsByPrimitiveId === "function" && typeof c.getState_PrimitiveId === "function") {
              try {
                const primId = c.getState_PrimitiveId();
                if (primId) {
                  pins = await eda.sch_PrimitiveComponent.getAllPinsByPrimitiveId(primId);
                }
              } catch (pinErr2) {}
            }
            if (Array.isArray(pins)) {
              for (const p of pins) {
                const pinNum = typeof p.getState_PinNumber === "function" ? p.getState_PinNumber() : (p.pinNumber || p.number || "");
                const pinName = typeof p.getState_PinName === "function" ? p.getState_PinName() : (typeof p.getState_Name === "function" ? p.getState_Name() : (p.pinName || p.name || ""));
                let pinNet = typeof p.getState_Net === "function" ? p.getState_Net() : (p.net || "");
                if (!pinNet) {
                  const px = typeof p.getState_X === "function" ? p.getState_X() : (p.x !== undefined ? p.x : null);
                  const py = typeof p.getState_Y === "function" ? p.getState_Y() : (p.y !== undefined ? p.y : null);
                  if (px !== null && py !== null) {
                    const key = `${Math.round(Number(px))},${Math.round(Number(py))}`;
                    if (wirePointNets[key]) {
                      pinNet = wirePointNets[key];
                    }
                  }
                }
                schPins.push({
                  pin_number: String(pinNum),
                  pin_name: String(pinName || pinNum),
                  net: String(pinNet || "")
                });
              }
            }

            const existing = bomMeta[props.des];
            if (!existing) {
              bomMeta[props.des] = {
                ref_des: props.des,
                value: props.value,
                mpn: props.mpn,
                footprint: props.footprint,
                lcsc_id: props.lcsc_id,
                datasheet: props.datasheet,
                sch_x: x,
                sch_y: y,
                pins: schPins
              };
            } else {
              if (!existing.value && props.value) existing.value = props.value;
              if (!existing.mpn && props.mpn) existing.mpn = props.mpn;
              if (!existing.footprint && props.footprint) existing.footprint = props.footprint;
              if (!existing.lcsc_id && props.lcsc_id) existing.lcsc_id = props.lcsc_id;
              if (!existing.datasheet && props.datasheet) existing.datasheet = props.datasheet;
              if ((!existing.pins || existing.pins.length === 0) && schPins.length > 0) {
                existing.pins = schPins;
              }
            }
          }
        }
        let totalPinsFound = 0;
        for (const k of Object.keys(bomMeta)) {
          if (bomMeta[k].pins && bomMeta[k].pins.length > 0) {
            totalPinsFound += bomMeta[k].pins.length;
          } else if (cachedBomMeta[k] && cachedBomMeta[k].pins && cachedBomMeta[k].pins.length > 0) {
            bomMeta[k].pins = cachedBomMeta[k].pins;
            if (!bomMeta[k].sch_x && cachedBomMeta[k].sch_x) {
              bomMeta[k].sch_x = cachedBomMeta[k].sch_x;
              bomMeta[k].sch_y = cachedBomMeta[k].sch_y;
            }
            totalPinsFound += bomMeta[k].pins.length;
          }
        }

        if (totalPinsFound === 0 && eda.dmt_Schematic && eda.dmt_EditorControl && typeof eda.dmt_EditorControl.openDocument === "function") {
          try {
            let schUuid = null;
            if (typeof eda.dmt_Schematic.getAllSchematicPagesInfo === "function") {
              const pages = await eda.dmt_Schematic.getAllSchematicPagesInfo();
              if (Array.isArray(pages) && pages.length > 0) {
                schUuid = pages[0].uuid || pages[0].pageUuid || pages[0];
              }
            }
            if (schUuid) {
              const tabId = await eda.dmt_EditorControl.openDocument(schUuid);
              if (tabId && typeof eda.dmt_EditorControl.activateDocument === "function") {
                try { await eda.dmt_EditorControl.activateDocument(tabId); } catch (eActSch2) {}
              }
              await new Promise((r) => setTimeout(r, 350));
              const activeComps2 = await eda.sch_PrimitiveComponent.getAll();
              if (Array.isArray(activeComps2) && activeComps2.length > 0) {
                for (const c of activeComps2) {
                  const props = extractCompProps(c);
                  if (!props.des || !bomMeta[props.des]) continue;
                  bomMeta[props.des].sch_x = typeof c.getState_X === "function" ? c.getState_X() : bomMeta[props.des].sch_x;
                  bomMeta[props.des].sch_y = typeof c.getState_Y === "function" ? c.getState_Y() : bomMeta[props.des].sch_y;
                  if (typeof c.getAllPins === "function") {
                    try {
                      const pins2 = await c.getAllPins();
                      if (Array.isArray(pins2) && pins2.length > 0) {
                        bomMeta[props.des].pins = pins2.map((p) => {
                          const pNum = typeof p.getState_PinNumber === "function" ? p.getState_PinNumber() : (p.pinNumber || p.number || "");
                          const pName = typeof p.getState_PinName === "function" ? p.getState_PinName() : (typeof p.getState_Name === "function" ? p.getState_Name() : (p.pinName || p.name || ""));
                          const pNet = typeof p.getState_Net === "function" ? p.getState_Net() : (p.net || "");
                          return {
                            pin_number: String(pNum),
                            pin_name: String(pName || pNum),
                            net: String(pNet || "")
                          };
                        });
                      }
                    } catch (ePin2) {}
                  }
                }
              }
            }
          } catch (eSchPins) {}
        }
      } catch (e) {
        if (diag) diag.sch_outer_err = String(e && e.message ? e.message : e);
      }
    }
    if (Object.keys(bomMeta).length > 0) {
      cachedBomMeta = bomMeta;
    } else if (Object.keys(cachedBomMeta).length > 0) {
      for (const k of Object.keys(cachedBomMeta)) {
        bomMeta[k] = cachedBomMeta[k];
      }
      schOpen = true;
    }
    return { bomMeta, schOpen };
  }

  async function extractPcbGeometry(bomMeta, diag) {
    const pcbData = {
      pcb_open: false,
      components: []
    };
    if (typeof eda !== "undefined" && eda.pcb_PrimitiveComponent && typeof eda.pcb_PrimitiveComponent.getAll === "function") {
      try {
        let pcbComps = [];
        try {
          pcbComps = await eda.pcb_PrimitiveComponent.getAll();
        } catch (eInitPcb) {
          pcbComps = [];
          if (diag) diag.pcb_init_getAll_err = String(eInitPcb && eInitPcb.message ? eInitPcb.message : eInitPcb);
        }
        if (!Array.isArray(pcbComps) || pcbComps.length === 0) {
          try {
            let pcbUuid = null;
            if (eda.dmt_Pcb && typeof eda.dmt_Pcb.getAllPcbsInfo === "function") {
              const pcbs = await eda.dmt_Pcb.getAllPcbsInfo();
              if (diag) diag.dmt_pcbs_info = pcbs;
              if (Array.isArray(pcbs) && pcbs.length > 0) {
                pcbUuid = pcbs[0].uuid || pcbs[0].pcbUuid || (typeof pcbs[0] === "string" ? pcbs[0] : null);
              }
            }
            if (!pcbUuid && eda.dmt_Pcb && typeof eda.dmt_Pcb.getAllPcbsUuid === "function") {
              const uuids = await eda.dmt_Pcb.getAllPcbsUuid();
              if (diag) diag.dmt_pcbs_uuid = uuids;
              if (Array.isArray(uuids) && uuids.length > 0) {
                pcbUuid = uuids[0];
              }
            }
            if (!pcbUuid && eda.dmt_Board && typeof eda.dmt_Board.getAllBoardsInfo === "function") {
              const boards = await eda.dmt_Board.getAllBoardsInfo();
              if (diag) diag.dmt_boards_info = boards;
              if (Array.isArray(boards) && boards.length > 0 && boards[0].pcb) {
                pcbUuid = boards[0].pcb.uuid || boards[0].pcb;
              }
            }
            if (diag) diag.target_pcb_uuid = pcbUuid;
            if (pcbUuid && eda.dmt_EditorControl && typeof eda.dmt_EditorControl.openDocument === "function") {
              const tabId = await eda.dmt_EditorControl.openDocument(pcbUuid);
              if (diag) diag.opened_pcb_tab_id = tabId;
              if (tabId && typeof eda.dmt_EditorControl.activateDocument === "function") {
                try {
                  await eda.dmt_EditorControl.activateDocument(tabId);
                } catch (eActPcb) {
                  if (diag) diag.pcb_activate_err = String(eActPcb && eActPcb.message ? eActPcb.message : eActPcb);
                }
              }
              for (let attempt = 0; attempt < 6; attempt++) {
                await new Promise((r) => setTimeout(r, 300));
                try {
                  pcbComps = await eda.pcb_PrimitiveComponent.getAll();
                  if (Array.isArray(pcbComps) && pcbComps.length > 0) {
                    if (diag) diag.pcb_retry_attempt = attempt + 1;
                    break;
                  }
                } catch (eRetryPcb) {
                  if (diag) diag.pcb_retry_err = String(eRetryPcb && eRetryPcb.message ? eRetryPcb.message : eRetryPcb);
                }
              }
            }
          } catch (switchErr) {
            if (diag) diag.pcb_switch_err = String(switchErr && switchErr.message ? switchErr.message : switchErr);
          }
        }
        if (Array.isArray(pcbComps) && pcbComps.length > 0) {
          pcbData.pcb_open = true;
          for (const c of pcbComps) {
            const props = extractCompProps(c);
            if (!props.des) continue;
            const x = typeof c.getState_X === "function" ? c.getState_X() : 0;
            const y = typeof c.getState_Y === "function" ? c.getState_Y() : 0;
            const layer = typeof c.getState_Layer === "function" ? c.getState_Layer() : 1;
            const rot = typeof c.getState_Rotation === "function" ? c.getState_Rotation() : 0;

            if (bomMeta) {
              if (!bomMeta[props.des]) {
                bomMeta[props.des] = {
                  ref_des: props.des,
                  value: props.value,
                  mpn: props.mpn,
                  footprint: props.footprint,
                  lcsc_id: props.lcsc_id,
                  datasheet: props.datasheet,
                  sch_x: 0,
                  sch_y: 0,
                  pins: []
                };
              } else {
                if (!bomMeta[props.des].value && props.value) bomMeta[props.des].value = props.value;
                if (!bomMeta[props.des].mpn && props.mpn) bomMeta[props.des].mpn = props.mpn;
                if (!bomMeta[props.des].footprint && props.footprint) bomMeta[props.des].footprint = props.footprint;
                if (!bomMeta[props.des].lcsc_id && props.lcsc_id) bomMeta[props.des].lcsc_id = props.lcsc_id;
                if (!bomMeta[props.des].datasheet && props.datasheet) bomMeta[props.des].datasheet = props.datasheet;
              }
            }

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
              ref_des: props.des,
              value: props.value,
              package: props.footprint,
              lcsc_id: props.lcsc_id,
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
    if (pcbData.components.length > 0) {
      cachedPcbComponents = pcbData.components;
    } else if (cachedPcbComponents.length > 0) {
      pcbData.pcb_open = true;
      pcbData.components = cachedPcbComponents;
    }
    return pcbData;
  }

  async function getActiveProjectName() {
    if (typeof eda !== "undefined" && eda.dmt_Project && typeof eda.dmt_Project.getCurrentProjectInfo === "function") {
      try {
        const info = await eda.dmt_Project.getCurrentProjectInfo();
        if (info && (info.friendlyName || info.name || info.title)) {
          return String(info.friendlyName || info.name || info.title);
        }
      } catch (e) {}
    }
    return "Active_EasyEDA_Project";
  }

  async function captureAndSendSchematic(commandId = "") {
    const origDoc = await getCurrentActiveDocument();
    try {
      const diag = { ext_version: "1.4.4" };
      const projectName = await getActiveProjectName();
      const { bomMeta, schOpen } = await extractComponentMetadata(diag);
      const { boardDesignNotes, blocks } = await extractBoardDesignNotes(schOpen, diag);
      const pcbData = await extractPcbGeometry(bomMeta, diag);

      let payload = null;
      if (Object.keys(bomMeta).length > 0 || (pcbData.components && pcbData.components.length > 0) || boardDesignNotes) {
        payload = {
          project_name: projectName,
          command_id: String(commandId || ""),
          bridge_diag: diag,
          board_design_notes: boardDesignNotes,
          board_design_note_blocks: blocks,
          sch_open: schOpen,
          pcb_open: pcbData.pcb_open,
          pcb_components: pcbData.components,
          bom_data: bomMeta,
          components: Object.values(bomMeta).map((m) => ({
            ref_des: m.ref_des,
            value: m.value,
            mpn: m.mpn || "",
            package: m.footprint,
            lcsc_id: m.lcsc_id,
            datasheet: m.datasheet,
            sch_x: m.sch_x,
            sch_y: m.sch_y,
            pins: m.pins || []
          }))
        };
      }

      if (!payload) {
        return false;
      }

      await postJson(ENDPOINT_URL, payload);
      return true;
    } catch (err) {
      return false;
    } finally {
      await restoreActiveDocument(origDoc);
    }
  }

  let pollStartTime = 0;
  let fallbackIntervalId = null;

  async function pollMcpServer() {
    const now = Date.now();
    if (isPolling && now - pollStartTime < 30000) return;
    isPolling = true;
    pollStartTime = now;
    try {
      let resp = null;
      if (typeof eda !== "undefined" && eda.sys_ClientUrl && typeof eda.sys_ClientUrl.request === "function") {
        try {
          resp = await eda.sys_ClientUrl.request(POLL_URL, "GET");
        } catch (e1) {}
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
        if (data && typeof data === "object") {
          const cmd = data.command;
          const cmdId = String(data.id || "");
          if (cmd && cmd !== "idle") {
            if (cmdId && handledCommandIds.has(cmdId)) {
              return;
            }
            if (cmdId) markCommandHandled(cmdId);
            if (cmd === "set_design_notes") {
              await executeSetDesignNotes(data);
              startMcpPullBridge();
            } else if (cmd === "pull_schematic") {
              await captureAndSendSchematic(cmdId);
              startMcpPullBridge();
            }
          }
        }
      }
    } catch (e) {
      // Receiver offline or busy; ignore quietly during background poll
    } finally {
      isPolling = false;
    }
  }

  function startMcpPullBridge() {
    try {
      if (typeof eda !== "undefined" && eda.sys_Timer) {
        if (typeof eda.sys_Timer.clearIntervalTimer === "function") {
          try { eda.sys_Timer.clearIntervalTimer(TIMER_ID); } catch (e0) {}
        }
        if (typeof eda.sys_Timer.setIntervalTimer === "function") {
          eda.sys_Timer.setIntervalTimer(TIMER_ID, 800, pollMcpServer);
        }
      }
    } catch (e) {}
    try {
      if (typeof setInterval === "function") {
        if (typeof globalThis !== "undefined" && globalThis.__antigravityFallbackInterval) {
          try { clearInterval(globalThis.__antigravityFallbackInterval); } catch (eClear) {}
        }
        if (fallbackIntervalId) {
          try { clearInterval(fallbackIntervalId); } catch (eClear2) {}
        }
        fallbackIntervalId = setInterval(pollMcpServer, 800);
        if (typeof globalThis !== "undefined") {
          globalThis.__antigravityFallbackInterval = fallbackIntervalId;
        }
      }
    } catch (e2) {}
  }

  function activate(status, arg) {
    startMcpPullBridge();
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
    } catch (e2) {}
  }

  // Ensure the background poll timer starts immediately whenever the script is loaded
  startMcpPullBridge();

  return __toCommonJS(src_exports);
})();
