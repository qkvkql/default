import { array_of_stations_by_different_filters } from './stations_data.js';

const base_title = '冷榜';
const defaultNameColor = '#7785ac';
const countryColors = [{ 'country': '蒙古', 'hexCode': '#4cc9f0' }, { 'country': '俄罗斯', 'hexCode': '#aaf683' }, { 'country': '中国', 'hexCode': '#ffffff' }];
const temperatureRange = [-110, 60];
const extremeColors = { 'dark': '#0000cc', 'bright': '#ffff00' };
const th_ev = [-55, 0, 35]; //给极值数值上色时，对应的颜色亮暗分界气温

// --- 1. CONFIGURATIONS ---
const versions = {
    classic: {
        columns: ["icon1", "cn_name", "min", "max", "avg", "latitude", "elev"],
        headers: ['🌏', '地点', '最低气温', '最高气温', '平均气温', '纬度', '海拔'],
        widths: [5, 24, 17, 17, 17, 10, 10]
    },
    stereotype: {
        columns: ["icon1", "cn_name", "min", "max", "avg", "stereotype"],
        headers: ['🌏', '地点', '最低气温', '最高气温', '平均气温', '🪪'],
        widths: [5, 24, 17, 17, 17, 20]
    }
};

let currentVersion = 'stereotype';
let currentWidths = [...versions[currentVersion].widths];

// DOM Elements
const sourceSelect = document.getElementById('data-source');
const stationCount = document.getElementById('station-count');
const btnLoad = document.getElementById('btn-load');
const tableBody = document.getElementById('table-body');
const headerRow = document.getElementById('column-headers');
const authorCell = document.getElementById('author-cell');
const titleCell = document.getElementById('title-cell');
const dateCell = document.getElementById('date-cell');
const widthInputsContainer = document.getElementById('width-inputs-container');
const btnSubmitWidths = document.getElementById('btn-submit-widths');
const widthErrorMsg = document.getElementById('width-error-msg');
const versionRadios = document.getElementsByName('table-version');
const dateInput = document.getElementById('date-input');
const dateInputError = document.getElementById('date-input-error');
let reportDate = '';
const controlsWrapper = document.getElementById('controls-wrapper');
const controlsToggle = document.getElementById('controls-toggle');
const btnToolImprecise = document.getElementById('btn-tool-imprecise');
const btnToolDecimal = document.getElementById('btn-tool-decimal');
const btnResetAdjustments = document.getElementById('btn-reset-adjustments');
const toolStatusHint = document.getElementById('tool-status-hint');
const collapsedToolIndicator = document.getElementById('collapsed-tool-indicator');
const fontWarningBanner = document.getElementById('font-warning-banner');
const dataTable = document.getElementById('data-table');
const rowPaddingSlider = document.getElementById('row-padding-slider');
const rowPaddingInput = document.getElementById('row-padding-input');
const btnRowPaddingDec = document.getElementById('btn-row-padding-dec');
const btnRowPaddingInc = document.getElementById('btn-row-padding-inc');
const btnRowPaddingReset = document.getElementById('btn-row-padding-reset');
const rowHeightDisplay = document.getElementById('row-height-display');

const DEFAULT_ROW_PADDING_Y = 0;
const MIN_ROW_PADDING_Y = 0;
const MAX_ROW_PADDING_Y = 30;
let currentRowPaddingY = DEFAULT_ROW_PADDING_Y;

function updateRowHeightDisplay() {
    if (!rowHeightDisplay || !dataTable) return;
    const firstRow = tableBody.querySelector('tr');
    if (firstRow && firstRow.offsetHeight > 0) {
        rowHeightDisplay.textContent = `单行约 ${firstRow.offsetHeight}px | 整表总高 ${dataTable.offsetHeight}px`;
    } else {
        rowHeightDisplay.textContent = `上下内边距: ${currentRowPaddingY}px`;
    }
}

function applyDataRowPadding(value, syncInput = true) {
    const num = Number(value);
    if (!Number.isFinite(num)) return;
    const clamped = Math.round(Math.max(MIN_ROW_PADDING_Y, Math.min(MAX_ROW_PADDING_Y, num)));
    currentRowPaddingY = clamped;
    if (dataTable) {
        dataTable.style.setProperty('--data-row-padding-y', `${clamped}px`);
    }
    if (rowPaddingSlider) rowPaddingSlider.value = String(clamped);
    if (syncInput && rowPaddingInput) rowPaddingInput.value = String(clamped);
    updateRowHeightDisplay();
}

function updateRowPaddingControls() {
    [rowPaddingSlider, rowPaddingInput, btnRowPaddingDec, btnRowPaddingInc, btnRowPaddingReset]
        .forEach(control => {
            if (control) control.disabled = false;
        });
    if (dataTable) {
        dataTable.style.setProperty('--data-row-padding-y', `${currentRowPaddingY}px`);
    }
}

