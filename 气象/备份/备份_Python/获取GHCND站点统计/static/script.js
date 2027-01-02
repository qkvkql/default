let debounceTimer;
let currentSortBy = 'DATE';
let currentSortDir = 'desc';
let rawPeriodStats = [];
let periodSortCol = 'range';
let periodSortDir = 'desc';
let periodColVisibility = { min_tmin: true, max_tmin: true, min_tmax: true, max_tmax: true };
let multiSortBy = 'dist';
let multiSortDir = 'asc';
let currentMultiStations = [];
let originalMultiStations = [];
let hasMultiSubsetOperation = false;
let lastMultiSubsetSource = null;
let lastMultiSubsetCriteria = null;
let rawMultiStatsResults = [];
let rawMultiStatMetricOrder = [];
let rawMultiStatSeason = 'winter';
let multiStatsColumnVBounds = null;
let multiStatsColumnVSubsetRows = null;
let multiStatsColumnVSortDir = 'asc';
let multiStatSortCol = 'val';
let multiStatSortDir = 'desc';
const MULTI_STAT_ALIASES = {
    min_tmin: ['X', 'N-TN'], min_tavg: ['X', 'N-TA'], min_tmax: ['X', 'N-TX'],
    max_tmin: ['X', 'X-TN'], max_tavg: ['X', 'X-TA'], max_tmax: ['X', 'X-TX'],
    avg_tmin: ['A', 'A-TN'], avg_tavg: ['A', 'A-TA'], avg_tmax: ['A', 'A-TX'],
    max_days_tmin: ['PTH', 'MNP'], max_days_tavg: ['PTH', 'MAP'], max_days_tmax: ['PTH', 'MXP'],
    consecutive_days_tmin: ['CS', 'CTN'], consecutive_days_tavg: ['CS', 'CTA'], consecutive_days_tmax: ['CS', 'CTX'],
    total_days_tmin: ['TTH', 'TNP'], total_days_tavg: ['TTH', 'TAP'], total_days_tmax: ['TTH', 'TXP'],
    valid_days_tmin: ['TD', 'TD-N'], valid_days_tavg: ['TD', 'TD-A'], valid_days_tmax: ['TD', 'TD-X'],
    min_monthly_avg_tmin: ['MX', 'NMN'], min_monthly_avg_tavg: ['MX', 'NMA'], min_monthly_avg_tmax: ['MX', 'NMX'],
    max_monthly_avg_tmin: ['MX', 'XMN'], max_monthly_avg_tavg: ['MX', 'XMA'], max_monthly_avg_tmax: ['MX', 'XMX'],
    min_single_month_avg_tmin: ['SMX', 'NSN'], min_single_month_avg_tavg: ['SMX', 'NSA'], min_single_month_avg_tmax: ['SMX', 'NSX'],
    max_single_month_avg_tmin: ['SMX', 'XSN'], max_single_month_avg_tavg: ['SMX', 'XSA'], max_single_month_avg_tmax: ['SMX', 'XSX'],
};
let rawMonthlyList = [];
let monthlySortCol = 'ym';
let monthlySortDir = 'desc';
let stationLookup = {};
let nonXlsxStationSelection = null;

// Helper function to convert season+hemisphere to internal period mode
function getPeriodModeFromSeason(seasonMode, hemisphere) {
    // North + Winter = p1, North + Summer = p2, South + Winter = p2, South + Summer = p1
    return ((hemisphere === 'north' && seasonMode === 'winter') || (hemisphere === 'south' && seasonMode === 'summer')) ? 'p1' : 'p2';
}

function formatPeriodLabel(period) {
    const seasonMode = document.querySelector('input[name="season"]:checked')?.value || 'winter';
    const hemisphere = document.querySelector('input[name="hemisphere"]:checked')?.value || 'north';
    return getPeriodModeFromSeason(seasonMode, hemisphere) === 'p2'
        ? period.split('-')[0]
        : period;
}

function toggleSection(sectionId) {
    const section = document.getElementById(sectionId);
    if (section) {
        section.classList.toggle('active');
    }
}

function toggleMenu() {
    const popup = document.getElementById('popupMenu');
    const overlay = document.getElementById('menuOverlay');
    if (popup) popup.classList.toggle('hidden');
    if (overlay) overlay.classList.toggle('hidden');
}

function closeMenu() {
    const popup = document.getElementById('popupMenu');
    const overlay = document.getElementById('menuOverlay');
    if (popup) popup.classList.add('hidden');
    if (overlay) overlay.classList.add('hidden');
}

function getElementValueSafe(id, defaultVal) {
    const el = document.getElementById(id);
    return el ? el.value : defaultVal;
}

function getValidTemperatureRangeParams() {
    return {
        valid_temp_low: getElementValueSafe('validTempLow', '-110'),
        valid_temp_high: getElementValueSafe('validTempHigh', '70')
    };
}

function getCenterCoordinates() {
    const parts = getElementValueSafe('centerCoordinates', '').trim().split(/[\s,]+/).filter(Boolean);
    return {
        center_lat: parts.length >= 2 ? parts[0] : '',
        center_lon: parts.length >= 2 ? parts[1] : ''
    };
}

function validateValidTemperatureRange() {
    const lowInput = document.getElementById('validTempLow');
    const highInput = document.getElementById('validTempHigh');
    if (!lowInput || !highInput) return true;
    const low = Number(lowInput.value);
    const high = Number(highInput.value);
    highInput.setCustomValidity(Number.isFinite(low) && Number.isFinite(high) && low < high
        ? '' : 'The high boundary must be greater than the low boundary.');
    return lowInput.reportValidity() && highInput.reportValidity();
}

function validateRunningMeanDays() {
    const input = document.getElementById('runningMeanDays');
    if (!input) return true;
    const raw = input.value.trim();
    const parsed = Number(raw);
    const isValid = raw !== '' && Number.isInteger(parsed) && parsed >= 1;
    input.setCustomValidity(isValid ? '' : 'Consecutive Days of Running Mean must be an integer >= 1.');
    return input.reportValidity();
}

function openDateDetails(type, value, specificStationId = null) {
    if (!validateValidTemperatureRange()) return;
    const stationId = specificStationId || document.getElementById('stationId').value;
    const source = document.getElementById('dataSource').value;
    const seasonMode = document.querySelector('input[name="season"]:checked').value;
    const hemisphere = document.querySelector('input[name="hemisphere"]:checked').value;
    const periodMode = getPeriodModeFromSeason(seasonMode, hemisphere);

    // Get Thresholds
    const tminVal = document.getElementById('tminVal').value;
    const tminDir = document.getElementById('tminDir').value;
    const tavgVal = document.getElementById('tavgVal').value;
    const tavgDir = document.getElementById('tavgDir').value;
    const tmaxVal = document.getElementById('tmaxVal').value;
    const tmaxDir = document.getElementById('tmaxDir').value;

    // Construct URL with query params
    const params = new URLSearchParams({
        station_id: stationId,
        source: source,
        ssod_access_method: getSsodAccessMethod(),
        gsod_access_method: getGsodAccessMethod(),
        type: type,
        value: value,
        period_mode: periodMode,
        hemisphere: hemisphere,
        tmin_val: tminVal, tmin_dir: tminDir,
        tavg_val: tavgVal, tavg_dir: tavgDir,
        tmax_val: tmaxVal, tmax_dir: tmaxDir,
        ...getValidTemperatureRangeParams()
    });

    const url = `/date_details?${params.toString()}`;
    window.open(url, '_blank');
}

function getSsodAccessMethod() {
    return document.querySelector('input[name="ssodAccessMethod"]:checked')?.value || 'api';
}

function getGsodAccessMethod() {
    return document.querySelector('input[name="gsodAccessMethod"]:checked')?.value || 'api';
}

function showPeriodModal(ranges, specificStationId = null) {
    const modal = document.getElementById('periodModal');
    const listDiv = document.getElementById('periodList');
    listDiv.innerHTML = '';

    ranges.forEach(range => {
        const div = document.createElement('div');
        div.className = 'period-item';
        div.textContent = formatPeriodLabel(range);
        div.onclick = () => {
            openDateDetails('period', range, specificStationId);
            // Optional: close modal after click? User might want to open multiple. Let's keep it open.
        };
        listDiv.appendChild(div);
    });

    modal.classList.remove('hidden');
}

document.addEventListener('DOMContentLoaded', () => {
    decorateMultiStatOptions();
    const calculateAllLabel = document.getElementById('calculateAllMultiStatsLabel');
    const multiStatOptions = document.getElementById('multiStatSelect');
    if (calculateAllLabel && multiStatOptions) {
        calculateAllLabel.textContent = calculateAllLabel.dataset.template.replace('{count}', multiStatOptions.options.length);
    }
    const multiStationConditions = document.getElementById('multiStationSection');
    const multiStationConditionsMount = document.getElementById('multiStationConditionsSection');
    if (multiStationConditions && multiStationConditionsMount) {
        const before = multiStationConditions.previousElementSibling;
        const after = multiStationConditions.nextElementSibling;
        if (before?.classList.contains('divider')) before.remove();
        if (after?.classList.contains('divider')) after.remove();
        multiStationConditionsMount.appendChild(multiStationConditions);
    }
    const hiddenId = document.getElementById('stationId');
    const visualInput = document.getElementById('stationInput');
    if (hiddenId && hiddenId.value && !visualInput.value) {
        visualInput.value = hiddenId.value;
    }
    if (visualInput) {
        visualInput.addEventListener('input', handleStationInput);
        if (visualInput.value) fetchDefaultStationDetails(visualInput.value);
    }
    const dataSource = document.getElementById('dataSource');
    if (dataSource) {
        dataSource.addEventListener('change', function () {
            const wasXlsx = this.dataset.previousValue === 'xlsx';
            const isXlsx = this.value === 'xlsx';
            if (isXlsx && !wasXlsx) {
                nonXlsxStationSelection = {
                    input: document.getElementById('stationInput').value,
                    id: document.getElementById('stationId').value
                };
            }
            const wbanRow = document.getElementById('wbanRow');
            if (wbanRow) wbanRow.style.display = (this.value === 'GSOD') ? 'flex' : 'none';
            const ssodAccessMethodRow = document.getElementById('ssodAccessMethodRow');
            if (ssodAccessMethodRow) ssodAccessMethodRow.style.display = this.value === 'SSODv2' ? 'flex' : 'none';
            const gsodAccessMethodRow = document.getElementById('gsodAccessMethodRow');
            if (gsodAccessMethodRow) gsodAccessMethodRow.style.display = this.value === 'GSOD' ? 'flex' : 'none';
            const uploadRow = document.getElementById('xlsxUploadRow');
            if (uploadRow) uploadRow.style.display = isXlsx ? 'flex' : 'none';
            const chinesePathRow = document.getElementById('chineseStationsPathRow');
            if (chinesePathRow) chinesePathRow.style.display = this.value === 'chinese' ? 'flex' : 'none';
            const stationInput = document.getElementById('stationInput');
            const stationRow = stationInput ? stationInput.closest('.param-row') : null;
            if (stationInput) stationInput.disabled = isXlsx;
            if (stationRow) stationRow.classList.toggle('xlsx-single-station', isXlsx);
            const info = document.getElementById('stationInfoDisplay');
            if (isXlsx) {
                if (!wasXlsx) {
                    stationInput.value = '';
                    document.getElementById('stationId').value = '';
                }
                if (info) info.style.display = 'none';
            } else if (wasXlsx && nonXlsxStationSelection) {
                stationInput.value = nonXlsxStationSelection.input;
                document.getElementById('stationId').value = nonXlsxStationSelection.id;
                stationInput.dispatchEvent(new Event('input', { bubbles: true }));
                if (stationInput.value) searchStations();
            }
            setXlsxMultiStationControls(isXlsx);
            this.dataset.previousValue = this.value;
        });
        dataSource.dataset.previousValue = dataSource.value;
    }

    document.querySelectorAll('input[name="hemisphere"], input[name="season"]').forEach(radio => {
        radio.addEventListener('change', () => {
            syncPeriodColumns();
            decorateMultiStatOptions();
            updateColdHotCalendarMonthDefault();
            updateAdvancedStatLabels();
        });
    });

    syncPeriodColumns();
    updateColdHotCalendarMonthDefault();
    updateAdvancedStatLabels();
    updateDayDropdown(); // Initialize day dropdown on page load
    const idSetFileInput = document.getElementById('multiStationIdSetFile');
    if (idSetFileInput) {
        idSetFileInput.addEventListener('change', loadMultiStationIdSetColumns);
    }
});

