// Paste this file into Extensions > Apps Script in the destination spreadsheet.
// Replace the value on the ACCESS_KEY line with your private key (one line only).
// Optional for best performance up to 1,000,000 rows:
// In Apps Script, click Services (+) > Google Sheets API > Add.
const ACCESS_KEY = "REPLACE_WITH_YOUR_PRIVATE_KEY";
const EXPECTED_HEADERS = ["id", "cn_name", "date", "min", "max", "avg", "data_note"];
const COLUMN_CHUNK_SIZE = 100000;
const BATCH_GET_MAX_RANGES = 200;
const BATCH_UPDATE_MAX_RANGES = 500;
const RANGE_MERGE_GAP = 8;
const SHEETS_EPOCH_UTC_MS = Date.UTC(1899, 11, 30);

function doPost(e) {
  try {
    const payload = JSON.parse((e && e.postData && e.postData.contents) || "{}");
    if (!ACCESS_KEY || ACCESS_KEY.indexOf("REPLACE_") === 0 || payload.accessKey !== ACCESS_KEY) {
      return jsonResponse({ ok: false, error: "Access key is missing or incorrect." });
    }

    const spreadsheet = SpreadsheetApp.getActiveSpreadsheet();
    if (!spreadsheet) {
      return jsonResponse({ ok: false, error: "This Apps Script is not bound to a spreadsheet." });
    }
    const sheet = spreadsheet.getSheets()[0];
    validateHeaders(sheet);

    if (payload.action === "ping") {
      return jsonResponse({
        ok: true,
        spreadsheetId: spreadsheet.getId(),
        spreadsheetName: spreadsheet.getName(),
        sheetsApiEnabled: hasSheetsApi(),
        supportedActions: ["ping", "upsert", "upsertSort", "sortSpreadsheet", "query", "queryByStationIds", "scanNameConflicts", "unifyNames"]
      });
    }
    if (payload.action === "upsert") {
      return jsonResponse(upsertRecords(sheet, spreadsheet, payload.records, Boolean(payload.sortAfterUpsert)));
    }
    if (payload.action === "sortSpreadsheet") {
      return jsonResponse(sortSpreadsheetAction(sheet, spreadsheet));
    }
    if (payload.action === "query" || payload.action === "queryByStationIds") {
      return jsonResponse(queryRecords(sheet, spreadsheet, payload));
    }
    if (payload.action === "scanNameConflicts") {
      return jsonResponse(scanNameConflicts(sheet, spreadsheet));
    }
    if (payload.action === "unifyNames") {
      return jsonResponse(unifyNames(sheet, spreadsheet, payload.mappings));
    }
    return jsonResponse({ ok: false, error: "Unsupported action: " + String(payload.action || "") });
  } catch (error) {
    return jsonResponse({ ok: false, error: String(error) });
  }
}

function hasSheetsApi() {
  return typeof Sheets !== "undefined" &&
    Boolean(Sheets && Sheets.Spreadsheets && Sheets.Spreadsheets.Values);
}