if (rowPaddingSlider) {
    rowPaddingSlider.addEventListener('input', (e) => applyDataRowPadding(e.target.value));
}
if (rowPaddingInput) {
    rowPaddingInput.addEventListener('input', (e) => {
        if (e.target.value === '') return;
        applyDataRowPadding(e.target.value, false);
    });
    rowPaddingInput.addEventListener('change', (e) => {
        applyDataRowPadding(e.target.value === '' ? DEFAULT_ROW_PADDING_Y : e.target.value, true);
    });
}
if (btnRowPaddingDec) {
    btnRowPaddingDec.addEventListener('click', () => applyDataRowPadding(currentRowPaddingY - 1));
}
if (btnRowPaddingInc) {
    btnRowPaddingInc.addEventListener('click', () => applyDataRowPadding(currentRowPaddingY + 1));
}
if (btnRowPaddingReset) {
    btnRowPaddingReset.addEventListener('click', () => applyDataRowPadding(DEFAULT_ROW_PADDING_Y));
}

applyDataRowPadding(DEFAULT_ROW_PADDING_Y);

function isFontAvailable(fontName) {
    const canvas = document.createElement('canvas');
    const ctx = canvas.getContext('2d');
    if (!ctx) return false;

    const testText = 'mmmmmmmmmmlli0123456789冷榜最高最低平均气温℃';
    const baseFonts = ['monospace', 'serif', 'sans-serif'];

    return baseFonts.some(baseFont => {
        ctx.font = `bold 72px ${baseFont}`;
        const baseMetrics = ctx.measureText(testText);

        ctx.font = `bold 72px "${fontName}", ${baseFont}`;
        const targetMetrics = ctx.measureText(testText);

        return targetMetrics.width !== baseMetrics.width
            || targetMetrics.actualBoundingBoxAscent !== baseMetrics.actualBoundingBoxAscent
            || targetMetrics.actualBoundingBoxDescent !== baseMetrics.actualBoundingBoxDescent;
    });
}

function checkRequiredNotoFont() {
    if (!fontWarningBanner) return;
    const hasNotoSansSC = isFontAvailable('Noto Sans SC');
    fontWarningBanner.style.display = hasNotoSansSC ? 'none' : 'block';
}

checkRequiredNotoFont();
if (document.fonts && document.fonts.ready) {
    document.fonts.ready.then(checkRequiredNotoFont);
}

// --- 2. INITIALIZE DROPDOWN ---
const preferredSourceOrder = ['汇总', '各区最冷', '各区最热', '明星站', '东亚', '西伯利亚'];
const sourceKeys = Object.keys(array_of_stations_by_different_filters);
const orderedSourceKeys = [
    ...preferredSourceOrder.filter(key => sourceKeys.includes(key)),
    ...sourceKeys.filter(key => !preferredSourceOrder.includes(key)),
];
orderedSourceKeys.forEach(key => {
    const option = document.createElement('option');
    option.value = key;
    option.innerText = key;
    sourceSelect.appendChild(option);
});

// Version Toggle Logic
versionRadios.forEach(radio => {
    radio.addEventListener('change', (e) => {
        currentVersion = e.target.value;
        currentWidths = [...versions[currentVersion].widths];
        renderWidthInputs();
        loadDataToTable(sourceSelect.value);
    });
});

// Width Submission Logic
btnSubmitWidths.addEventListener('click', () => {
    const inputs = widthInputsContainer.querySelectorAll('input');
    const newWidths = Array.from(inputs).map(input => parseFloat(input.value) || 0);
    const sum = newWidths.reduce((a, b) => a + b, 0);

    if (Math.abs(sum - 100) > 0.01) {
        widthErrorMsg.innerText = `总宽度需为100% (当前: ${sum.toFixed(1)}%)`;
    } else {
        widthErrorMsg.innerText = '';
        currentWidths = newWidths;
        loadDataToTable(sourceSelect.value);
    }
});

function renderWidthInputs() {
    widthInputsContainer.innerHTML = '';
    const config = versions[currentVersion];
    config.headers.forEach((header, index) => {
        const div = document.createElement('div');
        div.className = 'width-input-item';
        div.innerHTML = `
            <span>${header}</span>
            <input type="number" step="0.1" value="${currentWidths[index]}">
        `;
        widthInputsContainer.appendChild(div);
    });
}

// select 标签 value 发生变化时就立刻 加载数据，无需点击确定
sourceSelect.addEventListener('change', () => {
    loadDataToTable(sourceSelect.value);
});

function isValidReportDate(value) {
    const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
    if (!match) return false;
    const [, yearText, monthText, dayText] = match;
    const year = Number(yearText);
    const month = Number(monthText);
    const day = Number(dayText);
    if (year < 1 || month < 1 || month > 12 || day < 1) return false;
    const date = new Date(0);
    date.setUTCFullYear(year, month - 1, day);
    return date.getUTCFullYear() === year && date.getUTCMonth() === month - 1 && date.getUTCDate() === day;
}

function applyReportDate() {
    const valid = isValidReportDate(dateInput.value);
    dateInput.setAttribute('aria-invalid', String(!valid));
    dateInputError.hidden = valid;
    if (!valid || dateInput.value === reportDate) return;
    reportDate = dateInput.value;
    loadDataToTable(sourceSelect.value);
}