function updateColdHotCalendarMonthDefault() {
    const monthSelect = document.getElementById('coldHotCalendarMonth');
    if (!monthSelect) return;
    const season = document.querySelector('input[name="season"]:checked')?.value || 'winter';
    const hemisphere = document.querySelector('input[name="hemisphere"]:checked')?.value || 'north';
    monthSelect.value = (season === 'winter')
        ? (hemisphere === 'north' ? '1' : '7')
        : (hemisphere === 'north' ? '7' : '1');
}

function updateAdvancedStatLabels(season = null) {
    const selectedSeason = season || document.querySelector('input[name="season"]:checked')?.value || 'winter';
    const labelSuffix = selectedSeason === 'summer' ? 'hot' : 'cold';
    ['i1', 'i2', 'i3', 'i4', 'i5', 'i6', 'i7', 'i8', 'score'].forEach(key => {
        const label = document.getElementById(`advanced-label-${key}`);
        if (label) label.textContent = label.dataset[`${labelSuffix}Label`];
    });
}

function setXlsxMultiStationControls(disabled) {
    ['multiStationSection', 'multiStationListSection', 'multiStatsSection'].forEach(id => {
        const wrapper = document.getElementById(id);
        if (!wrapper) return;
        const section = wrapper.closest('.section') || wrapper;
        if (id === 'multiStationSection') {
            section.style.display = '';
            const content = wrapper.querySelector('.collapsible-content');
            if (content) content.style.opacity = disabled ? '0.5' : '';
        } else {
            section.style.display = disabled ? 'none' : '';
        }
        wrapper.setAttribute('aria-disabled', disabled ? 'true' : 'false');
        wrapper.querySelectorAll('input, select, button').forEach(control => {
            if (control.dataset.xlsxOriginalDisabled === undefined) {
                control.dataset.xlsxOriginalDisabled = control.disabled ? 'true' : 'false';
            }
            control.disabled = disabled || control.dataset.xlsxOriginalDisabled === 'true';
        });
    });
}

async function uploadXlsxFile() {
    const input = document.getElementById('xlsxFileInput');
    const status = document.getElementById('xlsxUploadStatus');
    const button = document.getElementById('xlsxUploadButton');
    if (!input.files || !input.files[0]) {
        status.textContent = XLSX_UPLOAD_SELECT_FILE;
        return;
    }
    const form = new FormData();
    form.append('file', input.files[0]);
    button.disabled = true;
    status.textContent = XLSX_UPLOAD_READING;
    try {
        const response = await fetch('/upload_xlsx', { method: 'POST', body: form });
        const result = await response.json();
        if (!response.ok || result.status !== 'ok') throw new Error(result.message || XLSX_UPLOAD_FAILED);
        status.textContent = `${result.filename}: ${result.station_count} ${XLSX_STATION_COUNT}, ${result.row_count} ${XLSX_DAILY_ROWS}`;
        const stationInput = document.getElementById('stationInput');
        const stationValue = result.station_name ? `${result.station_id} - ${result.station_name}` : result.station_id;
        stationInput.value = stationValue;
        document.getElementById('stationId').value = result.station_id;
        document.getElementById('stationOptions').innerHTML = '';
        stationLookup = {};
        const station = { id: result.station_id, name: result.station_name || '', lat: '', lon: '', elev: '' };
        stationLookup[stationValue] = station;
        stationLookup[result.station_id] = station;
        handleStationInput();
    } catch (error) {
        status.textContent = error.message || XLSX_UPLOAD_FAILED;
    } finally {
        button.disabled = false;
    }
}

async function loadChineseStationsPath() {
    const pathInput = document.getElementById('chineseStationsPath');
    const status = document.getElementById('chineseStationsPathStatus');
    const button = document.getElementById('chineseStationsLoadButton');
    button.disabled = true;
    status.textContent = 'Loading station metadata…';
    try {
        const response = await fetch('/set_chinese_station_path', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ path: pathInput.value })
        });
        const result = await response.json();
        if (!response.ok || result.status !== 'ok') throw new Error(result.message || 'Could not load Chinese Stations.');
        pathInput.value = result.path;
        status.textContent = result.message;
        if (document.getElementById('dataSource').value === 'chinese') searchStations();
    } catch (error) {
        status.textContent = error.message || 'Could not load Chinese Stations.';
    } finally {
        button.disabled = false;
    }
}

async function fetchDefaultStationDetails(query) {
    try {
        const response = await fetch(`/search_stations?q=${encodeURIComponent(query)}&source=GHCND`);
        if (response.ok) {
            const results = await response.json();
            results.forEach(item => { stationLookup[item.value] = item; stationLookup[item.id] = item; });
            handleStationInput();
        }
    } catch (err) { console.error(err); }
}

function isValidDateString(value) {
    const match = value.match(/^([0-9]{4})-([0-9]{2})-([0-9]{2})$/);
    if (!match) return false;

    const year = Number(match[1]);
    const month = Number(match[2]);
    const day = Number(match[3]);
    const parsed = new Date(0);
    parsed.setUTCFullYear(year, month - 1, day);
    parsed.setUTCHours(0, 0, 0, 0);
    return parsed.getUTCFullYear() === year &&
        parsed.getUTCMonth() === month - 1 &&
        parsed.getUTCDate() === day;
}

function validateDateRange() {
    const dateInputs = [
        document.getElementById('startDate'),
        document.getElementById('endDate')
    ];

    for (const input of dateInputs) {
        const value = input.value;
        if (!value) continue;

        if (isValidDateString(value)) continue;

        const errorMsg = document.getElementById('errorMsg');
        if (errorMsg) errorMsg.textContent = 'Enter dates in YYYY-MM-DD format (for example, 2020-01-31).';
        input.focus();
        return false;
    }

    const errorMsg = document.getElementById('errorMsg');
    if (errorMsg) errorMsg.textContent = '';
    return true;
}

function shiftDateRangeYears(amount) {
    if (!validateDateRange()) return;

    const dateInputs = [
        document.getElementById('startDate'),
        document.getElementById('endDate')
    ];
    const updates = [];

    for (const input of dateInputs) {
        if (!input.value) {
            updates.push('');
            continue;
        }

        const year = Number(input.value.slice(0, 4)) + amount;
        const updatedDate = `${String(year).padStart(4, '0')}${input.value.slice(4)}`;
        if (year < 0 || year > 9999 || !isValidDateString(updatedDate)) {
            const errorMsg = document.getElementById('errorMsg');
            if (errorMsg) errorMsg.textContent = 'Cannot shift this date by 10 years while keeping a valid date.';
            return;
        }
        updates.push(updatedDate);
    }

    dateInputs.forEach((input, index) => { input.value = updates[index]; });
}

function applyQuickDateRange() {
    const selector = document.getElementById('quickDateRange');
    const startInput = document.getElementById('startDate');
    const endInput = document.getElementById('endDate');
    if (selector.value === '1991-2020') { startInput.value = '1991-01-01'; endInput.value = '2020-12-31'; }
    else if (selector.value === '1961-1990') { startInput.value = '1961-01-01'; endInput.value = '1990-12-31'; }
    else if (selector.value === 'WEA6190') { startInput.value = '1960-07-16'; endInput.value = '1990-07-15'; }
    else if (selector.value === 'WEA9120') { startInput.value = '1990-07-16'; endInput.value = '2020-07-15'; }
    else { startInput.value = '1800-01-01'; endInput.value = '2100-12-31'; }
}

function updateDayDropdown() {
    const monthFilter = document.getElementById('monthFilter');
    const dayFilter = document.getElementById('dayFilter');
    if (!monthFilter || !dayFilter) return;

    const selectedMonth = monthFilter.value;

    // Show day dropdown only for single month selections (1-12)
    if (selectedMonth && selectedMonth !== '0' && selectedMonth !== 'winter_3' && selectedMonth !== 'summer_3') {
        dayFilter.style.display = '';

        // Get max days for the selected month
        const monthNum = parseInt(selectedMonth);
        let maxDays = 31;
        if (monthNum === 2) {
            maxDays = 29; // February: account for leap years
        } else if ([4, 6, 9, 11].includes(monthNum)) {
            maxDays = 30; // April, June, September, November
        }

        // Populate day options - preserve the "All Days" option text from template
        const allDaysOption = dayFilter.querySelector('option[value="0"]');
        const allDaysText = allDaysOption ? allDaysOption.textContent : 'All Days';
        dayFilter.innerHTML = `<option value="0">${allDaysText}</option>`;
        for (let day = 1; day <= maxDays; day++) {
            const option = document.createElement('option');
            option.value = day;
            option.textContent = day;
            dayFilter.appendChild(option);
        }

        // Reset to "All Days" when month changes
        dayFilter.value = '0';
    } else {
        dayFilter.style.display = 'none';
        dayFilter.value = '0';
    }
}

function toggleCenterLocMode() {
    const mode = document.querySelector('input[name="centerMode"]:checked')?.value || 'station';
    const area = document.getElementById('coordsInputArea');
    if (area) area.style.display = (mode === 'coords') ? 'flex' : 'none';
}

async function searchStations() {
    const input = document.getElementById('stationInput');
    const dataList = document.getElementById('stationOptions');
    const query = input.value;
    const source = document.getElementById('dataSource').value;

    if (query.includes(' - ')) {
        document.getElementById('stationId').value = query.split(' - ')[0];
        handleStationInput();
        return;
    } else {
        document.getElementById('stationId').value = query;
    }

    clearTimeout(debounceTimer);
    debounceTimer = setTimeout(async () => {
        if (query.length < (source === 'chinese' ? 1 : 3)) return;
        try {
            const response = await fetch(`/search_stations?q=${encodeURIComponent(query)}&source=${source}`);
            if (response.status === 401) { window.location.href = "/login"; return; }
            const results = await response.json();
            dataList.innerHTML = '';
            stationLookup = {};
            results.forEach(item => {
                const option = document.createElement('option');
                option.value = item.value;
                dataList.appendChild(option);
                stationLookup[item.value] = item;
                stationLookup[item.id] = item;
            });
            handleStationInput();
        } catch (err) { console.error(err); }
    }, 300);
}

