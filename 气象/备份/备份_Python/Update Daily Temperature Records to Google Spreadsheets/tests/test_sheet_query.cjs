const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '..', 'apps_script', 'Code.gs'), 'utf8');
const rows = [
  ['id', 'cn_name', 'date', 'min', 'max', 'avg', 'data_note'],
  [1, 'Station A', '2026-12-10', -10, -2, -6, ''],
  [1, 'Station A', '2026-12-11', -9, -1, -5, ''],
  [2, 'Station B', '2026-12-10', -8, -2, -4, ''],
  ['004', 'Station D', '2026-12-10', -7, -1, -3, ''],
  [3, 'Station A', '2026-12-10', -6, -1, -3, ''],
];

function makeContext(useApi) {
  const range = (start, end, firstCol, lastCol) => rows.slice(start - 1, end)
    .map((row) => row.slice(firstCol - 1, lastCol));
  const sheet = {
    getName: () => 'Stations',
    getLastRow: () => rows.length,
    getRange: (start, col, count, width) => ({
      getValues: () => range(start, start + count - 1, col, col + width - 1),
    }),
  };
  const spreadsheet = { getId: () => 'sheet-id', getName: () => 'Records' };
  const readRange = (name) => {
    const match = /!A(\d+):([CG])(\d+)$/.exec(name);
    assert.ok(match, name);
    return { values: range(Number(match[1]), Number(match[3]), 1, match[2] === 'C' ? 3 : 7) };
  };
  const context = { Session: { getScriptTimeZone: () => 'UTC' } };
  if (useApi) {
    context.Sheets = { Spreadsheets: { Values: {
      get: (_, name) => readRange(name),
      batchGet: (_, options) => ({ valueRanges: options.ranges.map(readRange) }),
    } } };
  }
  vm.runInNewContext(source, context);
  return { context, sheet, spreadsheet };
}

for (const useApi of [false, true]) {
  test(`station IDs, name and inclusive dates combine (${useApi ? 'Sheets API' : 'SpreadsheetApp'})`, () => {
    const { context, sheet, spreadsheet } = makeContext(useApi);
    const result = context.queryRecords(sheet, spreadsheet, {
      action: 'queryByStationIds', stationIds: ['1', '004'], filterBy: 'cn_name',
      keyword: 'station a', startDate: '2026-12-10', endDate: '2026-12-10',
    });
    assert.equal(result.total, 1);
    assert.equal(result.rows[0][0], 1);
    const byId = context.queryRecords(sheet, spreadsheet, {
      action: 'queryByStationIds', stationIds: ['1', '004'], filterBy: 'id', keyword: '004',
    });
    assert.equal(byId.total, 1);
    assert.equal(byId.rows[0][0], '004');
  });

  test(`metadata-only queries and invalid IDs (${useApi ? 'Sheets API' : 'SpreadsheetApp'})`, () => {
    const { context, sheet, spreadsheet } = makeContext(useApi);
    const result = context.queryRecords(sheet, spreadsheet, {
      action: 'queryByStationIds', stationIds: ['1', '004'], filterBy: 'id',
    });
    assert.equal(result.total, 3);
    assert.throws(() => context.queryRecords(sheet, spreadsheet, {
      action: 'queryByStationIds', stationIds: [], filterBy: 'id',
    }), /station ID/);
  });
}