dateInput.addEventListener('input', () => {
    dateInput.removeAttribute('aria-invalid');
    dateInputError.hidden = true;
});
dateInput.addEventListener('change', applyReportDate);
dateInput.addEventListener('keydown', event => {
    if (event.key === 'Enter') {
        event.preventDefault();
        applyReportDate();
    }
});

// Load the first dataset by default on startup
window.onload = () => {
    reportDate = getCurrentDateByOffset(8);
    dateInput.value = reportDate;
    renderWidthInputs();
    loadDataToTable(sourceSelect.value);
};

// --- 3. LOAD DATA LOGIC ---
btnLoad.addEventListener('click', () => {
    loadDataToTable(sourceSelect.value);
});

// Collapsible Logic
controlsToggle.addEventListener('click', () => {
    controlsWrapper.classList.toggle('collapsed');
    const isCollapsed = controlsWrapper.classList.contains('collapsed');
    controlsToggle.querySelector('.toggle-text').innerText = isCollapsed ? '展开控制面板' : '收起控制面板';
});

function loadDataToTable(sourceKey) {
    updateRowPaddingControls();

    const originalData = array_of_stations_by_different_filters[sourceKey] ?? [];
    if (stationCount) {
        stationCount.textContent = `共 ${originalData.length.toLocaleString('zh-CN')} 个站点`;
    }
    let deepCopyData = JSON.parse(JSON.stringify(originalData));

    let whichSource;
    if (sourceKey === '各区最冷') {
        whichSource = sortTemperatureWinnerRows(deepCopyData, [
            { key: 'min', order: 'asc' },
            { key: 'max', order: 'asc' },
            { key: 'avg', order: 'asc' },
        ]);
    } else if (sourceKey === '各区最热') {
        whichSource = sortTemperatureWinnerRows(deepCopyData, [
            { key: 'max', order: 'desc' },
            { key: 'min', order: 'desc' },
            { key: 'avg', order: 'desc' },
        ]);
    } else {
        whichSource = multiAttributeSortSafe(deepCopyData, [
            { key: 'settlement', order: 'desc' },
        ]);
    }

    // Keep the table's sort order within each group, with East Asia first.
    const isEastAsia = station => station.east_asia === 'Y';
    whichSource = [
        ...whichSource.filter(isEastAsia),
        ...whichSource.filter(station => !isEastAsia(station)),
    ];

    const config = versions[currentVersion];
    const data = replaceAttributeNames(
        selectColumns(my_toFixed(whichSource), config.columns),
        config.headers
    );

    // Clear existing content
    headerRow.innerHTML = '';
    tableBody.innerHTML = '';

    const colGroup = document.getElementById('table-colgroup');
    colGroup.innerHTML = '';

    currentWidths.forEach(width => {
        const col = document.createElement('col');
        col.style.width = width + '%';
        colGroup.appendChild(col);
    });

    if (!data || data.length === 0) {
        tableBody.innerHTML = `<tr><td colspan="${config.columns.length}">No Data</td></tr>`;
        return;
    }

    // Set Date from input
    dateCell.innerText = reportDate;

    const columns = Object.keys(data[0]);

    // Keep the author and title in separate cells across the first five columns.
    authorCell.colSpan = 2;
    titleCell.colSpan = 3;
    dateCell.colSpan = columns.length - 5;
    titleCell.textContent = base_title;

    // --- RENDER HEADERS ---
    columns.forEach(colName => {
        const th = document.createElement('th');
        th.classList.add(`col-${colName}`);
        if (['最低气温', '最高气温', '平均气温'].includes(colName)) {
            th.innerText = colName + '℃';
        } else {
            th.innerText = colName;
        }
        headerRow.appendChild(th);
    });

    // --- 数值填色 ---
    data.forEach(row => {
        const tr = document.createElement('tr');
        columns.forEach((col) => {
            const td = document.createElement('td');
            td.innerText = row[col];

            if (['最低气温', '最高气温', '平均气温'].includes(col)) {
                if (row[col] != "" && Number(row[col]) > temperatureRange[0] && Number(row[col]) < temperatureRange[1]) {
                    setTemperatureStyle(td, row[col]);
                }
            }

            td.classList.add(`col-${col}`);
            if (col === '地点') {
                td.classList.add('data-td');
            }
            tr.appendChild(td);
        });

        tableBody.appendChild(tr);
    });

    // 地名、辅助数据填色及文字替换
    let tbodyRows = tableBody.querySelectorAll('tr');
    for (let i = 0; i < tbodyRows.length; i++) {
        const row = tbodyRows[i];
        const iconTd = row.querySelector('.col-🌏');
        const nameTd = row.querySelector('.col-地点');

        // Icon column
        iconTd.innerHTML = wrapIcons(whichSource[i]['icon1'] || '');
        iconTd.style.textAlign = 'center';
        iconTd.style.padding = '0';

        // Name styling
        const isStar = sourceSelect.value === '明星站';
        // export_to_html.py already combines prefix with cn_name for the UI data.
        const cnName = whichSource[i]['cn_name'];
        // Rule 1: Icon visibility - hide for Star, show otherwise
        const icon2 = isStar ? '' : wrapIcons(whichSource[i]['icon2']);

        // Use a flex container to allow name text wrapping while keeping icons right-aligned
        const nameContainer = document.createElement('div');
        nameContainer.className = 'name-container';
        const nameText = document.createElement('span');
        nameText.className = 'name-text';
        nameText.textContent = String(cnName ?? '');
        const nameIcons = document.createElement('span');
        nameIcons.className = 'name-icons';
        nameIcons.innerHTML = icon2;
        nameContainer.append(nameText, nameIcons);
        nameTd.replaceChildren(nameContainer);

        // Special column handling based on version
        if (currentVersion === 'classic') {
            const latTd = row.querySelector('.col-纬度');
            const elevTd = row.querySelector('.col-海拔');
            latTd.innerText = transformCoor(latTd.innerText);
            elevTd.innerText = elevTd.innerText === '' ? '' : elevTd.innerText + 'm';
        } else {
            // stereotype column
            const stereotypeTd = row.querySelector('.col-🪪, .col-stereotype');
            if (whichSource[i]['is_star'] != null && String(whichSource[i]['is_star']).trim() !== '') {
                stereotypeTd.classList.add('star-station-comment');
            }
            stereotypeTd.innerHTML = `
                <div>${whichSource[i]['stereotype']}</div>
            `;
        }

        // Country colors
        const country = whichSource[i]['country'];
        const matchedColor = countryColors.find(c => c.country === country);
        nameTd.style.color = matchedColor ? matchedColor.hexCode : defaultNameColor;
    }

    // Resizing fonts
    const allTds = tableBody.querySelectorAll('td');
    allTds.forEach(td => {
        if (td.innerText.trim() !== "") {
            fitTextToCell(td);
        }
    });

    // Extreme highlighting
    highlightExtremes(whichSource, tbodyRows);

    // Stations settled early always show the max cell with subdued styling.
    for (let i = 0; i < tbodyRows.length; i++) {
        if (whichSource[i]['note'] === '提前结算') {
            const maxTd = tbodyRows[i].querySelector('.col-最高气温');
            if (maxTd) {
                maxTd.style.backgroundColor = '#000000';
                maxTd.style.color = '#808080';
            }
        }
    }

    updateRowHeightDisplay();
}