function handleStationInput() {
    const val = document.getElementById('stationInput').value;
    const infoDiv = document.getElementById('stationInfoDisplay');
    const data = stationLookup[val] || stationLookup[val.trim()];
    if (data) {
        infoDiv.style.display = 'block';
        infoDiv.innerHTML = `
            <div style="font-size: 0.85em; color: #666; margin-bottom: 5px;">${STATION_INFO_TITLE}</div>
            <div class="copyable" title="Copy Name" style="margin-bottom: 3px;">${data.name}</div>
            <div class="copyable" title="Copy Coordinates" style="margin-bottom: 3px;">${data.lat || ''}${data.lat && data.lon ? '\t' : ''}${data.lon || ''}</div>
            <div class="copyable" title="Copy Elevation">${data.elev ? `${data.elev}m` : ''}</div>
        `;
    } else { infoDiv.style.display = 'none'; }
}

document.addEventListener('click', function (e) {
    // 1. Explicit Copyable Elements
    const target = e.target.closest('.copyable');
    if (target) {
        const text = target.innerText.trim();
        if (text && text !== '-') {
            navigator.clipboard.writeText(text).then(() => { showToast(`Copied: ${text}`); })
                .catch(err => { console.error('Failed to copy: ', err); });
        }
        return;
    }

    // 2. Global Table Cell Copy
    // Target .copy-cell which we explicitly add to valid non-empty cells
    const targetCell = e.target.closest('.copy-cell');
    // Ensure we are not clicking an interactive element inside the cell (like a link)
    // Links have stopPropagation, so they shouldn't bubble here anyway, but safety check.
    if (targetCell && !e.target.closest('button') && !e.target.closest('a') && !e.target.closest('input') && !e.target.closest('select')) {
        if (window.getSelection().toString().length > 0) return;
        const text = targetCell.innerText.trim();
        if (text && text !== '-') {
            navigator.clipboard.writeText(text).then(() => { showToast(`Copied: ${text}`); })
                .catch(err => { console.error('Failed to copy: ', err); });
        }
    }
});

function showToast(message) {
    const toast = document.getElementById("copyToast");
    toast.textContent = message;
    toast.className = "show";
    setTimeout(function () { toast.className = toast.className.replace("show", ""); }, 3000);
}

function formatHalfUp(value, digits) {
    const number = Number(value);
    if (!Number.isFinite(number)) return String(value);
    const factor = 10 ** digits;
    const scaled = Math.abs(number) * factor;
    const epsilon = Number.EPSILON * Math.max(1, scaled) * 2;
    const rounded = Math.floor(scaled + 0.5 + epsilon) / factor;
    return (number < 0 ? -rounded : rounded).toFixed(digits);
}

async function copyAdvancedItems() {
    const values = Array.from({ length: 8 }, (_, index) =>
        document.getElementById(`advanced-i${index + 1}`)?.textContent.trim() || '-'
    );
    try {
        await navigator.clipboard.writeText(values.join('\t'));
        showToast(ADVANCED_COPY_SUCCESS);
    } catch (error) {
        console.error('Failed to copy advanced statistics:', error);
    }
}

function getSelectedStationNameForCopy() {
    const stationInput = document.getElementById('stationInput');
    const stationId = document.getElementById('stationId')?.value.trim() || '';
    const inputValue = stationInput?.value.trim() || '';
    const station = stationLookup[inputValue] || stationLookup[stationId];
    if (station?.name) return String(station.name).trim();

    const stationInfo = document.getElementById('stationInfoDisplay');
    const stationNameInInfo = stationInfo && stationInfo.style.display !== 'none'
        ? stationInfo.querySelector('.copyable') : null;
    if (stationNameInInfo?.textContent.trim()) return stationNameInInfo.textContent.trim();

    const separatorIndex = inputValue.indexOf(' - ');
    if (separatorIndex >= 0) return inputValue.slice(separatorIndex + 3).trim();
    return inputValue || stationId || '-';
}

async function copyAdvancedResultText() {
    const valueFor = key => document.getElementById(`advanced-${key}`)?.textContent.trim() || '-';
    const labelFor = key => document.getElementById(`advanced-label-${key}`)?.textContent.trim() || key;
    const scoreElement = document.getElementById('advanced-score');
    const preciseScore = scoreElement?.dataset.preciseValue;
    const scoreValue = preciseScore == null ? '-' : formatHalfUp(preciseScore, 1);
    const lines = [getSelectedStationNameForCopy()];
    for (let index = 1; index <= 8; index += 1) {
        const key = `i${index}`;
        lines.push(`${labelFor(key)}: ${valueFor(key)}`);
    }
    lines.push(`${labelFor('score')}: ${scoreValue}`);

    try {
        await navigator.clipboard.writeText(lines.join('\n'));
        showToast(ADVANCED_RESULT_COPY_SUCCESS);
    } catch (error) {
        console.error('Failed to copy advanced result text:', error);
    }
}

function updateRecordsList() {
    document.getElementById('sortingLoading').classList.remove('hidden');
    const limitVal = document.getElementById('recordLimitSelect').value;
    const limitLabel = document.getElementById('limitLabel');
    if (limitLabel) limitLabel.textContent = limitVal;
    fetchData(true); // true means KEEP manual sort
}

function copyRecordsTable() {
    const table = document.getElementById('recordsTable');
    if (!table) return;
    let tsv = [];
    // Headers: remove arrow symbols if present
    const headers = Array.from(table.querySelectorAll('thead th')).map(th => th.innerText.replace(' \u21c5', '').trim());
    tsv.push(headers.join('\t'));
    const rows = table.querySelectorAll('tbody tr');
    rows.forEach(tr => {
        const cells = Array.from(tr.querySelectorAll('td')).map(td => td.innerText.trim());
        tsv.push(cells.join('\t'));
    });
    const textToCopy = tsv.join('\n');
    navigator.clipboard.writeText(textToCopy).then(() => { showToast('Records table copied to clipboard!'); });
}

function updateMonthlyList() {
    renderMonthlyList();
}

function sortMonthlyList(columnName) {
    if (monthlySortCol === columnName) {
        monthlySortDir = (monthlySortDir === 'asc') ? 'desc' : 'asc';
    } else {
        monthlySortCol = columnName;
        monthlySortDir = (columnName === 'ym') ? 'desc' : 'desc';
    }
    renderMonthlyList();
}

function renderMonthlyList() {
    const table = document.getElementById('monthlyListTable');
    if (!table) return;
    const tbody = table.querySelector('tbody');
    if (!tbody) return;
    tbody.innerHTML = '';

    if (!rawMonthlyList || rawMonthlyList.length === 0) {
        tbody.innerHTML = '<tr><td colspan="13" style="text-align:center;">No monthly records found.</td></tr>';
        return;
    }

    const limitSelect = document.getElementById('monthlyLimitSelect');
    const limit = limitSelect ? parseInt(limitSelect.value, 10) : 24;

    const sorted = [...rawMonthlyList];
    sorted.sort((a, b) => {
        let valA = a[monthlySortCol];
        let valB = b[monthlySortCol];
        const isEmpty = (v) => v === '-' || v === null || v === undefined || (typeof v === 'string' && v.trim() === '');
        const isEmptyA = isEmpty(valA);
        const isEmptyB = isEmpty(valB);

        if (isEmptyA && isEmptyB) return 0;
        if (isEmptyA) return 1;
        if (isEmptyB) return -1;

        if (monthlySortCol === 'ym') {
            return monthlySortDir === 'asc' ? valA.localeCompare(valB) : valB.localeCompare(valA);
        } else {
            valA = parseFloat(valA);
            valB = parseFloat(valB);
            if (valA < valB) return monthlySortDir === 'asc' ? -1 : 1;
            if (valA > valB) return monthlySortDir === 'asc' ? 1 : -1;
            return 0;
        }
    });

    const displayList = sorted.slice(0, limit);
    const cls = (val) => (val !== '-' && val !== null && val !== undefined && val !== '') ? ' class="copy-cell"' : '';

    displayList.forEach(item => {
        const tr = document.createElement('tr');
        const ymCell = `<span class="clickable-date" onclick="event.stopPropagation(); openDateDetails('month', '${item.ym}')" title="View Month Details">${item.ym}</span>`;
        tr.innerHTML = `
            <td>${ymCell}</td>
            <td${cls(item.min_tmin)}>${item.min_tmin}</td>
            <td${cls(item.avg_tmin)}>${item.avg_tmin}</td>
            <td${cls(item.max_tmin)}>${item.max_tmin}</td>
            <td${cls(item.min_tavg)}>${item.min_tavg}</td>
            <td${cls(item.avg_tavg)}>${item.avg_tavg}</td>
            <td${cls(item.max_tavg)}>${item.max_tavg}</td>
            <td${cls(item.min_tmax)}>${item.min_tmax}</td>
            <td${cls(item.avg_tmax)}>${item.avg_tmax}</td>
            <td${cls(item.max_tmax)}>${item.max_tmax}</td>
            <td${cls(item.cnt_min)}>${item.cnt_min}</td>
            <td${cls(item.cnt_avg)}>${item.cnt_avg}</td>
            <td${cls(item.cnt_max)}>${item.cnt_max}</td>
        `;
        tbody.appendChild(tr);
    });
}

function copyMonthlyListTable() {
    const table = document.getElementById('monthlyListTable');
    if (!table) return;
    let tsv = [];
    const headers = Array.from(table.querySelectorAll('thead th')).map(th => th.innerText.replace(' \u21c5', '').trim());
    tsv.push(headers.join('\t'));
    const rows = table.querySelectorAll('tbody tr');
    rows.forEach(tr => {
        const cells = Array.from(tr.querySelectorAll('td')).map(td => td.innerText.trim());
        tsv.push(cells.join('\t'));
    });
    const textToCopy = tsv.join('\n');
    navigator.clipboard.writeText(textToCopy).then(() => { showToast('Monthly table copied to clipboard!'); });
}

function copyGlobalStatsTable() {
    // We need to add ID 'globalStatsTable' to the table in index.html first! 
    // Wait, I did that in previous step replacement.
    const table = document.getElementById('globalStatsTable');
    if (!table) return;
    let tsv = [];
    // The structure often has th in tbody for row headers in global stats? No, it has thead.
    // Let's check logic: rows 398-403 have td headers? 
    // "<td><strong>...</strong></td>" is used as label.
    // Let's just grab all rows.

    // Header
    const headers = Array.from(table.querySelectorAll('thead th')).map(th => th.innerText.trim());
    if (headers.length > 0) tsv.push(headers.join('\t'));

    const rows = table.querySelectorAll('tbody tr');
    rows.forEach(tr => {
        const cells = Array.from(tr.querySelectorAll('td')).map(td => td.innerText.trim());
        tsv.push(cells.join('\t'));
    });
    const text = tsv.join('\n');
    navigator.clipboard.writeText(text).then(() => { showToast('Global Stats copied!'); });
}

function copyPeriodAvgTable() {
    const table = document.getElementById('periodAvgTable');
    if (!table) return;
    let tsv = [];
    // Complex headers in Period Avg?
    // Just grab text content of rows including headers?
    // The table might have multiple header rows?
    // Let's just grab all TRs from thead and tbody.

    const allRows = table.querySelectorAll('tr');
    allRows.forEach(tr => {
        const cells = Array.from(tr.querySelectorAll('th, td')).map(el => el.innerText.replace(/\n/g, ' ').trim());
        tsv.push(cells.join('\t'));
    });
    navigator.clipboard.writeText(tsv.join('\n')).then(() => { showToast('Period Averages copied!'); });
}