function quoteSheetName(name) {
  return "'" + String(name).replace(/'/g, "''") + "'";
}

function validateHeaders(sheet) {
  const actual = sheet.getRange(1, 1, 1, EXPECTED_HEADERS.length)
    .getDisplayValues()[0]
    .map(function (value) { return String(value).trim().toLowerCase(); });
  if (JSON.stringify(actual) !== JSON.stringify(EXPECTED_HEADERS)) {
    throw new Error("The first sheet must have these headers in row 1, in order: " + EXPECTED_HEADERS.join(", "));
  }
}

function upsertRecords(sheet, spreadsheet, records, sortAfterUpsert) {
  if (!Array.isArray(records) || records.length === 0) {
    throw new Error("No temperature rows were provided.");
  }

  const seenIncoming = new Set();
  const incomingDates = new Set();
  const validated = [];
  records.forEach(function (record) {
    const values = validateRecord(record);
    const key = makeKey(values[0], values[2]);
    if (seenIncoming.has(key)) {
      throw new Error("The Excel source contains duplicate id/date records.");
    }
    seenIncoming.add(key);
    incomingDates.add(values[2]);
    validated.push({ key: key, values: values });
  });

  const lastRow = sheet.getLastRow();
  const spreadsheetId = spreadsheet.getId();
  const sheetTitle = sheet.getName();
  const tz = Session.getScriptTimeZone();
  const existingByKey = lastRow > 1
    ? scanIdDateRows(sheet, spreadsheetId, sheetTitle, lastRow, incomingDates, tz)
    : Object.create(null);

  const updates = [];
  const additions = [];
  validated.forEach(function (item) {
    const rowNumber = existingByKey[item.key];
    if (rowNumber === undefined) {
      additions.push(item.values);
    } else {
      updates.push({ rowNumber: rowNumber, values: item.values });
    }
  });

  if (updates.length > 0) {
    applyUpdates(sheet, spreadsheetId, sheetTitle, updates);
  }
  if (additions.length > 0) {
    sheet.getRange(lastRow + 1, 1, additions.length, EXPECTED_HEADERS.length).setValues(additions);
  }
  SpreadsheetApp.flush();
  let sorted = false;
  if (sortAfterUpsert) {
    sorted = sortSheetByDateAndId(sheet, spreadsheetId);
  }
  return {
    ok: true,
    spreadsheetId: spreadsheetId,
    spreadsheetName: spreadsheet.getName(),
    inserted: additions.length,
    updated: updates.length,
    total: records.length,
    sorted: sorted
  };
}

function sortSheetByDateAndId(sheet, spreadsheetId) {
  const lastRow = sheet.getLastRow();
  if (lastRow <= 2) {
    return true;
  }
  const lastCol = Math.max(EXPECTED_HEADERS.length, sheet.getLastColumn());
  if (hasSheetsApi() && typeof Sheets.Spreadsheets.batchUpdate === "function") {
    Sheets.Spreadsheets.batchUpdate({
      requests: [
        {
          sortRange: {
            range: {
              sheetId: sheet.getSheetId(),
              startRowIndex: 1,
              endRowIndex: lastRow,
              startColumnIndex: 0,
              endColumnIndex: lastCol
            },
            sortSpecs: [
              { dimensionIndex: 2, sortOrder: "ASCENDING" },
              { dimensionIndex: 0, sortOrder: "ASCENDING" }
            ]
          }
        }
      ]
    }, spreadsheetId);
  } else {
    sheet.getRange(2, 1, lastRow - 1, lastCol).sort([
      { column: 3, ascending: true },
      { column: 1, ascending: true }
    ]);
  }
  SpreadsheetApp.flush();
  return true;
}

function sortSpreadsheetAction(sheet, spreadsheet) {
  const lastRow = sheet.getLastRow();
  const rowsSorted = Math.max(0, lastRow - 1);
  sortSheetByDateAndId(sheet, spreadsheet.getId());
  return {
    ok: true,
    spreadsheetId: spreadsheet.getId(),
    spreadsheetName: spreadsheet.getName(),
    rowsSorted: rowsSorted
  };
}

function scanIdDateRows(sheet, spreadsheetId, sheetTitle, lastRow, incomingDates, tz) {
  const existingByKey = Object.create(null);
  const useSheetsApi = hasSheetsApi();
  const quotedTitle = quoteSheetName(sheetTitle);

  const serialToIsoMap = Object.create(null);
  const dateRanges = [];
  incomingDates.forEach(function (iso) {
    serialToIsoMap[isoToSerial(iso)] = iso;
    if (!useSheetsApi) {
      dateRanges.push({
        iso: iso,
        startMs: Utilities.parseDate(iso + " 00:00:00", tz, "yyyy-MM-dd HH:mm:ss").getTime(),
        endMs: Utilities.parseDate(iso + " 23:59:59", tz, "yyyy-MM-dd HH:mm:ss").getTime()
      });
    }
  });

  for (let startRow = 2; startRow <= lastRow; startRow += COLUMN_CHUNK_SIZE) {
    const endRow = Math.min(lastRow, startRow + COLUMN_CHUNK_SIZE - 1);
    const rowCount = endRow - startRow + 1;
    let idCol;
    let dateCol;

    if (useSheetsApi) {
      const resp = Sheets.Spreadsheets.Values.batchGet(spreadsheetId, {
        ranges: [
          quotedTitle + "!A" + startRow + ":A" + endRow,
          quotedTitle + "!C" + startRow + ":C" + endRow
        ],
        valueRenderOption: "UNFORMATTED_VALUE",
        dateTimeRenderOption: "SERIAL_NUMBER"
      });
      const valueRanges = resp.valueRanges || [];
      idCol = (valueRanges[0] && valueRanges[0].values) || [];
      dateCol = (valueRanges[1] && valueRanges[1].values) || [];
    } else {
      idCol = sheet.getRange(startRow, 1, rowCount, 1).getValues();
      dateCol = sheet.getRange(startRow, 3, rowCount, 1).getValues();
    }

    const scanLen = Math.min(rowCount, dateCol.length);
    for (let i = 0; i < scanLen; i++) {
      const rawDate = dateCol[i] ? dateCol[i][0] : "";
      let matchedIso = "";
      if (typeof rawDate === "number") {
        matchedIso = serialToIsoMap[Math.floor(rawDate)] || "";
      } else if (isDateValue(rawDate)) {
        const ms = rawDate.getTime();
        for (let d = 0; d < dateRanges.length; d++) {
          if (ms >= dateRanges[d].startMs && ms <= dateRanges[d].endMs) {
            matchedIso = dateRanges[d].iso;
            break;
          }
        }
      } else if (rawDate !== "" && rawDate !== null && rawDate !== undefined) {
        const textDate = String(rawDate).trim().slice(0, 10);
        if (incomingDates.has(textDate)) {
          matchedIso = textDate;
        }
      }

      if (!matchedIso) continue;
      const rawId = idCol[i] ? idCol[i][0] : "";
      const key = makeKey(rawId === null || rawId === undefined ? "" : rawId, matchedIso);
      if (existingByKey[key] !== undefined) {
        throw new Error("The sheet already contains duplicate id/date records. Remove duplicates before importing.");
      }
      existingByKey[key] = startRow + i;
    }
  }
  return existingByKey;
}

function applyUpdates(sheet, spreadsheetId, sheetTitle, updates) {
  applyRowRangeUpdates(sheet, spreadsheetId, sheetTitle, updates, 1, EXPECTED_HEADERS.length, "USER_ENTERED");
}

function applyRowRangeUpdates(sheet, spreadsheetId, sheetTitle, updates, startCol, numCols, valueInputOption) {
  if (updates.length === 0) return;
  updates.sort(function (a, b) { return a.rowNumber - b.rowNumber; });
  const blocks = [];
  updates.forEach(function (item) {
    const lastBlock = blocks.length > 0 ? blocks[blocks.length - 1] : null;
    if (lastBlock && item.rowNumber === lastBlock.endRow + 1) {
      lastBlock.endRow = item.rowNumber;
      lastBlock.rows.push(item.values);
    } else {
      blocks.push({
        startRow: item.rowNumber,
        endRow: item.rowNumber,
        rows: [item.values]
      });
    }
  });

  if (hasSheetsApi()) {
    const quotedTitle = quoteSheetName(sheetTitle);
    const startColLetter = String.fromCharCode(64 + startCol);
    const endColLetter = String.fromCharCode(64 + startCol + numCols - 1);
    for (let i = 0; i < blocks.length; i += BATCH_UPDATE_MAX_RANGES) {
      const slice = blocks.slice(i, i + BATCH_UPDATE_MAX_RANGES).map(function (block) {
        return {
          range: quotedTitle + "!" + startColLetter + block.startRow + ":" + endColLetter + block.endRow,
          values: block.rows
        };
      });
      Sheets.Spreadsheets.Values.batchUpdate({
        valueInputOption: valueInputOption,
        data: slice
      }, spreadsheetId);
    }
  } else {
    blocks.forEach(function (block) {
      sheet.getRange(block.startRow, startCol, block.rows.length, numCols).setValues(block.rows);
    });
  }
}

function parseDateSortKey(rawDate, useSheetsApi, tz) {
  if (rawDate === "" || rawDate === null || rawDate === undefined) return null;
  if (useSheetsApi) {
    if (typeof rawDate === "number" && Number.isFinite(rawDate)) {
      return Math.floor(rawDate);
    }
    const text = String(rawDate).trim().slice(0, 10);
    if (/^\d{4}-\d{2}-\d{2}$/.test(text)) {
      return isoToSerial(text);
    }
    return null;
  }
  if (isDateValue(rawDate)) {
    const ms = rawDate.getTime();
    return Number.isFinite(ms) ? ms : null;
  }
  if (typeof rawDate === "number" && Number.isFinite(rawDate)) {
    const iso = serialToIso(rawDate);
    return Utilities.parseDate(iso + " 00:00:00", tz, "yyyy-MM-dd HH:mm:ss").getTime();
  }
  const text = String(rawDate).trim().slice(0, 10);
  if (/^\d{4}-\d{2}-\d{2}$/.test(text)) {
    return Utilities.parseDate(text + " 00:00:00", tz, "yyyy-MM-dd HH:mm:ss").getTime();
  }
  return null;
}

function sortKeyToIso(key, useSheetsApi, tz) {
  if (key === null || key === undefined) return "";
  return useSheetsApi ? serialToIso(key) : Utilities.formatDate(new Date(key), tz, "yyyy-MM-dd");
}

function compareStationIds(a, b) {
  const numA = Number(a.id);
  const numB = Number(b.id);
  if (Number.isFinite(numA) && Number.isFinite(numB) && numA !== numB) {
    return numA - numB;
  }
  return String(a.id).localeCompare(String(b.id), undefined, { numeric: true, sensitivity: "base" });
}

function scanNameConflicts(sheet, spreadsheet) {
  const lastRow = sheet.getLastRow();
  const spreadsheetId = spreadsheet.getId();
  const spreadsheetName = spreadsheet.getName();
  if (lastRow <= 1) {
    return {
      ok: true,
      spreadsheetId: spreadsheetId,
      spreadsheetName: spreadsheetName,
      conflicts: [],
      scannedRows: 0
    };
  }

  const useSheetsApi = hasSheetsApi();
  const quotedTitle = quoteSheetName(sheet.getName());
  const tz = Session.getScriptTimeZone();
  const byId = Object.create(null);
  let scannedRows = 0;

  for (let startRow = 2; startRow <= lastRow; startRow += COLUMN_CHUNK_SIZE) {
    const endRow = Math.min(lastRow, startRow + COLUMN_CHUNK_SIZE - 1);
    const rowCount = endRow - startRow + 1;
    const rows = useSheetsApi
      ? ((Sheets.Spreadsheets.Values.get(spreadsheetId, quotedTitle + "!A" + startRow + ":C" + endRow, {
          valueRenderOption: "UNFORMATTED_VALUE",
          dateTimeRenderOption: "SERIAL_NUMBER"
        }).values) || [])
      : sheet.getRange(startRow, 1, rowCount, 3).getValues();

    for (let i = 0; i < rows.length; i++) {
      const row = rows[i];
      if (!row || row.length === 0) continue;
      const rawId = row[0];
      const idKey = rawId === null || rawId === undefined ? "" : String(rawId).trim();
      if (!idKey) continue;

      const rawName = row[1];
      const cnName = rawName === null || rawName === undefined ? "" : String(rawName).trim();
      if (!cnName) continue;

      scannedRows++;
      const dateKey = parseDateSortKey(row[2], useSheetsApi, tz);

      let station = byId[idKey];
      if (!station) {
        station = { id: idKey, totalRows: 0, variants: Object.create(null) };
        byId[idKey] = station;
      }
      station.totalRows++;

      let variant = station.variants[cnName];
      if (!variant) {
        variant = { cn_name: cnName, count: 0, minDateKey: null, maxDateKey: null };
        station.variants[cnName] = variant;
      }
      variant.count++;

      if (dateKey !== null) {
        if (variant.minDateKey === null || dateKey < variant.minDateKey) {
          variant.minDateKey = dateKey;
        }
        if (variant.maxDateKey === null || dateKey > variant.maxDateKey) {
          variant.maxDateKey = dateKey;
        }
      }
    }
  }

  const conflicts = [];
  Object.keys(byId).forEach(function (idKey) {
    const station = byId[idKey];
    const variantNames = Object.keys(station.variants);
    if (variantNames.length < 2) return;

    const variants = variantNames.map(function (name) {
      const v = station.variants[name];
      return {
        cn_name: v.cn_name,
        count: v.count,
        minDate: sortKeyToIso(v.minDateKey, useSheetsApi, tz),
        maxDate: sortKeyToIso(v.maxDateKey, useSheetsApi, tz)
      };
    });

    variants.sort(function (a, b) {
      if (a.maxDate !== b.maxDate) {
        if (!a.maxDate) return 1;
        if (!b.maxDate) return -1;
        return b.maxDate.localeCompare(a.maxDate);
      }
      if (a.count !== b.count) return b.count - a.count;
      return a.cn_name.localeCompare(b.cn_name);
    });

    conflicts.push({
      id: station.id,
      totalRows: station.totalRows,
      variants: variants
    });
  });

  conflicts.sort(compareStationIds);
  return {
    ok: true,
    spreadsheetId: spreadsheetId,
    spreadsheetName: spreadsheetName,
    conflicts: conflicts,
    scannedRows: scannedRows
  };
}

function unifyNames(sheet, spreadsheet, mappings) {
  if (!Array.isArray(mappings) || mappings.length === 0) {
    throw new Error("No station name mappings were provided.");
  }

  const targetById = Object.create(null);
  const updatedCountById = Object.create(null);
  const cleanedMappings = [];
  mappings.forEach(function (item) {
    const rawId = item ? item.id : "";
    if ((typeof rawId !== "string" && typeof rawId !== "number") || String(rawId).trim() === "") {
      throw new Error("Each unification item needs a valid id.");
    }
    const idKey = String(rawId).trim();
    const targetName = item && item.cn_name !== null && item.cn_name !== undefined
      ? String(item.cn_name).trim()
      : "";
    if (!targetName) {
      throw new Error("Each unification item needs a non-empty cn_name.");
    }
    if (targetById[idKey] !== undefined) {
      throw new Error("Duplicate station id in unification request: " + idKey);
    }
    targetById[idKey] = targetName;
    updatedCountById[idKey] = 0;
    cleanedMappings.push({ id: idKey, cn_name: targetName });
  });

  const lastRow = sheet.getLastRow();
  const spreadsheetId = spreadsheet.getId();
  const sheetTitle = sheet.getName();
  const spreadsheetName = spreadsheet.getName();

  if (lastRow <= 1) {
    return {
      ok: true,
      spreadsheetId: spreadsheetId,
      spreadsheetName: spreadsheetName,
      stationsRequested: cleanedMappings.length,
      stationsUpdated: 0,
      rowsUpdated: 0,
      details: cleanedMappings.map(function (m) {
        return { id: m.id, cn_name: m.cn_name, rowsUpdated: 0 };
      })
    };
  }

  const useSheetsApi = hasSheetsApi();
  const quotedTitle = quoteSheetName(sheetTitle);
  const updates = [];

  for (let startRow = 2; startRow <= lastRow; startRow += COLUMN_CHUNK_SIZE) {
    const endRow = Math.min(lastRow, startRow + COLUMN_CHUNK_SIZE - 1);
    const rowCount = endRow - startRow + 1;
    const rows = useSheetsApi
      ? ((Sheets.Spreadsheets.Values.get(spreadsheetId, quotedTitle + "!A" + startRow + ":B" + endRow, {
          valueRenderOption: "UNFORMATTED_VALUE"
        }).values) || [])
      : sheet.getRange(startRow, 1, rowCount, 2).getValues();

    for (let i = 0; i < rows.length; i++) {
      const row = rows[i];
      if (!row || row.length === 0) continue;
      const rawId = row[0];
      const idKey = rawId === null || rawId === undefined ? "" : String(rawId).trim();
      if (!idKey || targetById[idKey] === undefined) continue;

      const targetName = targetById[idKey];
      const currentName = row[1] === null || row[1] === undefined ? "" : String(row[1]);
      if (currentName === targetName) continue;

      updates.push({ rowNumber: startRow + i, values: [targetName] });
      updatedCountById[idKey] += 1;
    }
  }

  if (updates.length > 0) {
    applyRowRangeUpdates(sheet, spreadsheetId, sheetTitle, updates, 2, 1, "RAW");
    SpreadsheetApp.flush();
  }

  let stationsUpdated = 0;
  const details = cleanedMappings.map(function (m) {
    const count = updatedCountById[m.id];
    if (count > 0) stationsUpdated += 1;
    return { id: m.id, cn_name: m.cn_name, rowsUpdated: count };
  });

  return {
    ok: true,
    spreadsheetId: spreadsheetId,
    spreadsheetName: spreadsheetName,
    stationsRequested: cleanedMappings.length,
    stationsUpdated: stationsUpdated,
    rowsUpdated: updates.length,
    details: details
  };
}

function formatCellValue(value) {
  if (value === null || value === undefined) return "";
  if (typeof value === "string") return value.trim();
  return value;
}

function queryRecords(sheet, spreadsheet, payload) {
  let stationIds = null;
  if (payload.action === "queryByStationIds") {
    if (!Array.isArray(payload.stationIds) || !payload.stationIds.length) {
      throw new Error("Provide at least one station ID.");
    }
    stationIds = new Set(payload.stationIds.map(function (id) { return String(id).trim(); }));
    if (stationIds.has("")) throw new Error("Station IDs cannot be blank.");
  }
  const filterBy = String((payload && payload.filterBy) || "").trim();
  if (filterBy !== "id" && filterBy !== "cn_name") {
    throw new Error("Filter type must be id or cn_name.");
  }
  const keyword = String((payload && payload.keyword) || "").trim();
  const keywordLower = keyword.toLowerCase();
  const startDate = String((payload && payload.startDate) || "").trim();
  const endDate = String((payload && payload.endDate) || "").trim();

  if (startDate && !/^\d{4}-\d{2}-\d{2}$/.test(startDate)) {
    throw new Error("Start date must use YYYY-MM-DD.");
  }
  if (endDate && !/^\d{4}-\d{2}-\d{2}$/.test(endDate)) {
    throw new Error("End date must use YYYY-MM-DD.");
  }
  if (startDate && endDate && startDate > endDate) {
    throw new Error("Start date cannot be after end date.");
  }
  if (!keyword && !startDate && !endDate && !stationIds) {
    throw new Error("Enter a keyword or select at least one date.");
  }

  const lastRow = sheet.getLastRow();
  if (lastRow <= 1) {
    return {
      ok: true,
      spreadsheetId: spreadsheet.getId(),
      spreadsheetName: spreadsheet.getName(),
      columns: EXPECTED_HEADERS,
      rows: [],
      total: 0
    };
  }

  const spreadsheetId = spreadsheet.getId();
  const sheetTitle = sheet.getName();
  const tz = Session.getScriptTimeZone();
  let candidateRowNumbers;

  const narrowDateRange = Boolean(
    startDate && endDate && (isoToSerial(endDate) - isoToSerial(startDate) <= 3)
  );

  if (stationIds) {
    candidateRowNumbers = scanStationMatchingRows(
      sheet, spreadsheetId, sheetTitle, lastRow, stationIds, filterBy, keywordLower, startDate, endDate, tz
    );
  } else if (!keyword) {
    candidateRowNumbers = scanDateMatchingRows(sheet, spreadsheetId, sheetTitle, lastRow, startDate, endDate, tz);
  } else if (filterBy === "cn_name" && narrowDateRange) {
    candidateRowNumbers = scanDateMatchingRows(sheet, spreadsheetId, sheetTitle, lastRow, startDate, endDate, tz);
  } else {
    const colIndex = filterBy === "id" ? 1 : 2;
    const finder = sheet.getRange(2, colIndex, lastRow - 1, 1)
      .createTextFinder(keyword)
      .matchCase(false)
      .matchEntireCell(filterBy === "id")
      .useRegularExpression(false);
    const cells = finder.findAll();
    const seen = new Set();
    candidateRowNumbers = [];
    cells.forEach(function (cell) {
      const rowNum = cell.getRow();
      if (!seen.has(rowNum)) {
        seen.add(rowNum);
        candidateRowNumbers.push(rowNum);
      }
    });
    candidateRowNumbers.sort(function (a, b) { return a - b; });

    if (candidateRowNumbers.length > 2000 && (startDate || endDate)) {
      const dateRows = scanDateMatchingRows(sheet, spreadsheetId, sheetTitle, lastRow, startDate, endDate, tz);
      const textSet = new Set(candidateRowNumbers);
      candidateRowNumbers = dateRows.filter(function (r) { return textSet.has(r); });
    }
  }

  if (candidateRowNumbers.length === 0) {
    return {
      ok: true,
      spreadsheetId: spreadsheetId,
      spreadsheetName: spreadsheet.getName(),
      columns: EXPECTED_HEADERS,
      rows: [],
      total: 0
    };
  }

  const fetchedRows = fetchRowsByNumbers(sheet, spreadsheetId, sheetTitle, candidateRowNumbers);
  const matchedRows = [];
  fetchedRows.forEach(function (row) {
    const rowId = row[0] === null || row[0] === undefined ? "" : String(row[0]).trim();
    const rowCnName = row[1] === null || row[1] === undefined ? "" : String(row[1]).trim();
    const rowDate = normalizeDate(row[2], tz);
    if (stationIds && !stationIds.has(rowId)) return;
    if (!rowId && !rowCnName && !rowDate) {
      return;
    }
    if (keyword) {
      if (filterBy === "id") {
        if (rowId.toLowerCase() !== keywordLower) return;
      } else {
        if (rowCnName.toLowerCase().indexOf(keywordLower) === -1) return;
      }
    }
    if (startDate || endDate) {
      if (!rowDate) return;
      if (startDate && rowDate < startDate) return;
      if (endDate && rowDate > endDate) return;
    }

    matchedRows.push([
      typeof row[0] === "number" ? row[0] : rowId,
      rowCnName,
      rowDate,
      formatCellValue(row[3]),
      formatCellValue(row[4]),
      formatCellValue(row[5]),
      row[6] === null || row[6] === undefined ? "" : String(row[6]).trim()
    ]);
  });

  return {
    ok: true,
    spreadsheetId: spreadsheetId,
    spreadsheetName: spreadsheet.getName(),
    columns: EXPECTED_HEADERS,
    rows: matchedRows,
    total: matchedRows.length
  };
}

function scanStationMatchingRows(sheet, spreadsheetId, sheetTitle, lastRow, stationIds, filterBy, keywordLower, startDate, endDate, tz) {
  const useSheetsApi = hasSheetsApi();
  const quotedTitle = quoteSheetName(sheetTitle);
  const matched = [];
  for (let startRow = 2; startRow <= lastRow; startRow += COLUMN_CHUNK_SIZE) {
    const endRow = Math.min(lastRow, startRow + COLUMN_CHUNK_SIZE - 1);
    const values = useSheetsApi
      ? ((Sheets.Spreadsheets.Values.get(spreadsheetId, quotedTitle + "!A" + startRow + ":C" + endRow, {
          valueRenderOption: "UNFORMATTED_VALUE",
          dateTimeRenderOption: "SERIAL_NUMBER"
        }).values) || [])
      : sheet.getRange(startRow, 1, endRow - startRow + 1, 3).getValues();
    for (let i = 0; i < values.length; i++) {
      const row = values[i] || [];
      const id = row[0] === null || row[0] === undefined ? "" : String(row[0]).trim();
      if (!stationIds.has(id)) continue;
      if (keywordLower) {
        const text = filterBy === "id" ? id : String(row[1] == null ? "" : row[1]).trim();
        if (filterBy === "id" ? text.toLowerCase() !== keywordLower : text.toLowerCase().indexOf(keywordLower) === -1) continue;
      }
      if (startDate || endDate) {
        const rowDate = normalizeDate(row[2], tz);
        if (!rowDate || (startDate && rowDate < startDate) || (endDate && rowDate > endDate)) continue;
      }
      matched.push(startRow + i);
    }
  }
  return matched;
}

function scanDateMatchingRows(sheet, spreadsheetId, sheetTitle, lastRow, startDate, endDate, tz) {
  const useSheetsApi = hasSheetsApi();
  const quotedTitle = quoteSheetName(sheetTitle);
  const startSerial = startDate ? isoToSerial(startDate) : -Infinity;
  const endSerial = endDate ? isoToSerial(endDate) : Infinity;
  const startMs = (!useSheetsApi && startDate)
    ? Utilities.parseDate(startDate + " 00:00:00", tz, "yyyy-MM-dd HH:mm:ss").getTime()
    : -Infinity;
  const endMs = (!useSheetsApi && endDate)
    ? Utilities.parseDate(endDate + " 23:59:59", tz, "yyyy-MM-dd HH:mm:ss").getTime()
    : Infinity;

  const matched = [];
  for (let startRow = 2; startRow <= lastRow; startRow += COLUMN_CHUNK_SIZE) {
    const endRow = Math.min(lastRow, startRow + COLUMN_CHUNK_SIZE - 1);
    const rowCount = endRow - startRow + 1;
    const values = useSheetsApi
      ? ((Sheets.Spreadsheets.Values.get(spreadsheetId, quotedTitle + "!C" + startRow + ":C" + endRow, {
          valueRenderOption: "UNFORMATTED_VALUE",
          dateTimeRenderOption: "SERIAL_NUMBER"
        }).values) || [])
      : sheet.getRange(startRow, 3, rowCount, 1).getValues();

    for (let i = 0; i < values.length; i++) {
      const cell = values[i] ? values[i][0] : "";
      if (cell === "" || cell === null || cell === undefined) continue;
      if (typeof cell === "number") {
        const serial = Math.floor(cell);
        if (serial >= startSerial && serial <= endSerial) {
          matched.push(startRow + i);
        }
      } else if (isDateValue(cell)) {
        const ms = cell.getTime();
        if (ms >= startMs && ms <= endMs) {
          matched.push(startRow + i);
        }
      } else {
        const text = String(cell).trim().slice(0, 10);
        if (text && (!startDate || text >= startDate) && (!endDate || text <= endDate)) {
          matched.push(startRow + i);
        }
      }
    }
  }
  return matched;
}

function mergeRowIntervals(rowNumbers, maxGap) {
  const intervals = [];
  rowNumbers.forEach(function (rowNum) {
    const last = intervals.length > 0 ? intervals[intervals.length - 1] : null;
    if (last && rowNum - last.end <= maxGap + 1) {
      last.end = rowNum;
    } else {
      intervals.push({ start: rowNum, end: rowNum });
    }
  });
  return intervals;
}

function fetchRowsByNumbers(sheet, spreadsheetId, sheetTitle, rowNumbers) {
  const gap = hasSheetsApi() ? RANGE_MERGE_GAP : 30;
  const intervals = mergeRowIntervals(rowNumbers, gap);
  const wantedSet = new Set(rowNumbers);
  const results = [];

  if (hasSheetsApi()) {
    const quotedTitle = quoteSheetName(sheetTitle);
    const endColLetter = String.fromCharCode(64 + EXPECTED_HEADERS.length);
    for (let i = 0; i < intervals.length; i += BATCH_GET_MAX_RANGES) {
      const chunk = intervals.slice(i, i + BATCH_GET_MAX_RANGES);
      const ranges = chunk.map(function (iv) {
        return quotedTitle + "!A" + iv.start + ":" + endColLetter + iv.end;
      });
      const resp = Sheets.Spreadsheets.Values.batchGet(spreadsheetId, {
        ranges: ranges,
        valueRenderOption: "UNFORMATTED_VALUE",
        dateTimeRenderOption: "SERIAL_NUMBER"
      });
      const valueRanges = resp.valueRanges || [];
      for (let j = 0; j < chunk.length; j++) {
        const iv = chunk[j];
        const rows = (valueRanges[j] && valueRanges[j].values) || [];
        for (let r = iv.start; r <= iv.end; r++) {
          if (wantedSet.has(r)) {
            results.push(rows[r - iv.start] || []);
          }
        }
      }
    }
  } else {
    intervals.forEach(function (iv) {
      const rows = sheet.getRange(iv.start, 1, iv.end - iv.start + 1, EXPECTED_HEADERS.length).getValues();
      for (let r = iv.start; r <= iv.end; r++) {
        if (wantedSet.has(r)) {
          results.push(rows[r - iv.start] || []);
        }
      }
    });
  }
  return results;
}

function isoToSerial(iso) {
  const parts = iso.split("-");
  const utcMs = Date.UTC(Number(parts[0]), Number(parts[1]) - 1, Number(parts[2]));
  return Math.round((utcMs - SHEETS_EPOCH_UTC_MS) / 86400000);
}

function serialToIso(serial) {
  const d = new Date(SHEETS_EPOCH_UTC_MS + Math.floor(serial) * 86400000);
  const y = d.getUTCFullYear();
  const m = String(d.getUTCMonth() + 1).padStart(2, "0");
  const day = String(d.getUTCDate()).padStart(2, "0");
  return y + "-" + m + "-" + day;
}

function validateRecord(record) {
  if (!record || (typeof record.id !== "string" && typeof record.id !== "number") || String(record.id).trim() === "") {
    throw new Error("Each row needs an id.");
  }
  const cnName = String(record.cn_name || "").trim();
  if (!cnName) throw new Error("Each row needs a cn_name.");
  const date = String(record.date || "").trim();
  if (!/^\d{4}-\d{2}-\d{2}$/.test(date)) throw new Error("Each row date must use YYYY-MM-DD.");
  const min = optionalNumber(record.min, "min");
  const max = optionalNumber(record.max, "max");
  const avg = optionalNumber(record.avg, "avg");
  if (min === "" && max === "" && avg === "") {
    throw new Error("A row must contain at least one temperature value.");
  }
  const dataNote = record.data_note === null || record.data_note === undefined
    ? ""
    : String(record.data_note).trim();
  return [record.id, cnName, date, min, max, avg, dataNote];
}

function optionalNumber(value, name) {
  if (value === null || value === undefined) return "";
  if (typeof value === "string") {
    value = value.trim();
    if (value === "") return "";
  }
  if (typeof value === "boolean") {
    throw new Error(name + " must be numeric.");
  }
  const number = Number(value);
  if (!Number.isFinite(number)) throw new Error(name + " must be numeric.");
  return number;
}

function isDateValue(value) {
  return value instanceof Date || Object.prototype.toString.call(value) === "[object Date]";
}

function normalizeDate(value, tz) {
  if (typeof value === "number") {
    return serialToIso(value);
  }
  if (isDateValue(value)) {
    return Utilities.formatDate(value, tz || Session.getScriptTimeZone(), "yyyy-MM-dd");
  }
  return String(value || "").trim().slice(0, 10);
}

function makeKey(id, date) {
  return String(id).trim() + "\u0000" + String(date).trim();
}

function jsonResponse(value) {
  return ContentService
    .createTextOutput(JSON.stringify(value))
    .setMimeType(ContentService.MimeType.JSON);
}