function highlightExtremes(whichSource, tbodyRows) {
    let ea = { min: [], max: [], avg: [] };
    let other = { min: [], max: [], avg: [] };

    whichSource.forEach(o => {
        ['min', 'max', 'avg'].forEach(key => {
            const value = Number(o[key]);
            if (o[key] !== '' && Number.isFinite(value)
                && value > temperatureRange[0] && value < temperatureRange[1]) {
                (o['east_asia'] === 'Y' ? ea : other)[key].push(value);
            }
        });
    });

    const getExtremes = (arr) => ({ min: Math.min(...arr), max: Math.max(...arr) });
    const eaExt = { min: getExtremes(ea.min), max: getExtremes(ea.max), avg: getExtremes(ea.avg) };
    const oExt = { min: getExtremes(other.min), max: getExtremes(other.max), avg: getExtremes(other.avg) };

    for (let i = 0; i < tbodyRows.length; i++) {
        const isEA = whichSource[i]['east_asia'] === 'Y';
        const ext = isEA ? eaExt : oExt;

        [['min', '.col-最低气温'], ['max', '.col-最高气温'], ['avg', '.col-平均气温']]
            .forEach(([key, selector]) => {
                const cell = tbodyRows[i].querySelector(selector);
                if (!cell) return;
                const valueText = cell.innerText.trim();
                const val = Number(valueText);
                if (valueText !== '' && !isNaN(val)) {
                    if (val === ext[key].min || val === ext[key].max) {
                        setExtremeColor(cell, th_ev);
                    }
                }
            });
    }
}

// --- 4. EXPORT IMAGE LOGIC ---
/*
document.getElementById('btn-export').addEventListener('click', () => {
    const tableEl = document.getElementById('data-table');
    
    // Calculate full scroll width to ensure we capture hidden parts
    const fullWidth = tableEl.scrollWidth;
    const fullHeight = tableEl.scrollHeight;

    html2canvas(tableEl, {
        scale: 2, // High resolution
        backgroundColor: "#000000",
        width: fullWidth,
        height: fullHeight,
        windowWidth: fullWidth // Hint to browser to render full width
    }).then(canvas => {
        const link = document.createElement('a');
        link.download = `Report_${sourceSelect.value}.png`;
        link.href = canvas.toDataURL("image/png");
        link.click();
    });
});
*/

/**
 * Creates a new array containing only the specified columns.
 * @param {Array} data - The original list of dictionary objects.
 * @param {Array} columnsToKeep - An array of strings representing keys to keep.
 * @returns {Array} - The new filtered list.
 */
function selectColumns(data, columnsToKeep) {
    return data.map(record => {
        // Create a new empty object for this row
        const newRecord = {};

        // Loop through the columns we want to keep
        columnsToKeep.forEach(colName => {
            // Check if the original record actually has this column to avoid errors
            if (colName in record) {
                newRecord[colName] = record[colName];
            }
        });

        return newRecord;
    });
}