function copyPeriodDetailsTable() {
    const table = document.getElementById('periodStatsTable'); // ID added in prev step
    if (!table) return;
    let tsv = [];
    const keywords = ['Period', 'Total Records', 'Expected', 'Min', 'Avg', 'Max']; // Just raw text dump is usually best for "Copy Table" unless structured.
    // Simple TSV dump of all visible rows
    const allRows = table.querySelectorAll('tr');
    allRows.forEach(tr => {
        const cells = Array.from(tr.querySelectorAll('th, td')).map(el => el.innerText.replace(/\n/g, ' ').trim());
        tsv.push(cells.join('\t'));
    });
    navigator.clipboard.writeText(tsv.join('\n')).then(() => { showToast('Period Details copied!'); });
}

function updateMultiStations() {
    const loader = document.getElementById('multiStationLoading');
    if (loader) loader.classList.remove('hidden');
    const limitVal = document.getElementById('multiLimitSelect').value;
    const limitLabel = document.getElementById('multiLimitLabel');
    if (limitLabel) limitLabel.textContent = limitVal;
    fetchData(false, { updateMultiStations: true });
}

function renderCurrentMultiStations() {
    const tbody = document.querySelector('#multiStationTable tbody');
    const countEl = document.getElementById('multiStationCount');
    if (!tbody) return;
    if (multiStatsColumnVBounds && document.getElementById('multiStatsColumnVFilterEnabled')?.checked) {
        renderMultiStatsColumnVStationSubset();
        return;
    }

    const countryHeader = document.getElementById('multiStationCountryHeader');
    if (countryHeader) {
        countryHeader.textContent = `${countryHeader.dataset.countryLabel || 'Country'} \u21c5`;
        countryHeader.onclick = () => triggerMultiSort('country');
    }

    tbody.innerHTML = '';
    if (countEl) countEl.innerText = currentMultiStations.length;
    if (currentMultiStations.length === 0) {
        tbody.innerHTML = '<tr><td colspan="7" style="text-align:center;">No matching stations found.</td></tr>';
        return;
    }

    currentMultiStations.forEach(st => {
        const tr = document.createElement('tr');
        tr.innerHTML = `
            <td class="copy-cell">${st.id}</td>
            <td class="copy-cell">${st.name}</td>
            <td class="copy-cell">${st.lat}</td>
            <td class="copy-cell">${st.lon}</td>
            <td class="copy-cell">${st.elev}</td>
            <td class="copy-cell">${st.dist}</td>
            <td class="copy-cell">${st.country}</td>`;
        tbody.appendChild(tr);
    });
}

function getMultiStationSearchCriteria() {
    const mode = document.getElementById('multiStationSearchMode')?.value;
    const keyword = (document.getElementById('multiStationSearchKeyword')?.value || '').trim().toLocaleLowerCase();
    return keyword ? { mode, keyword } : null;
}

function matchesMultiStationSearch(station, criteria) {
    if (criteria.mode === 'name_contains') return (station.name || '').toLocaleLowerCase().includes(criteria.keyword);
    return (station.id || '').toLocaleLowerCase().startsWith(criteria.keyword);
}

function getMultiStationSubset() {
    const criteria = getMultiStationSearchCriteria();
    if (!criteria) return;

    const repeatsLastSubset = lastMultiSubsetSource && lastMultiSubsetCriteria &&
        lastMultiSubsetCriteria.mode === criteria.mode && lastMultiSubsetCriteria.keyword === criteria.keyword;
    if (!repeatsLastSubset) lastMultiSubsetSource = currentMultiStations.slice();
    lastMultiSubsetCriteria = criteria;
    currentMultiStations = lastMultiSubsetSource.filter(st => matchesMultiStationSearch(st, criteria));
    hasMultiSubsetOperation = true;
    renderCurrentMultiStations();
}

function removeMultiStationSubset() {
    const criteria = getMultiStationSearchCriteria();
    if (!criteria) return;

    // If this removes the subset just produced, use its original source so the
    // result is the complementary set from the same list.
    const isComplementOfLastSubset = lastMultiSubsetSource && lastMultiSubsetCriteria &&
        lastMultiSubsetCriteria.mode === criteria.mode && lastMultiSubsetCriteria.keyword === criteria.keyword;
    const source = isComplementOfLastSubset ? lastMultiSubsetSource : currentMultiStations;
    currentMultiStations = source.filter(st => !matchesMultiStationSearch(st, criteria));
    lastMultiSubsetSource = null;
    lastMultiSubsetCriteria = null;
    hasMultiSubsetOperation = true;
    renderCurrentMultiStations();
}

function addMultiStationSubset() {
    const criteria = getMultiStationSearchCriteria();
    if (!criteria) return;

    const sourceStations = originalMultiStations.length ? originalMultiStations : currentMultiStations.slice();
    if (originalMultiStations.length === 0) originalMultiStations = sourceStations.slice();
    const subset = sourceStations.filter(st => matchesMultiStationSearch(st, criteria));
    const stationsById = new Map(currentMultiStations.map(st => [st.id, st]));
    const initialCount = stationsById.size;
    subset.forEach(st => stationsById.set(st.id, st));
    currentMultiStations = Array.from(stationsById.values());
    lastMultiSubsetSource = null;
    lastMultiSubsetCriteria = null;
    hasMultiSubsetOperation = true;
    renderCurrentMultiStations();

    const addedCount = currentMultiStations.length - initialCount;
    if (subset.length === 0) showToast('No stations matched in the original station list.');
    else if (addedCount === 0) showToast('All matching stations are already in the result list.');
    else showToast(`Added ${addedCount} station${addedCount === 1 ? '' : 's'}.`);
}

function setMultiStationIdSetControlDisabled(control, isDisabled) {
    if (!control) return;
    control.disabled = isDisabled;
    control.dataset.xlsxOriginalDisabled = isDisabled ? 'true' : 'false';
}

function setMultiStationIdSetStatus(message, isError = false) {
    const statusEl = document.getElementById('multiStationIdSetStatus');
    if (!statusEl) return;
    statusEl.textContent = message;
    statusEl.style.color = isError ? '#dc3545' : '#555';
}

function toggleMultiStationIdSetControls() {
    const controls = document.getElementById('multiStationIdSetControls');
    if (!controls) return;
    controls.style.display = controls.style.display === 'none' ? 'flex' : 'none';
}

function guessMultiStationIdSetColumn(columns) {
    const preferred = ['station id', 'station_id', 'stationid', 'station number', 'station_number', 'id', '台站号', '区站号', '站号', '站点编号', '站点id'];
    for (const candidate of preferred) {
        const match = columns.find(col => String(col).trim().toLowerCase() === candidate);
        if (match !== undefined) return match;
    }
    return '';
}

async function loadMultiStationIdSetColumns() {
    const fileInput = document.getElementById('multiStationIdSetFile');
    const columnSelect = document.getElementById('multiStationIdSetColumn');
    const submitBtn = document.getElementById('multiStationIdSetSubmit');
    if (!fileInput || !columnSelect || !submitBtn) return;

    columnSelect.innerHTML = '<option value="">Select ID column</option>';
    setMultiStationIdSetControlDisabled(columnSelect, true);
    setMultiStationIdSetControlDisabled(submitBtn, true);

    const file = fileInput.files && fileInput.files[0];
    if (!file) {
        setMultiStationIdSetStatus('');
        return;
    }

    setMultiStationIdSetStatus('Reading columns...');
    const form = new FormData();
    form.append('file', file);
    try {
        const response = await fetch('/api/multi-stations/id-set-columns', { method: 'POST', body: form });
        const result = await response.json();
        if (!response.ok || result.status !== 'ok') {
            throw new Error(result.message || 'Could not read workbook columns.');
        }
        const columns = Array.isArray(result.columns) ? result.columns : [];
        if (columns.length === 0) {
            setMultiStationIdSetStatus('No columns found in the workbook.', true);
            return;
        }
        columnSelect.innerHTML = '';
        columns.forEach(col => {
            const option = document.createElement('option');
            option.value = col;
            option.textContent = col;
            columnSelect.appendChild(option);
        });
        const guessed = guessMultiStationIdSetColumn(columns);
        if (guessed) columnSelect.value = guessed;
        setMultiStationIdSetControlDisabled(columnSelect, false);
        setMultiStationIdSetControlDisabled(submitBtn, false);
        setMultiStationIdSetStatus('');
    } catch (err) {
        setMultiStationIdSetStatus(err.message || 'Could not read workbook columns.', true);
    }
}

async function getMultiStationSubsetFromIdSet() {
    const fileInput = document.getElementById('multiStationIdSetFile');
    const columnSelect = document.getElementById('multiStationIdSetColumn');
    const submitBtn = document.getElementById('multiStationIdSetSubmit');
    const file = fileInput && fileInput.files && fileInput.files[0];
    const column = columnSelect ? columnSelect.value : '';

    if (!file) {
        setMultiStationIdSetStatus('Please select an .xlsx file.', true);
        return;
    }
    if (!column) {
        setMultiStationIdSetStatus('Please select an ID column.', true);
        return;
    }
    if (currentMultiStations.length === 0) {
        setMultiStationIdSetStatus('No stations in the current displayed list.', true);
        showToast('No stations in the current displayed list.');
        return;
    }

    setMultiStationIdSetControlDisabled(submitBtn, true);
    setMultiStationIdSetStatus('Comparing...');
    const form = new FormData();
    form.append('file', file);
    form.append('column', column);
    try {
        const response = await fetch('/api/multi-stations/id-set-values', { method: 'POST', body: form });
        const result = await response.json();
        if (!response.ok || result.status !== 'ok') {
            throw new Error(result.message || 'Could not read station IDs from workbook.');
        }
        const keywords = Array.from(new Set(
            (result.ids || []).map(id => String(id).trim().toLocaleLowerCase()).filter(Boolean)
        ));
        if (keywords.length === 0) {
            setMultiStationIdSetStatus('No non-empty IDs found in the selected column.', true);
            return;
        }

        const matchedStations = currentMultiStations.filter(st => {
            const stationId = (st.id || '').toLocaleLowerCase();
            return keywords.some(keyword => stationId.includes(keyword));
        });

        currentMultiStations = matchedStations;
        lastMultiSubsetSource = null;
        lastMultiSubsetCriteria = null;
        hasMultiSubsetOperation = true;
        renderCurrentMultiStations();

        const summary = `Matched ${matchedStations.length} station${matchedStations.length === 1 ? '' : 's'} from ${keywords.length} uploaded ID${keywords.length === 1 ? '' : 's'}.`;
        setMultiStationIdSetStatus(summary);
        showToast(summary);
    } catch (err) {
        setMultiStationIdSetStatus(err.message || 'Comparison failed.', true);
    } finally {
        setMultiStationIdSetControlDisabled(submitBtn, false);
    }
}

function sortCurrentMultiStations() {
    const numericColumns = new Set(['lat', 'lon', 'elev', 'dist']);
    const isEmpty = value => value === null || value === undefined || value === '-' ||
        (typeof value === 'string' && (value.trim() === '' || value.trim().toLowerCase() === 'none'));
    currentMultiStations.sort((a, b) => {
        const valueA = a[multiSortBy];
        const valueB = b[multiSortBy];
        if (isEmpty(valueA) && isEmpty(valueB)) return 0;
        if (isEmpty(valueA)) return 1;
        if (isEmpty(valueB)) return -1;

        let comparison;
        if (numericColumns.has(multiSortBy)) {
            comparison = Number(valueA) - Number(valueB);
        } else {
            comparison = String(valueA).localeCompare(String(valueB));
        }
        return multiSortDir === 'asc' ? comparison : -comparison;
    });
    renderCurrentMultiStations();
}