function my_toFixed(arrOfObj) {
    arrOfObj.forEach((o) => {
        if (o['min'] !== '') { o['min'] = o['min'].toFixed(1); }
        if (o['max'] !== '') { o['max'] = o['max'].toFixed(1); }
        if (o['avg'] !== '' && o['avg'] != null) {
            const isChineseAutomaticStation = o['country'] === '中国'
                && String(o['domes_id'] ?? '').trim() !== ''
                && String(o['USAF'] ?? '').trim() === ''
                && o['source'] !== '中央气象台';
            o['avg'] = o['avg'].toFixed(isChineseAutomaticStation ? 1 : 2);
        }
        if (o['latitude'] !== '') { o['latitude'] = o['latitude'].toFixed(2); }
        if (o['elev'] !== '') { o['elev'] = o['elev'].toFixed(0); }
    });
    return arrOfObj;
}

function replaceAttributeNames(dataArray, newNames) {
    return dataArray.map(obj => {
        const values = Object.values(obj);
        const oldKeys = Object.keys(obj);
        const newObj = {};

        oldKeys.forEach((key, index) => {
            const newKey = newNames[index] || key;
            newObj[newKey] = values[index];
        });

        return newObj;
    });
}

/**
 * Returns the current date in "YYYY-MM-DD" format for a specific timezone offset.
 * @param {number} offset - The timezone offset in hours (e.g., -5 for EST, 1 for CET).
 */
function getCurrentDateByOffset(offset) {
    const now = new Date();
    const targetTime = now.getTime() + (offset * 60 * 60 * 1000);
    const targetDate = new Date(targetTime);
    const year = targetDate.getUTCFullYear();
    const month = String(targetDate.getUTCMonth() + 1).padStart(2, '0'); // Months are 0-11
    const day = String(targetDate.getUTCDate()).padStart(2, '0');

    return `${year}-${month}-${day}`;
}

/**
 * Sets the background and font color of a table cell based on temperature.
 * @param {HTMLElement} tdElement - The table cell element (td).
 * @param {number|string} tempValue - The temperature value.
 */
function setTemperatureStyle(tdElement, tempValue) {
    /* 1. Validation: Ignore empty strings or null/undefined
    if (tempValue === "" || tempValue === null || tempValue === undefined) {
      return;
    }
    */

    const val = Number(tempValue);

    /* 2. Validation: Ignore non-numbers
    if (isNaN(val)) {
      return;
    }
    */

    // 3. Validation: Ignore values outside range (-90, 60)
    // (Assuming strict exclusion of -90 and 60 based on prompt phrasing)
    if (val <= -90 || val >= 60) {
        return;
    }

    // --- TASK 1: Set Background Color ---
    let bgColor = "";

    if (val <= -75) {
        bgColor = "#ffffff";
    } else if (val >= 54) {
        bgColor = "#000000";
    } else if (val > 0 && val < 1) {
        // Special gap case defined in prompt
        bgColor = "#6dcfea";
    } else if (val <= 0) {
        // NEGATIVE RANGE & ZERO (> -75 and <= 0)
        // Logic: The prompt follows a pattern where the hex corresponds to the Ceiling of the value.
        // Example: > -75 and <= -74 (Ceil -74) -> Index 0
        // Example: > -1 and <= 0 (Ceil 0) -> Last Index

        const negHexList = [
            "#fff4f9", "#fee9f3", "#fedfed", "#fdd4e7", "#fdc9e1", // -74 to -70
            "#fdbedb", "#fcb3d5", "#fca8ce", "#fb9dc8", "#fb92c2", // -69 to -65
            "#fb87bc", "#fa7cb6", "#fa72b0", "#f967aa", "#f95ca4", // -64 to -60
            "#f9519e", "#f84698", "#f83b91", "#f7308b", "#f72585", // -59 to -55
            "#f02488", "#ea228a", "#e3218d", "#dd1f8f", "#d61e92", // -54 to -50
            "#cf1d94", "#c91b97", "#c21a99", "#bc189c", "#b5179e", // -49 to -45
            "#ae16a1", "#a814a3", "#a113a6", "#9b11a8", "#9410ab", // -44 to -40
            "#8d0fad", "#860db0", "#800cb2", "#790ab5", "#7209b7", // -39 to -35
            "#6c09b5", "#670ab3", "#610ab1", "#5c0baf", "#560bad", // -34 to -30
            "#530bac", "#500bab", "#4e0caa", "#4b0ca9", "#480ca8", // -29 to -25
            "#450ca7", "#420ca6", "#400ca5", "#3d0ca4", "#3a0ca3", // -24 to -20
            "#3b15ab", "#3c1db2", "#3d26ba", "#3e2ec1", "#3f37c9", // -19 to -15
            "#403fd0", "#4148d8", "#4150df", "#4259e7", "#4361ee", // -14 to -10
            "#446bee", "#4576ee", "#4680ef", "#478bef", "#4895ef", // -9  to -5
            "#499fef", "#4aaaef", "#4ab4f0", "#4bbff0", "#4cc9f0"  // -4  to 0
        ];

        // Calculate index: -74 maps to 0. 0 maps to 74.
        const index = Math.ceil(val) + 74;
        // Safety check to ensure we pick a color if valid
        if (index >= 0 && index < negHexList.length) {
            bgColor = negHexList[index];
        }

    } else {
        // POSITIVE RANGE (>= 1 and < 54)
        // Logic: The prompt follows a pattern where the hex corresponds to the Floor of the value.
        // Example: >= 1 and < 2 (Floor 1) -> Index 0

        const posHexList = [
            "#8fd6e4", "#b0dcdd", "#d2e3d7", "#f3e9d1", "#f0e5c8", // 1 to 5
            "#eee0bf", "#ebdcb5", "#e9d7ac", "#e6d3a3", "#e3d39a", // 6 to 10
            "#e0d290", "#ded287", "#dbd17d", "#d8d174", "#d1ce6e", // 11 to 15
            "#cacc67", "#c4c961", "#bdc75a", "#b6c454", "#aebe44", // 16 to 20
            "#a6b834", "#9eb224", "#96ac14", "#8ea604", "#a3aa03", // 21 to 25
            "#b7ae02", "#ccb302", "#e0b701", "#f5bb00", "#efab01", // 26 to 30
            "#e99b01", "#e38a02", "#dd7a02", "#d76a03", "#d25f02", // 31 to 35
            "#cd5302", "#c94801", "#c43c01", "#bf3100", "#ae2b03", // 36 to 40
            "#9d2506", "#8b2008", "#7a1a0b", "#69140e", "#601410", // 41 to 45
            "#571412", "#4e1514", "#451516", "#3c1518", "#301113", // 46 to 50
            "#240d0e", "#18080a", "#0c0405"                        // 51 to 53
        ];

        // Calculate index: 1 maps to 0. 53 maps to 52.
        const index = Math.floor(val) - 1;
        if (index >= 0 && index < posHexList.length) {
            bgColor = posHexList[index];
        }
    }

    // Apply Background
    if (bgColor) tdElement.style.backgroundColor = bgColor;


    // --- TASK 2: Set Font Color ---
    // Condition for Black Text: val <= -55 OR (-5 < val < 35)
    // Condition for White Text: (-55 < val <= -5) OR val >= 35

    let fontColor = "";
    if (val <= -55 || (val > -5 && val < 35)) {
        fontColor = "#000000";
    } else {
        fontColor = "#ffffff";
    }

    // Apply Font Color
    tdElement.style.color = fontColor;
}