function copyMultiTable() {
    const table = document.getElementById('multiStationTable');
    if (!table) return;
    let tsv = [];
    const headers = Array.from(table.querySelectorAll('thead th')).map(th => th.innerText.replace(' \u21c5', '').trim());
    tsv.push(headers.join('\t'));
    const rows = table.querySelectorAll('tbody tr');
    rows.forEach(tr => {
        const cells = Array.from(tr.querySelectorAll('td')).map(td => td.innerText.trim());
        tsv.push(cells.join('\t'));
    });
    const textToCopy = tsv.join('\n');
    navigator.clipboard.writeText(textToCopy).then(() => { showToast('Table copied to clipboard!'); });
}

function copyMultiStatsTable() {
    const table = document.getElementById('multiStatResultTable');
    if (!table) return;
    let tsv = [];
    const headers = [
        ...Array.from(table.querySelectorAll('.multi-stat-group-row th:not(.multi-metric-header)'))
            .map(th => th.innerText.replace(' \u21c5', '').trim()),
        ...Array.from(table.querySelectorAll('.multi-metric-header')).map(th => th.innerText.trim()),
    ];
    tsv.push(headers.join('\t'));
    const rows = table.querySelectorAll('tbody tr');
    rows.forEach(tr => {
        const cells = Array.from(tr.querySelectorAll('td')).map(td => td.innerText.trim());
        tsv.push(cells.join('\t'));
    });
    const textToCopy = tsv.join('\n');
    navigator.clipboard.writeText(textToCopy).then(() => { showToast('Stats table copied to clipboard!'); });
}

function sortMultiStatTable(column) {
    if (multiStatSortCol === column) {
        multiStatSortDir = (multiStatSortDir === 'asc') ? 'desc' : 'asc';
    } else {
        multiStatSortCol = column;
        const isValue = column.startsWith('stat-value:');
        const metric = isValue ? column.slice('stat-value:'.length) : '';
        multiStatSortDir = isValue
            ? (metric.startsWith('min_') || (['period_avg_tmin', 'period_avg_tmax', 'running_mean'].includes(metric) && rawMultiStatSeason === 'winter') ? 'asc' : 'desc')
            : (['dist', 'lat', 'lon', 'elev'].includes(column) ? 'desc' : 'asc');
    }
    renderMultiStatTable();
}

function getBoundaryDateSortValue(value) {
    const match = String(value || '').match(/^(\d{2})-(\d{2})$/);
    if (!match) return NaN;
    const monthDay = Number(match[1]) * 100 + Number(match[2]);
    const hemisphere = document.querySelector('input[name="hemisphere"]:checked')?.value || 'north';
    const periodMode = getPeriodModeFromSeason(rawMultiStatSeason, hemisphere);
    const cycleStart = periodMode === 'p1' ? 716 : 116;
    const cycleGroup = monthDay < cycleStart ? 1 : 0;
    return cycleGroup * 10000 + monthDay;
}

function decorateMultiStatOptions() {
    const select = document.getElementById('multiStatSelect');
    if (!select) return;
    const seasonMode = document.querySelector('input[name="season"]:checked')?.value || 'winter';
    Array.from(select.options).forEach(option => {
        if (option.value === 'seasonal_score') {
            option.dataset.baseLabel = seasonMode === 'summer' ? option.dataset.hotLabel : option.dataset.coldLabel;
            option.textContent = option.dataset.baseLabel;
            return;
        }
        if (['period_avg_tmin', 'period_avg_tmax'].includes(option.value)) {
            const label = seasonMode === 'summer' ? option.dataset.summerLabel : option.dataset.winterLabel;
            option.dataset.baseLabel = label || option.textContent.trim();
            option.dataset.alias = getMultiStatAlias(option.value);
            option.textContent = `${option.dataset.baseLabel} (${option.dataset.alias})`;
            return;
        }
        if (option.value === 'boundary_date') {
            option.dataset.baseLabel = option.dataset.baseLabel || option.textContent.trim();
            option.dataset.alias = 'BD';
            option.textContent = `${option.dataset.baseLabel} (BD)`;
            return;
        }
        if (option.value === 'running_mean') {
            option.dataset.baseLabel = option.dataset.baseLabel || option.textContent.trim();
            option.dataset.alias = 'RM';
            option.textContent = `${option.dataset.baseLabel} (RM)`;
            return;
        }
        if (option.value === 'period_avg_tmin_threshold_days' || option.value === 'period_avg_tmax_threshold_days') {
            option.dataset.baseLabel = option.dataset.baseLabel || option.textContent.trim();
            option.dataset.alias = getMultiStatAlias(option.value);
            option.textContent = `${option.dataset.baseLabel} (${option.dataset.alias})`;
            return;
        }
        const alias = MULTI_STAT_ALIASES[option.value];
        if (!alias) return;
        const [type, optionAlias] = alias;
        const fullAlias = `${type}_${optionAlias}`;
        if (option.dataset.alias !== fullAlias) {
            option.dataset.baseLabel = option.dataset.baseLabel || option.textContent.trim();
            option.dataset.alias = fullAlias;
            option.textContent = `${option.dataset.baseLabel} (${fullAlias})`;
        }
    });
}

function getMultiStatAlias(metric, seasonMode = null) {
    seasonMode = seasonMode || document.querySelector('input[name="season"]:checked')?.value || 'winter';
    if (metric === 'seasonal_score') {
        const scoreOption = document.querySelector('#multiStatSelect option[value="seasonal_score"]');
        return seasonMode === 'summer' ? (scoreOption?.dataset.hotLabel || 'Hot Score') : (scoreOption?.dataset.coldLabel || 'Cold Score');
    }
    if (metric === 'ltfi_total') return 'LTFI-Total';
    if (metric === 'ltfi_avg') return 'LTFI-Avg';
    if (metric === 'boundary_date') return 'BD';
    if (metric === 'running_mean') return 'RM';
    if (metric === 'period_avg_tmin_threshold_days') return 'SA_NTH';
    if (metric === 'period_avg_tmax_threshold_days') return 'SA_XTH';
    if (metric === 'period_avg_tmin') {
        return seasonMode === 'summer' ? 'SA_SN' : 'SA_WN';
    }
    if (metric === 'period_avg_tmax') {
        return seasonMode === 'summer' ? 'SA_SX' : 'SA_WX';
    }
    const alias = MULTI_STAT_ALIASES[metric];
    return alias ? `${alias[0]}_${alias[1]}` : metric;
}

function getMultiStatsColumnCount() {
    const select = document.getElementById('multiStatSelect');
    const calculateAll = document.getElementById('calculateAllMultiStats')?.checked;
    return 6 + (calculateAll ? (select?.options.length || 0) : 1) * 2;
}

function renderMultiStatTable() {
    const tbody = document.querySelector('#multiStatResultTable tbody');
    if (!tbody) return;
    const table = document.getElementById('multiStatResultTable');
    const groupRow = table.querySelector('.multi-stat-group-row');
    const metricOrder = rawMultiStatMetricOrder.length
        ? rawMultiStatMetricOrder
        : Array.from(document.getElementById('multiStatSelect').options).map(option => option.value);
    const optionLabels = Object.fromEntries(Array.from(document.getElementById('multiStatSelect').options)
        .map(option => [option.value, option.dataset.baseLabel || option.textContent.trim()]));

    if (groupRow) {
        groupRow.querySelectorAll('.multi-metric-header').forEach(header => header.remove());
        metricOrder.forEach(metric => {
            const alias = getMultiStatAlias(metric, rawMultiStatSeason);
            const valueHeader = document.createElement('th');
            valueHeader.className = 'multi-metric-header';
            valueHeader.textContent = `V: ${alias}`;
            valueHeader.title = optionLabels[metric] || metric;
            valueHeader.style.cursor = 'pointer';
            valueHeader.onclick = () => sortMultiStatTable(`stat-value:${metric}`);
            const datesHeader = document.createElement('th');
            datesHeader.className = 'multi-metric-header';
            datesHeader.textContent = `DP: ${alias}`;
            datesHeader.title = optionLabels[metric] || metric;
            datesHeader.style.cursor = 'pointer';
            datesHeader.onclick = () => sortMultiStatTable(`stat-dates:${metric}`);
            groupRow.append(valueHeader, datesHeader);
        });
    }

    tbody.innerHTML = '';
    const visibleResults = rawMultiStatsResults.slice();
    if (visibleResults.length === 0) { tbody.innerHTML = `<tr><td colspan="${getMultiStatsColumnCount()}">No stats available.</td></tr>`; return; }
    visibleResults.sort((a, b) => {
        const isStatValue = multiStatSortCol.startsWith('stat-value:');
        const isStatDates = multiStatSortCol.startsWith('stat-dates:');
        const metric = isStatValue ? multiStatSortCol.slice('stat-value:'.length)
            : (isStatDates ? multiStatSortCol.slice('stat-dates:'.length) : null);
        let valA = metric ? (a.stats?.[metric] || {})[isStatDates ? 'dates' : 'val'] : a[multiStatSortCol];
        let valB = metric ? (b.stats?.[metric] || {})[isStatDates ? 'dates' : 'val'] : b[multiStatSortCol];
        if (isStatDates) {
            valA = Array.isArray(valA) ? valA.join(', ') : '';
            valB = Array.isArray(valB) ? valB.join(', ') : '';
        }

        const isEmpty = (v) => v === '-' || v === null || v === undefined || (typeof v === 'string' && v.trim() === '');
        let isEmptyA = isEmpty(valA);
        let isEmptyB = isEmpty(valB);

        if (isEmptyA && isEmptyB) return 0;
        if (isEmptyA) return 1; // A is empty -> always bottom
        if (isEmptyB) return -1; // B is empty -> always bottom

        // Both not empty, proceed with normal sort
        if (isStatValue && metric === 'boundary_date') {
            valA = getBoundaryDateSortValue(valA);
            valB = getBoundaryDateSortValue(valB);
        } else if (isStatValue || ['dist', 'lat', 'lon', 'elev'].includes(multiStatSortCol)) {
            valA = parseFloat(valA || 0);
            valB = parseFloat(valB || 0);
        }

        if (valA < valB) return multiStatSortDir === 'asc' ? -1 : 1;
        if (valA > valB) return multiStatSortDir === 'asc' ? 1 : -1;
        return 0;
    });
    visibleResults.forEach(row => {
        const tr = document.createElement('tr');
        const cls = (val) => (val && val !== '-' && val !== 'None') ? ' class="copy-cell"' : '';
        const escapeHtml = value => String(value ?? '').replace(/[&<>"']/g, char => ({
            '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
        })[char]);
        const stationError = row.error
            ? `<span title="Station data error: ${escapeHtml(row.error)}" style="color:#dc3545; cursor:help; margin-left:4px;">⚠</span>`
            : '';
        const metricCells = metricOrder.map(metric => {
            const result = (row.stats && row.stats[metric]) || { val: '-', dates: [] };
            const dates = result.dates || [];
            let datesCell = '';
            if (['ltfi_avg', 'period_avg_tmin_threshold_days', 'period_avg_tmax_threshold_days', 'seasonal_score'].includes(metric) && result.period_count) {
                datesCell = `(${result.period_count.used}/${result.period_count.total})`;
            } else if (metric === 'boundary_date' && result.boundary_detail) {
                datesCell = escapeHtml(result.boundary_detail);
            } else if (metric === 'running_mean' && result.ranges?.length) {
                datesCell = result.ranges.map(({ start, end }) => (
                    start === end ? start : `${start} ${CONSECUTIVE_RANGE_TO} ${end}`
                )).join(', ');
            } else if (metric.startsWith('consecutive_days_') && result.streaks?.length) {
                datesCell = result.streaks.map(({ start, end, boundary_missing }) => {
                    const boundaryWarning = boundary_missing ? ' <span style="color:#dc3545">❓</span>' : '';
                    return start === end
                        ? `${start}${boundaryWarning}`
                        : `${start} ${CONSECUTIVE_RANGE_TO} ${end}${boundaryWarning}`;
                }).join(', ');
            } else if (dates.length) {
                const first = dates[0];
                const isPeriod = /^\d{4}-\d{4}$/.test(first);
                const isMonth = /^(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)$/.test(first);
                const isYearMonth = /^\d{4}-\d{2}$/.test(first);
                if (isPeriod && dates.length > 1) {
                    const safeDates = dates.join(',').replace(/'/g, "\\'");
                    datesCell = `<span class="clickable-date" onclick="event.stopPropagation(); showPeriodModal('${safeDates}'.split(','), '${row.id}')" title="Click to Select Period">${dates.length} Periods Found</span>`;
                } else if (isPeriod) {
                    datesCell = `<span class="clickable-date" onclick="event.stopPropagation(); openDateDetails('period', '${first}', '${row.id}')" title="View Details">${formatPeriodLabel(first)}</span>`;
                } else if (isMonth) {
                    datesCell = dates.join(', ');
                } else if (isYearMonth) {
                    datesCell = dates.map(ym => `<span class="clickable-date" onclick="event.stopPropagation(); openDateDetails('month', '${ym}', '${row.id}')" title="View Month Details">${ym}</span>`).join(', ');
                } else {
                    datesCell = `<span class="clickable-date" onclick="event.stopPropagation(); openDateDetails('list', '${dates.join(',')}', '${row.id}')" title="View Details">${dates.join(', ')}</span>`;
                }
            }
            const formattedValue = metric === 'seasonal_score' && result.val !== '-' && result.val != null
                ? formatHalfUp(result.val, 5) : result.val;
            return `<td${cls(formattedValue)}>${formattedValue}</td><td>${datesCell}</td>`;
        }).join('');
        tr.innerHTML = `<td>${row.id}${stationError}</td><td${cls(row.name)}>${row.name}</td><td${cls(row.lat)}>${row.lat}</td><td${cls(row.lon)}>${row.lon}</td><td${cls(row.elev)}>${row.elev}</td><td${cls(row.dist)}>${row.dist}</td>${metricCells}`;
        tbody.appendChild(tr);
    });
}

function getMultiStatsColumnVRows() {
    if (!multiStatsColumnVBounds) return rawMultiStatsResults.slice();
    const firstMetric = rawMultiStatMetricOrder.length
        ? rawMultiStatMetricOrder[0]
        : document.getElementById('multiStatSelect')?.value;
    return rawMultiStatsResults.filter(row => {
        const value = row.stats?.[firstMetric]?.val;
        if (value === null || value === undefined || String(value).trim() === '') return false;
        const numericValue = typeof value === 'number' ? value : Number(String(value).trim());
        return Number.isFinite(numericValue) &&
            (multiStatsColumnVBounds.min === null || numericValue >= multiStatsColumnVBounds.min) &&
            (multiStatsColumnVBounds.max === null || numericValue <= multiStatsColumnVBounds.max);
    });
}

function renderMultiStatsColumnVStationSubset() {
    const tbody = document.querySelector('#multiStationTable tbody');
    const countEl = document.getElementById('multiStationCount');
    const countryHeader = document.getElementById('multiStationCountryHeader');
    if (!tbody) return;

    if (countryHeader) {
        countryHeader.textContent = `V \u21c5`;
        countryHeader.onclick = sortMultiStatsColumnVSubset;
    }
    const firstMetric = rawMultiStatMetricOrder.length
        ? rawMultiStatMetricOrder[0]
        : document.getElementById('multiStatSelect')?.value;
    const subset = (multiStatsColumnVSubsetRows || []).slice().sort((a, b) => {
        const valueA = Number(a.stats?.[firstMetric]?.val);
        const valueB = Number(b.stats?.[firstMetric]?.val);
        return multiStatsColumnVSortDir === 'asc' ? valueA - valueB : valueB - valueA;
    });
    tbody.innerHTML = '';
    if (countEl) countEl.textContent = String(subset.length);
    if (subset.length === 0) {
        tbody.innerHTML = '<tr><td colspan="7" style="text-align:center;">No matching stations found.</td></tr>';
        return;
    }

    const columns = ['id', 'name', 'lat', 'lon', 'elev', 'dist'];
    subset.forEach(row => {
        const tr = document.createElement('tr');
        columns.forEach(column => {
            const td = document.createElement('td');
            td.className = 'copy-cell';
            td.textContent = row[column] ?? '';
            tr.appendChild(td);
        });
        const vCell = document.createElement('td');
        const vValue = row.stats?.[firstMetric]?.val;
        vCell.className = 'copy-cell';
        vCell.textContent = vValue ?? '';
        tr.appendChild(vCell);
        tbody.appendChild(tr);
    });
}

function sortMultiStatsColumnVSubset() {
    multiStatsColumnVSortDir = multiStatsColumnVSortDir === 'asc' ? 'desc' : 'asc';
    renderMultiStatsColumnVStationSubset();
}

function toggleMultiStatsColumnVFilter() {
    const enabled = document.getElementById('multiStatsColumnVFilterEnabled')?.checked;
    const inputs = document.getElementById('multiStatsColumnVFilterInputs');
    if (inputs) inputs.style.display = enabled ? 'flex' : 'none';
    if (!enabled) {
        multiStatsColumnVBounds = null;
        multiStatsColumnVSubsetRows = null;
        renderCurrentMultiStations();
    }
}

function getMultiStatsColumnVSubset() {
    const minInput = document.getElementById('multiStatsColumnVMin');
    const maxInput = document.getElementById('multiStatsColumnVMax');
    if (!minInput || !maxInput || !minInput.checkValidity() || !maxInput.checkValidity()) {
        alert('Enter a valid numeric value for each V condition you use.');
        return;
    }
    const min = minInput.value.trim() === '' ? null : minInput.valueAsNumber;
    const max = maxInput.value.trim() === '' ? null : maxInput.valueAsNumber;
    if ((min !== null && !Number.isFinite(min)) || (max !== null && !Number.isFinite(max))) {
        alert('Enter numeric values for the V conditions.');
        return;
    }
    if (min !== null && max !== null && min > max) {
        alert('The V >= value must be less than or equal to the V <= value.');
        return;
    }
    multiStatsColumnVBounds = { min, max };
    multiStatsColumnVSubsetRows = getMultiStatsColumnVRows();
    multiStatsColumnVSortDir = 'asc';
    renderMultiStatsColumnVStationSubset();
}

async function calcMultiStats() {
    if (!validateDateRange()) return;
    if (!validateValidTemperatureRange()) return;
    if (!validateRunningMeanDays()) return;
    let stationsForStats = currentMultiStations.slice();
    if (multiStatsColumnVBounds && document.getElementById('multiStatsColumnVFilterEnabled')?.checked) {
        stationsForStats = (multiStatsColumnVSubsetRows || []).map(row => ({ id: row.id, dist: row.dist }));
    }
    const loading = document.getElementById('multiStatLoading');
    const tbody = document.querySelector('#multiStatResultTable tbody');
    if (!tbody) return;
    tbody.innerHTML = '';
    const timerResultArea = document.getElementById('multiStatTimerResult');
    if (timerResultArea) timerResultArea.innerText = '';
    rawMultiStatsResults = [];
    rawMultiStatMetricOrder = [];
    if (stationsForStats.length === 0) { alert("No stations in list. Update Part 4 first."); return; }
    loading.classList.remove('hidden');

    const selectedMetric = document.getElementById('multiStatSelect').value;
    multiStatSortCol = `stat-value:${selectedMetric}`;
    multiStatSortDir = selectedMetric.startsWith('min_') || (['period_avg_tmin', 'period_avg_tmax', 'running_mean'].includes(selectedMetric) && rawMultiStatSeason === 'winter') ? 'asc' : 'desc';

    const timerSpan = document.getElementById('multiStatTimer');
    const startTime = Date.now();
    const timerInterval = setInterval(() => {
        const elapsed = ((Date.now() - startTime) / 1000).toFixed(1);
        timerSpan.innerText = `(${elapsed}s)`;
    }, 100);

    const distMap = {};
    stationsForStats.forEach(s => distMap[s.id] = s.dist);

    const seasonMode = document.querySelector('input[name="season"]:checked').value;
    rawMultiStatSeason = seasonMode;
    const hemisphere = document.querySelector('input[name="hemisphere"]:checked').value;
    const periodMode = getPeriodModeFromSeason(seasonMode, hemisphere);

    const payload = {
        station_ids: stationsForStats.map(s => s.id),
        source: document.getElementById('dataSource').value,
        ssod_access_method: getSsodAccessMethod(),
        gsod_access_method: getGsodAccessMethod(),
        metric: selectedMetric,
        start_date: document.getElementById('startDate').value,
        end_date: document.getElementById('endDate').value,
        month_filter: document.getElementById('monthFilter').value,
        day_filter: document.getElementById('dayFilter').value || '0',
        period: periodMode,
        hemisphere,
        cold_hot_month: document.getElementById('coldHotCalendarMonth')?.value || (seasonMode === 'winter' ? (hemisphere === 'north' ? '1' : '7') : (hemisphere === 'north' ? '7' : '1')),
        min_days: document.getElementById('advancedMinDaysInput')?.value || '60',
        tmin_val: document.getElementById('tminVal').value,
        tmin_dir: document.getElementById('tminDir').value,
        tavg_val: document.getElementById('tavgVal').value,
        tavg_dir: document.getElementById('tavgDir').value,
        tmax_val: document.getElementById('tmaxVal').value,
        tmax_dir: document.getElementById('tmaxDir').value,
        boundary_date_order: document.getElementById('boundaryDateOrder').value,
        boundary_date_element: document.getElementById('boundaryDateElement').value,
        boundary_date_operator: document.getElementById('boundaryDateOperator').value,
        boundary_date_threshold: document.getElementById('boundaryDateThreshold').value,
        ...getValidTemperatureRangeParams(),
        running_mean_days: document.getElementById('runningMeanDays')?.value || '30',
        running_mean_what: document.getElementById('runningMeanWhat')?.value || 'avg',
        season: seasonMode,
        calculate_all_options: document.getElementById('calculateAllMultiStats').checked,
    };

    try {
        const response = await fetch('/get_multi_stats', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            credentials: 'same-origin',
            body: JSON.stringify(payload)
        });
        if (response.status === 401) { window.location.href = "/login"; return; }
        const result = await response.json();
        if (result.status === 'success') {
            rawMultiStatMetricOrder = result.metric_order || [];
            result.results.forEach(row => { row.dist = distMap[row.id]; rawMultiStatsResults.push(row); });
            renderMultiStatTable();
        } else { tbody.innerHTML = `<tr><td colspan="${getMultiStatsColumnCount()}">Error: ${result.message}</td></tr>`; }
    } catch (err) { tbody.innerHTML = `<tr><td colspan="${getMultiStatsColumnCount()}">Network Error</td></tr>`; }
    finally {
        clearInterval(timerInterval);
        const elapsed = ((Date.now() - startTime) / 1000).toFixed(2);
        // Use the translation if possible, or just build the string
        // We can't easily call t() from JS, so we'll use a data attribute or similar if we wanted to be perfect
        // But the user requested a timer inside the area, and we added a span next to the loading text.
        // Let's refine the script.js to use the translation provided in the window object if we add it.
        loading.classList.add('hidden');
        timerSpan.innerText = ''; // Clear the intermediate timer

        // Show final time in the table header or near it.
        // For now, let's just stick it in a dedicated spot or log it.
        // Actually, let's update the UI to show the final time even after loading finishes.
        const timerResultArea = document.getElementById('multiStatTimerResult');
        if (timerResultArea) {
            const timerMsg = TIMER_LABEL_JS.replace('{time}', elapsed);
            timerResultArea.innerText = timerMsg;
        }
    }
}