/**
 * Auto-shrinks font size to fit text within the cell width.
 * For column "地点" (name-text), decreases font size so it fits on a single line without wrapping,
 * properly handling emojis, icons, and non-linear font scaling.
 * Must be called AFTER the table is rendered in the DOM.
 */
function fitTextToCell(td) {
    const nameTextSpan = td.querySelector('.name-text');

    if (nameTextSpan) {
        fitNameCell(td, nameTextSpan);
        return;
    }

    // Target td for other columns (numbers, coords, etc.)
    const style = window.getComputedStyle(td);
    const currentSize = parseFloat(style.fontSize);

    const contentWidth = td.scrollWidth;
    const visibleWidth = td.clientWidth;

    if (visibleWidth > 0 && contentWidth > visibleWidth) {
        const ratio = visibleWidth / contentWidth;
        const newSize = currentSize * ratio * 0.90;
        td.style.fontSize = Math.max(12, newSize) + "px";
    }
}

/**
 * Decreases font size of station name text to fit td width on a single line.
 * Accounts for emojis, attached icons, and character metric nuances.
 */
function fitNameCell(td, nameSpan) {
    const minSize = 10;
    // Reset any previously applied font size to measure at base CSS size
    nameSpan.style.fontSize = '';

    const availableWidth = nameSpan.clientWidth;
    const contentWidth = nameSpan.scrollWidth;

    if (availableWidth <= 0 || contentWidth <= availableWidth) {
        return; // Fits naturally, no font reduction needed
    }

    const computedStyle = window.getComputedStyle(nameSpan);
    let currentSize = parseFloat(computedStyle.fontSize) || 36;

    // Calculate ratio-based target font size with safety buffer
    let ratio = availableWidth / contentWidth;
    let targetSize = Math.max(minSize, Math.floor(currentSize * ratio * 0.98 * 10) / 10);
    nameSpan.style.fontSize = targetSize + 'px';

    // Fine-tune if emojis or font rendering metrics still cause overflow
    let safety = 25;
    while (nameSpan.scrollWidth > nameSpan.clientWidth && targetSize > minSize && safety > 0) {
        targetSize = Math.max(minSize, Math.round((targetSize - 0.5) * 10) / 10);
        nameSpan.style.fontSize = targetSize + 'px';
        safety--;
    }
}