function triggerServerSort(columnName) {
    document.getElementById('sortingLoading').classList.remove('hidden');
    if (currentSortBy === columnName) { currentSortDir = (currentSortDir === 'asc') ? 'desc' : 'asc'; }
    else { currentSortBy = columnName; currentSortDir = 'desc'; }
    fetchData(true);
}
function triggerMultiSort(columnName) {
    if (multiSortBy === columnName) { multiSortDir = (multiSortDir === 'asc') ? 'desc' : 'asc'; }
    else { multiSortBy = columnName; multiSortDir = 'asc'; }
    if (hasMultiSubsetOperation) {
        sortCurrentMultiStations();
        return;
    }
    const loader = document.getElementById('multiStationLoading');
    if (loader) loader.classList.remove('hidden');
    fetchData(true, { updateMultiStations: true });
}
function sortPeriodTable(column) {
    if (periodSortCol === column) { periodSortDir = (periodSortDir === 'asc') ? 'desc' : 'asc'; }
    else { periodSortCol = column; periodSortDir = 'desc'; }
    renderPeriodTable();
}

function syncPeriodColumns() {
    const hemi = document.querySelector('input[name="hemisphere"]:checked').value;
    const season = document.querySelector('input[name="season"]:checked').value;
    const peri = getPeriodModeFromSeason(season, hemi);

    if ((hemi === 'north' && peri === 'p1') || (hemi === 'south' && peri === 'p2')) {
        periodColVisibility.min_tmin = true;
        periodColVisibility.min_tmax = true;
        periodColVisibility.max_tmin = false;
        periodColVisibility.max_tmax = false;
    } else {
        periodColVisibility.min_tmin = false;
        periodColVisibility.min_tmax = false;
        periodColVisibility.max_tmin = true;
        periodColVisibility.max_tmax = true;
    }
    renderPeriodTable();
}
function renderPeriodTable() {
    const tbody = document.querySelector('#periodStatsTable tbody');
    if (!tbody) return;
    tbody.innerHTML = '';
    const setHeaderDisplay = (id, visible) => {
        const el = document.getElementById(id);
        if (el) el.style.display = visible ? '' : 'none';
    };
    setHeaderDisplay('th_min_tmin', periodColVisibility.min_tmin);
    setHeaderDisplay('th_min_tmax', periodColVisibility.min_tmax);
    setHeaderDisplay('th_max_tmin', periodColVisibility.max_tmin);
    setHeaderDisplay('th_max_tmax', periodColVisibility.max_tmax);

    if (rawPeriodStats.length === 0) {
        let colCount = 5;
        if (periodColVisibility.min_tmin) colCount++;
        if (periodColVisibility.max_tmin) colCount++;
        if (periodColVisibility.min_tmax) colCount++;
        if (periodColVisibility.max_tmax) colCount++;
        tbody.innerHTML = `<tr><td colspan="${colCount}">No period data available.</td></tr>`;
        return;
    }
    rawPeriodStats.sort((a, b) => {
        let valA, valB;
        if (['range'].includes(periodSortCol)) {
            return periodSortDir === 'asc' ? a[periodSortCol].localeCompare(b[periodSortCol]) : b[periodSortCol].localeCompare(a[periodSortCol]);
        }

        // Extract value function
        const getVal = (obj) => {
            if (['cnt_tmin', 'cnt_tavg', 'cnt_tmax', 'count_actual'].includes(periodSortCol)) return obj[periodSortCol];
            return (obj[periodSortCol] && obj[periodSortCol].val) ? obj[periodSortCol].val : '-';
        };

        valA = getVal(a);
        valB = getVal(b);

        const isEmpty = (v) => v === '-' || v === null || v === undefined || (typeof v === 'string' && v.trim() === '');
        let isEmptyA = isEmpty(valA);
        let isEmptyB = isEmpty(valB);

        if (isEmptyA && isEmptyB) return 0;
        if (isEmptyA) return 1;
        if (isEmptyB) return -1;

        // Numeric sort
        valA = parseFloat(valA);
        valB = parseFloat(valB);

        if (valA < valB) return periodSortDir === 'asc' ? -1 : 1;
        if (valA > valB) return periodSortDir === 'asc' ? 1 : -1;
        return 0;
    });
    rawPeriodStats.forEach(p => {
        const tr = document.createElement('tr');
        const renderWithTooltip = (obj) => {
            if (obj.val === '-' || !obj.dates || obj.dates.length === 0) { return obj.val; }
            const dateText = obj.dates.length > 20 ? obj.dates.slice(0, 20).join('\n') + `\n...and ${obj.dates.length - 20} more` : obj.dates.join('\n');
            return `<div class="tooltip-container">
                        <span>${obj.val}</span>
                        <span class="tooltip-note clickable-date" onclick="event.stopPropagation(); openDateDetails('list', '${obj.dates.join(',')}')" title="Click to view details">${dateText}</span>
                    </div>`;
        };
    const getStyle = (key) => periodColVisibility[key] ? '' : 'display: none;';
    const getCls = (obj) => (obj && obj.val !== '-') ? ' class="copy-cell"' : '';
    const selectedSeason = document.querySelector('input[name="season"]:checked')?.value || 'winter';
    const selectedHemisphere = document.querySelector('input[name="hemisphere"]:checked')?.value || 'north';
    const periodMode = getPeriodModeFromSeason(selectedSeason, selectedHemisphere);
    const periodLabel = period => periodMode === 'p2' ? period.split('-')[0] : period;

        tr.innerHTML = `
            <td><span class="clickable-date" onclick="event.stopPropagation(); openDateDetails('period', '${p.range}')" title="View Period Details">${periodLabel(p.range)}</span></td>
            <td class="copy-cell" title="Click to copy">${p.count_actual} / ${p.count_expected}</td>
            <td style="${getStyle('min_tmin')}"${getCls(p.min_tmin)}>${renderWithTooltip(p.min_tmin)}</td>
            <td style="${getStyle('min_tmax')}"${getCls(p.min_tmax)}>${renderWithTooltip(p.min_tmax)}</td>
            <td style="${getStyle('max_tmin')}"${getCls(p.max_tmin)}>${renderWithTooltip(p.max_tmin)}</td>
            <td style="${getStyle('max_tmax')}"${getCls(p.max_tmax)}>${renderWithTooltip(p.max_tmax)}</td>
            <td class="copy-cell"><span title="Click to copy">${p.cnt_tmin}</span></td>
            <td class="copy-cell"><span title="Click to copy">${p.cnt_tavg}</span></td>
            <td class="copy-cell"><span title="Click to copy">${p.cnt_tmax}</span></td>
        `;
        tbody.appendChild(tr);
    });
}

// --- MAIN FETCH ---
async function fetchData(keepSort = false, options = {}) {
    const shouldUpdateMultiStations = Boolean(options.updateMultiStations);
    if (!validateDateRange()) return;
    if (!validateValidTemperatureRange()) return;
    if (!validateRunningMeanDays()) return;
    const loading = document.getElementById('loading');
    const sortingLoading = document.getElementById('sortingLoading');
    const multiStationLoading = document.getElementById('multiStationLoading');
    const errorMsg = document.getElementById('errorMsg');
    const recordsTbody = document.querySelector('#recordsTable tbody');
    const multiTbody = document.querySelector('#multiStationTable tbody');

    const recordLimit = document.getElementById('recordLimitSelect').value;
    const source = document.getElementById('dataSource').value;

    // SAFE GET for Multi Params (might not exist for basic users)
    const multiLimitSelect = document.getElementById('multiLimitSelect');
    const multiLimit = multiLimitSelect ? multiLimitSelect.value : 15;

    recordsTbody.innerHTML = '';
    rawMonthlyList = [];
    renderMonthlyList();
    if (shouldUpdateMultiStations) {
        if (multiTbody) {
            multiTbody.innerHTML = '';
            const countEl = document.getElementById('multiStationCount');
            if (countEl) countEl.innerText = '0';
        }
        currentMultiStations = [];
        originalMultiStations = [];
        hasMultiSubsetOperation = false;
        lastMultiSubsetSource = null;
        lastMultiSubsetCriteria = null;
    }
    rawPeriodStats = [];
    renderPeriodTable();

    errorMsg.textContent = '';

    syncPeriodColumns();
    if ((!sortingLoading || sortingLoading.classList.contains('hidden')) &&
        (!multiStationLoading || multiStationLoading.classList.contains('hidden'))) {
        loading.classList.remove('hidden');
    }

    const finalStationId = document.getElementById('stationId').value || document.getElementById('stationInput').value;

    const seasonMode = document.querySelector('input[name="season"]:checked').value;
    const hemisphere = document.querySelector('input[name="hemisphere"]:checked').value;
    const periodMode = getPeriodModeFromSeason(seasonMode, hemisphere);

    // Dynamic Default Sort Logic
    if (!keepSort) {
        if (seasonMode === 'winter') {
            currentSortBy = 'TMIN';
            currentSortDir = 'asc';
        } else {
            currentSortBy = 'TMAX';
            currentSortDir = 'desc';
        }
    }

    const payload = {
        station_id: finalStationId,
        source: source,
        ssod_access_method: getSsodAccessMethod(),
        gsod_access_method: getGsodAccessMethod(),
        start_date: document.getElementById('startDate').value,
        end_date: document.getElementById('endDate').value,
        month_filter: document.getElementById('monthFilter').value,
        day_filter: document.getElementById('dayFilter') ? (document.getElementById('dayFilter').value || '0') : '0',
        period: periodMode,
        hemisphere: hemisphere,
        season: seasonMode,
        cold_hot_month: document.getElementById('coldHotCalendarMonth')?.value || (seasonMode === 'winter' ? (hemisphere === 'north' ? '1' : '7') : (hemisphere === 'north' ? '7' : '1')),
        min_days: document.getElementById('advancedMinDaysInput')?.value || '60',
        sort_by: currentSortBy,
        sort_dir: currentSortDir,
        limit: recordLimit,

        tmin_val: document.getElementById('tminVal').value,
        tmin_dir: document.getElementById('tminDir').value,
        tavg_val: document.getElementById('tavgVal').value,
        tavg_dir: document.getElementById('tavgDir').value,
        tmax_val: document.getElementById('tmaxVal').value,
        tmax_dir: document.getElementById('tmaxDir').value,
        boundary_date_order: document.getElementById('boundaryDateOrder').value,
        boundary_date_element: document.getElementById('boundaryDateElement').value,
        boundary_date_operator: document.getElementById('boundaryDateOperator').value,
        boundary_date_threshold: document.getElementById('boundaryDateThreshold').value,
        ...getValidTemperatureRangeParams(),

        custom_avg_tmin: document.getElementById('customAvgTmin').value,
        custom_avg_tavg: document.getElementById('customAvgTavg').value,
        custom_avg_tmax: document.getElementById('customAvgTmax').value,
        running_mean_days: document.getElementById('runningMeanDays')?.value || '30',
        running_mean_what: document.getElementById('runningMeanWhat')?.value || 'avg',

        // Safe getters for advanced params
        center_mode: document.querySelector('input[name="centerMode"]:checked')?.value || 'station',
        ...getCenterCoordinates(),
        max_dist: (() => {
            const raw = getElementValueSafe('maxDist', 'no_limit').trim();
            return (!raw || raw === 'no_limit') ? 'no_limit' : raw;
        })(),
        country_limit: getElementValueSafe('countryLimit', ''),
        lat_min: getElementValueSafe('latMin', ''),
        lat_max: getElementValueSafe('latMax', ''),
        include_opposite_lat: document.getElementById('includeOppositeLat') ? document.getElementById('includeOppositeLat').checked : false,
        lon_min: getElementValueSafe('lonMin', ''),
        lon_max: getElementValueSafe('lonMax', ''),
        elev_min: getElementValueSafe('elevMin', ''),
        elev_max: getElementValueSafe('elevMax', ''),
        wban_limit: document.querySelector('input[name="wbanLimit"]:checked') ? document.querySelector('input[name="wbanLimit"]:checked').value : 'no',

        multi_sort_by: multiSortBy,
        multi_sort_dir: multiSortDir,
        multi_limit: multiLimit,
        include_multi_stations: shouldUpdateMultiStations
    };

    const kmlInput = document.getElementById('kmlUpload');
    if (kmlInput && kmlInput.files.length > 0) {
        const file = kmlInput.files[0];
        payload.kml_content = await new Promise((resolve) => {
            const reader = new FileReader();
            reader.onload = e => resolve(e.target.result);
            reader.onerror = () => resolve('');
            reader.readAsText(file);
        });
    }

    try {
        const response = await fetch('/get_data', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            credentials: 'same-origin',
            body: JSON.stringify(payload)
        });

        if (response.status === 401) {
            errorMsg.textContent = "Authentication required. Please login first.";
            window.location.href = "/login";
            return;
        }

        if (!response.ok) {
            errorMsg.textContent = `Server error: ${response.status} ${response.statusText} `;
            return;
        }

        const result = await response.json();
        if (result.status === 'error') {
            errorMsg.textContent = result.message;
            return;
        }

        updateStatRow('tmin', result.stats.TMIN);
        updateStatRow('tavg', result.stats.TAVG);
        updateStatRow('tmax', result.stats.TMAX);
        document.getElementById('globalBoundaryDateV').textContent = result.boundary_date?.md || '-';
        document.getElementById('globalBoundaryDateDP').textContent = result.boundary_date?.detail || '-';
        const runningMeanEl = document.getElementById('globalRunningMeanValue');
        if (runningMeanEl) {
            const runningMean = result.running_mean;
            const runningMeanVal = runningMean && typeof runningMean === 'object' ? runningMean.val : runningMean;
            const runningMeanRanges = runningMean && typeof runningMean === 'object' && Array.isArray(runningMean.ranges)
                ? runningMean.ranges : [];
            if (runningMeanVal === undefined || runningMeanVal === null || runningMeanVal === '-') {
                runningMeanEl.textContent = '-';
                runningMeanEl.classList.remove('copyable');
            } else {
                const rangeText = runningMeanRanges.map(({ start, end }) => (
                    start === end ? start : `${start} ${CONSECUTIVE_RANGE_TO} ${end}`
                )).join(', ');
                runningMeanEl.textContent = rangeText ? `${runningMeanVal} (${rangeText})` : String(runningMeanVal);
                runningMeanEl.classList.add('copyable');
            }
        }
        const advancedStats = result.advanced_stats || {};
        const advancedBox = document.getElementById('advancedSeasonStats');
        const advancedTitle = document.getElementById('advancedSeasonStatsTitle');
        updateAdvancedStatLabels(result.season);
        if (advancedTitle && advancedBox) {
            advancedTitle.textContent = result.season === 'summer' ? advancedBox.dataset.hotTitle : advancedBox.dataset.coldTitle;
        }
        ['i1', 'i2', 'i3', 'i4', 'i5', 'i6', 'i7', 'i8', 'score'].forEach(key => {
            const el = document.getElementById(`advanced-${key}`);
            if (!el) return;
            const value = advancedStats[key];
            if (value === '-' || value == null) {
                el.textContent = '-';
                el.classList.remove('copyable');
                if (key === 'score') delete el.dataset.preciseValue;
            } else {
                el.textContent = formatHalfUp(value, key === 'score' ? 5 : 1);
                el.classList.add('copyable');
                if (key === 'score') el.dataset.preciseValue = String(value);
            }
        });

        const updateSummaryCell = (id, data) => {
            const el = document.getElementById(id);
            if (!el) return;
            if (data.val === '-' || data.val === undefined || data.val === null) {
                el.innerHTML = '-';
                el.classList.remove('copy-cell');
            } else {
                el.innerHTML = `<span>${data.val}</span><span class="stat-subtext">(${data.used}/${data.total})</span>`;
                el.classList.add('copy-cell');
            }
        };
        updateSummaryCell('sum-avg-min-tmin', result.period_summary.avg_min_tmin);
        updateSummaryCell('sum-avg-min-tmax', result.period_summary.avg_min_tmax);
        updateSummaryCell('sum-avg-max-tmin', result.period_summary.avg_max_tmin);
        updateSummaryCell('sum-avg-max-tmax', result.period_summary.avg_max_tmax);

        rawPeriodStats = result.period_stats;
        renderPeriodTable();

        if (result.records.length === 0) {
            recordsTbody.innerHTML = '<tr><td colspan="4" style="text-align:center;">No records found.</td></tr>';
        } else {
            result.records.forEach(row => {
                const tr = document.createElement('tr');
                const tmin = (row.TMIN === null || row.TMIN === undefined || Number.isNaN(row.TMIN)) ? '-' : row.TMIN;
                const tavg = (row.TAVG === null || row.TAVG === undefined || Number.isNaN(row.TAVG)) ? '-' : row.TAVG;
                const tmax = (row.TMAX === null || row.TMAX === undefined || Number.isNaN(row.TMAX)) ? '-' : row.TMAX;

                const cls = (val) => (val !== '-') ? ' class="copy-cell"' : '';
                tr.innerHTML = `<td>${row.DATE}</td><td${cls(tmin)}>${tmin}</td><td${cls(tavg)}>${tavg}</td><td${cls(tmax)}>${tmax}</td>`;
                recordsTbody.appendChild(tr);
            });
        }

        rawMonthlyList = result.monthly_list || [];
        renderMonthlyList();

        if (shouldUpdateMultiStations && multiTbody) {
            if (result.multi_stations && result.multi_stations.length > 0) {
                currentMultiStations = result.multi_stations;
                originalMultiStations = result.multi_stations.slice();
                renderCurrentMultiStations();
            } else {
                multiTbody.innerHTML = '<tr><td colspan="7" style="text-align:center;">No matching stations found.</td></tr>';
                const countEl = document.getElementById('multiStationCount');
                if (countEl) countEl.innerText = '0';
            }
        }

    } catch (err) {
        errorMsg.textContent = `Error fetching data: ${err.message}. Please check your connection and try again.`;
        console.error('Fetch error:', err);
    } finally {
        loading.classList.add('hidden');
        if (sortingLoading) sortingLoading.classList.add('hidden');
        if (multiStationLoading) multiStationLoading.classList.add('hidden');
    }
}

// ... (Rest of UI Helpers: updateStatRow, toggleElementFilter, applyElementFilter, click listener) ...
function updateStatRow(prefix, data) {
    const renderCell = (elId, obj) => {
        const el = document.getElementById(elId);
        if (!obj || obj.val === '-' || obj.val === undefined || obj.val === null) {
            el.innerHTML = '-';
            el.classList.remove('copy-cell');
            return;
        }
        el.classList.add('copy-cell');
        if (!obj.dates || obj.dates.length === 0) {
            el.innerHTML = `<span>${obj.val}</span>`;
        } else {
            const dateText = obj.dates.length > 20 ? obj.dates.slice(0, 20).join('\n') + `\n...and ${obj.dates.length - 20} more` : obj.dates.join('\n');
            el.innerHTML = `<div class="tooltip-container">
                        <span>${obj.val}</span>
                        <span class="tooltip-note clickable-date" onclick="event.stopPropagation(); openDateDetails('list', '${obj.dates.join(',')}')" title="Click to view details">${dateText}</span>
                    </div>`;
        }
    };
    renderCell(`stat-${prefix}-min`, data.min);
    renderCell(`stat-${prefix}-max`, data.max);

    const setSimpleCell = (elId, val) => {
        const el = document.getElementById(elId);
        if (val === '-' || val === undefined || val === null) {
            el.innerHTML = '-';
            el.classList.remove('copy-cell');
        } else {
            el.innerHTML = `<span>${val}</span>`;
            el.classList.add('copy-cell');
        }
    };
    setSimpleCell(`stat-${prefix}-avg`, data.avg);
    setSimpleCell(`stat-${prefix}-power`, data.explosive_power);
    setSimpleCell(`stat-${prefix}-count`, data.count_match);
    setSimpleCell(`stat-${prefix}-total`, data.total);
}

// Removed unused element filter functions

function togglePogodaiklimatInputs() {
    const cb = document.getElementById('enablePogodaiklimatLink');
    const inputsDiv = document.getElementById('pogodaiklimatInputs');
    if (cb && cb.checked) {
        inputsDiv.style.display = 'flex';
    } else {
        inputsDiv.style.display = 'none';
    }
}

function applyPogodaiklimatLinks() {
    const startIndex = parseInt(document.getElementById('pogodaStartIndex').value, 10);
    const endIndex = parseInt(document.getElementById('pogodaEndIndex').value, 10);
    
    if (isNaN(startIndex) || isNaN(endIndex) || startIndex < 0 || endIndex < startIndex) {
        alert("Invalid start or end index.");
        return;
    }
    
    const table = document.getElementById('multiStationTable');
    if (!table) return;
    
    const rows = table.querySelectorAll('tbody tr');
    rows.forEach(tr => {
        // The first cell is the ID
        const td = tr.querySelector('td');
        if (td) {
            // Get the raw text content without HTML tags
            const originalText = td.textContent.trim();
            // Ensure this is a valid station row (not the 'No matching stations found' row)
            if (originalText && originalText !== '-' && !originalText.includes('No matching stations')) {
                // Ensure indices are within bounds
                const actualEnd = Math.min(endIndex, originalText.length);
                const subStr = originalText.substring(startIndex, actualEnd);
                if (subStr) {
                    td.innerHTML = `<a href="https://www.pogodaiklimat.ru/history/${subStr}.htm" target="_blank" onclick="event.stopPropagation()">${originalText}</a>`;
                    td.classList.remove('copy-cell');
                }
            }
        }
    });
}

function toggleKmlClearBtn() {
    const kmlInput = document.getElementById('kmlUpload');
    const clearBtn = document.getElementById('clearKmlBtn');
    if (clearBtn && kmlInput) {
        clearBtn.style.display = (kmlInput.files && kmlInput.files.length > 0) ? 'inline-block' : 'none';
    }
}

function clearKmlFile() {
    const kmlInput = document.getElementById('kmlUpload');
    if (kmlInput) {
        kmlInput.value = '';
    }
    const clearBtn = document.getElementById('clearKmlBtn');
    if (clearBtn) {
        clearBtn.style.display = 'none';
    }
}