function multiAttributeSortSafe(data, criteria) {
    return [...data].sort((a, b) => {
        for (const { key, order } of criteria) {
            const valA = a[key];
            const valB = b[key];
            const direction = order === 'desc' ? -1 : 1;

            // Handle String Comparison (Case Insensitive)
            if (typeof valA === 'string' && typeof valB === 'string') {
                const compareResult = valA.localeCompare(valB);
                if (compareResult !== 0) {
                    return compareResult * direction;
                }
            }
            // Handle Numbers / Booleans
            else {
                if (valA < valB) return -1 * direction;
                if (valA > valB) return 1 * direction;
            }
        }
        return 0;
    });
}

function sortTemperatureWinnerRows(data, criteria) {
    const numberOrNull = value => {
        if (value === '' || value === null || value === undefined) return null;
        const number = Number(value);
        return Number.isFinite(number) ? number : null;
    };

    return [...data].sort((a, b) => {
        for (const { key, order } of criteria) {
            const valueA = numberOrNull(a[key]);
            const valueB = numberOrNull(b[key]);
            if (valueA === null && valueB === null) continue;
            if (valueA === null) return 1;
            if (valueB === null) return -1;
            if (valueA !== valueB) {
                return order === 'desc' ? valueB - valueA : valueA - valueB;
            }
        }
        return 0;
    });
}

function setExtremeColor(ele, arr) {
    let v = Number(ele.innerText.trim());
    if (v <= arr[0] || (v > arr[1] && v < arr[2])) {
        ele.style.color = extremeColors['dark'];
    }
    if ((v > arr[0] && v <= arr[1]) || v >= arr[2]) {
        ele.style.color = extremeColors['bright'];
    }
}

function transformCoor(nStr) {
    if (nStr === '') {
        return '';
    }
    let p = Number(nStr) >= 0 ? 'N' : 'S';
    return (Math.abs(Number(nStr)).toFixed(2)).toString() + ' °' + p;
}

function wrapIcons(str) {
    if (typeof str !== 'string' || str === '') return '';

    let result = str;
    result = result.replace('💎', '<span class="icon-diamond" style="font-size: 28px">💎</span>')
        .replace('▼', '<span style="color: #f72585; font-size: 24px">▼</span>')
        .replace('▲', '<span style="color: #f72585; font-size: 24px">▲</span>')
        .replace('🧊', '<span class="ice-cube" style="font-size: 16px">🧊</span>')
        .replace('⚡', '<span class="icon-lightning" style="font-size: 20px">⚡</span>')
        .replace('↓', '<span style="color: #f72585; font-size: 20px">↓</span>')
        .replace('❄️', '<span style="font-size: 16px">❄️</span>')
        .replace('♦️', '<span class="icon-lightning" style="font-size: 28px">⚡</span>')
        .replace('🔵', '<span class="ice-cube" style="font-size: 24px">🧊</span>')
    return result;
}

// Auto-adjust name font sizes on window resize
let resizeTimer;
window.addEventListener('resize', () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => {
        const nameTds = tableBody.querySelectorAll('td.col-地点');
        nameTds.forEach(td => fitTextToCell(td));
    }, 150);
});

// --- 5. QUICK ADJUSTMENT TOOLS (IMPRECISE VALUES & AVG TEMP 1-DECIMAL) ---
let currentTool = null; // null | 'imprecise' | 'decimal'

function setTool(toolName) {
    if (currentTool === toolName) {
        currentTool = null; // Toggle off if already active
    } else {
        currentTool = toolName;
    }
    updateToolUI();
}

function updateToolUI() {
    if (btnToolImprecise) btnToolImprecise.classList.toggle('active', currentTool === 'imprecise');
    if (btnToolDecimal) btnToolDecimal.classList.toggle('active', currentTool === 'decimal');

    document.body.classList.toggle('tool-active-imprecise', currentTool === 'imprecise');
    document.body.classList.toggle('tool-active-decimal', currentTool === 'decimal');

    if (toolStatusHint) {
        if (currentTool === 'imprecise') {
            toolStatusHint.innerHTML = '🟢 <b>【粗糙值模式已开启】</b>：点击表格中任意单元格设为黑底灰字(#808080)，再次点击撤销 | 或直接 Alt+单击';
            toolStatusHint.style.color = '#ffd166';
            toolStatusHint.style.borderColor = 'rgba(255, 209, 102, 0.4)';
        } else if (currentTool === 'decimal') {
            toolStatusHint.innerHTML = '🟢 <b>【均温1位小数模式已开启】</b>：点击平均气温单元格快速转为1位小数，再次点击恢复 | 或直接 Shift+单击';
            toolStatusHint.style.color = '#4cc9f0';
            toolStatusHint.style.borderColor = 'rgba(76, 201, 240, 0.4)';
        } else {
            toolStatusHint.innerHTML = 'Alt+单击单元格切换粗糙值，Shift+单击切换1位小数（或点击上方按钮开启点击模式）';
            toolStatusHint.style.color = '#bbb';
            toolStatusHint.style.borderColor = 'rgba(255, 255, 255, 0.12)';
        }
    }

    if (collapsedToolIndicator) {
        if (currentTool === 'imprecise') {
            collapsedToolIndicator.innerText = '● 粗糙值模式 (Alt)';
            collapsedToolIndicator.style.display = 'inline-block';
            collapsedToolIndicator.style.color = '#ffd166';
        } else if (currentTool === 'decimal') {
            collapsedToolIndicator.innerText = '● 均温1位小数 (Shift)';
            collapsedToolIndicator.style.display = 'inline-block';
            collapsedToolIndicator.style.color = '#4cc9f0';
        } else {
            collapsedToolIndicator.style.display = 'none';
        }
    }
}

/**
 * Toggles imprecise style on a table cell (black background #000000, gray text #808080).
 * Caches original colors for full, instant reversibility.
 */
function toggleImpreciseStyle(td) {
    if (!td || td.tagName !== 'TD') return;

    if (td.dataset.imprecise === 'true') {
        // Toggle OFF (restore original)
        td.classList.remove('cell-imprecise');
        td.style.backgroundColor = td.dataset.origBg || '';
        td.style.color = td.dataset.origColor || '';

        const nameSpan = td.querySelector('.name-text');
        if (nameSpan && td.dataset.origSpanColor !== undefined) {
            nameSpan.style.color = td.dataset.origSpanColor;
        }

        delete td.dataset.imprecise;
        delete td.dataset.origBg;
        delete td.dataset.origColor;
        delete td.dataset.origSpanColor;
    } else {
        // Toggle ON (set black bg, #808080 text)
        td.dataset.origBg = td.style.backgroundColor || '';
        td.dataset.origColor = td.style.color || '';

        const nameSpan = td.querySelector('.name-text');
        if (nameSpan) {
            td.dataset.origSpanColor = nameSpan.style.color || '';
            nameSpan.style.color = '#808080';
        }

        td.classList.add('cell-imprecise');
        td.style.backgroundColor = '#000000';
        td.style.color = '#808080';
        td.dataset.imprecise = 'true';
    }

    flashCell(td);
}

/**
 * Toggles a numeric cell (especially in "平均气温") to 1 digit after decimal point (toFixed(1)).
 * Caches original value for full, instant reversibility.
 */
function toggleDecimalDigit(td) {
    if (!td || td.tagName !== 'TD') return;

    // Only apply to the "平均气温" column to protect other cells from accidental edits
    if (!td.classList.contains('col-平均气温')) return;

    const text = td.innerText.trim();
    const val = parseFloat(text);
    if (isNaN(val)) return;

    if (td.dataset.oneDecimal === 'true') {
        // Restore original decimals
        if (td.dataset.origDecimals) {
            td.innerText = td.dataset.origDecimals;
        } else {
            td.innerText = val.toFixed(2);
        }
        delete td.dataset.oneDecimal;
        delete td.dataset.origDecimals;
    } else {
        // Format to 1 decimal place
        td.dataset.origDecimals = text;
        td.dataset.oneDecimal = 'true';
        td.innerText = val.toFixed(1);
    }

    flashCell(td);
}

function flashCell(td) {
    td.classList.remove('cell-updated');
    void td.offsetWidth; // Reflow to restart animation
    td.classList.add('cell-updated');
}

// Tool button listeners
if (btnToolImprecise) {
    btnToolImprecise.addEventListener('click', () => setTool('imprecise'));
}
if (btnToolDecimal) {
    btnToolDecimal.addEventListener('click', () => setTool('decimal'));
}
if (btnResetAdjustments) {
    btnResetAdjustments.addEventListener('click', () => {
        const impreciseTds = tableBody.querySelectorAll('[data-imprecise="true"]');
        impreciseTds.forEach(td => toggleImpreciseStyle(td));

        const decimalTds = tableBody.querySelectorAll('[data-one-decimal="true"]');
        decimalTds.forEach(td => toggleDecimalDigit(td));
    });
}

// --- MODIFIER KEY + CLICK TO MODIFY CELLS ---
// Alt+Click  → toggle imprecise style (black bg, #808080 text)
// Shift+Click → toggle 1-decimal in 平均气温 column
// Modifier key state is embedded in the mouse event itself (e.altKey / e.shiftKey),
// so there is no key-state tracking needed — 100% timing-safe.

tableBody.addEventListener('mousedown', (e) => {
    const td = e.target.closest('td');
    if (!td || !tableBody.contains(td)) return;

    if (e.altKey) {
        // Alt + Click: toggle imprecise style on any cell
        e.preventDefault();
        toggleImpreciseStyle(td);
        return;
    }

    if (e.shiftKey) {
        // Shift + Click: toggle 1-decimal on 平均气温 cells
        e.preventDefault();
        toggleDecimalDigit(td);
        return;
    }

    // Active tool mode (toolbar button)
    if (currentTool === 'imprecise') {
        e.preventDefault();
        toggleImpreciseStyle(td);
    } else if (currentTool === 'decimal') {
        e.preventDefault();
        toggleDecimalDigit(td);
    }
});

// Esc to exit active tool mode
document.addEventListener('keydown', (e) => {
    const tag = document.activeElement?.tagName;
    if (tag === 'INPUT' || tag === 'SELECT' || tag === 'TEXTAREA') return;
    if (e.key === 'Escape' && currentTool) setTool(null);
});


