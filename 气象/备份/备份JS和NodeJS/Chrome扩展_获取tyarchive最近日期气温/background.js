// When the toolbar icon is clicked:
//  - If content.js is already running (auto-injected), send a toggleUI message
//  - If the tab somehow doesn't have it yet, inject it first then toggle
chrome.action.onClicked.addListener(async (tab) => {
  if (!tab.id) return;

  try {
    // Try sending toggleUI message to already-running content script
    const response = await chrome.tabs.sendMessage(tab.id, { action: 'toggleUI' });
    if (response && response.status === 'ok') return;
  } catch (err) {
    // Content script not yet running (e.g. page was open before extension was installed)
    // Inject it first
    try {
      await chrome.scripting.executeScript({
        target: { tabId: tab.id },
        files: ['content.js']
      });
    } catch (injErr) {
      console.error('[Tyarchive BG] Injection failed:', injErr);
    }
  }
});



// ── Clipboard relay ─────────────────────────────────────────────────────────────
// Content scripts lose the user-gesture context by the time the chart data
// arrives.  The background can use chrome.scripting.executeScript to run code
// in the tab's page context — this is always trusted and requires no gesture.
chrome.runtime.onMessage.addListener((request, sender, sendResponse) => {

  // ── triggerDataViewMain ───────────────────────────────────────────────────
  // Runs in world:'MAIN' to access window.echarts.  Instead of trying to click
  // the in-canvas toolbox icon, we extract chart data directly via getOption()
  // and return it as TSV text for showTextDataView() to consume.
  if (request.action === 'triggerDataViewMain' && sender.tab && sender.tab.id != null) {
    chrome.scripting.executeScript({
      target: { tabId: sender.tab.id, allFrames: true },
      world: 'MAIN',
      func: (selectedLabel) => {
        // ── Find the ECharts instance ─────────────────────────────────────
        let chartInst = null;
        if (selectedLabel) {
          // Only use the frame whose search box still shows this station.
          const search = document.getElementById('search');
          const info = document.getElementById('station-info-display');
          if (!search || search.value.trim() !== selectedLabel || !info?.textContent.trim()) {
            return { ok: false, error: 'Selected station changed' };
          }
          const parts = selectedLabel.match(/^([A-Za-z0-9]+)\s*[-－–]\s*(.+)$/);
          if (!parts) return { ok: false, error: 'Invalid station label' };
          const stationId = parts[1].toUpperCase();
          const stationName = parts[2].split(/\s*[-－–]\s*/).pop().toUpperCase();
          const matching = [];
          const unnamed = [];
          if (window.echarts) {
            for (const div of document.querySelectorAll('div')) {
              try {
                const inst = window.echarts.getInstanceByDom(div);
                if (!inst) continue;
                const rect = div.getBoundingClientRect();
                if (!rect.width || !rect.height) continue;
                const opt = inst.getOption();
                if (!opt.xAxis?.[0]?.data?.length || (opt.series || []).length < 6) continue;
                const title = (Array.isArray(opt.title) ? opt.title[0]?.text : opt.title?.text) || '';
                const upper = String(title).toUpperCase();
                if (upper.includes(stationId) || (stationName && upper.includes(stationName))) {
                  matching.push(inst);
                } else if (!/[A-Za-z]?\d{4,}/.test(upper)) {
                  unnamed.push(inst);
                }
              } catch (_) {}
            }
          }
          if (matching.length === 1) chartInst = matching[0];
          else if (!matching.length && unnamed.length === 1) chartInst = unnamed[0];
          if (!chartInst) return { ok: false, error: 'Selected station chart not found' };
        }
        if (!chartInst && window.echarts) {
          for (const div of document.querySelectorAll('div')) {
            try {
              const inst = window.echarts.getInstanceByDom(div);
              if (inst) { chartInst = inst; break; }
            } catch (_) {}
          }
        }
        if (!chartInst) return { ok: false, error: 'ECharts instance not found' };

        // ── Extract data via getOption() ──────────────────────────────────
        try {
          const opt = chartInst.getOption();
          const xAxis = opt.xAxis && opt.xAxis[0];
          const dates = (xAxis && xAxis.data) || [];
          const series = opt.series || [];
          if (!dates.length) return { ok: false, error: 'No xAxis data' };

          // ── Extract chart title text (contains station number) ──────────
          let chartTitle = '';
          try {
            const titleArr = opt.title;
            if (Array.isArray(titleArr) && titleArr.length > 0) {
              chartTitle = titleArr[0].text || '';
            } else if (titleArr && titleArr.text) {
              chartTitle = titleArr.text;
            }
          } catch (_) {}

          // Build TSV: each row = date \t s0 \t s1 \t ...
          // This mirrors the native ECharts data-view output format.
          const lines = [];
          for (let i = 0; i < dates.length; i++) {
            const cols = [dates[i]];
            for (const s of series) {
              let val = s.data && s.data[i];
              // Handle various ECharts data formats
              if (val == null) { cols.push(''); continue; }
              if (typeof val === 'object' && !Array.isArray(val)) val = val.value;
              if (Array.isArray(val)) val = val.length > 1 ? val[1] : val[0];
              cols.push(val != null && val !== '' ? String(val) : '');
            }
            lines.push(cols.join('\t'));
          }
          return {
            ok: true, method: 'directExtract', data: lines.join('\n'), chartTitle,
            seriesNames: series.map(s => String(s.name || ''))
          };
        } catch (e) {
          return { ok: false, error: 'getOption extract failed: ' + e.message };
        }
      },
      args: [request.stationLabel || '']
    }).then((results) => {
      const r = results?.map(item => item.result).find(result => result?.ok);
      sendResponse(r || { ok: false, error: 'No result' });
    }).catch((e) => {
      console.error('[Tyarchive BG] triggerDataViewMain failed:', e);
      sendResponse({ ok: false, error: e.message || String(e) });
    });
    return true; // keep channel open
  }

  // ── getChartTitle ─────────────────────────────────────────────────────────
  // Extracts just the ECharts chart title text from the page's MAIN world.
  // Used by native data-view code paths (table/textarea) that need the title
  // for station number verification but don't have it from triggerDataViewMain.
  if (request.action === 'getChartTitle' && sender.tab && sender.tab.id) {
    chrome.scripting.executeScript({
      target: { tabId: sender.tab.id, allFrames: true },
      world: 'MAIN',
      func: () => {
        let chartInst = null;
        if (window.echarts) {
          for (const div of document.querySelectorAll('div')) {
            try {
              const inst = window.echarts.getInstanceByDom(div);
              if (inst) { chartInst = inst; break; }
            } catch (_) {}
          }
        }
        if (!chartInst) return { chartTitle: '' };
        try {
          const opt = chartInst.getOption();
          const titleArr = opt.title;
          let chartTitle = '';
          if (Array.isArray(titleArr) && titleArr.length > 0) {
            chartTitle = titleArr[0].text || '';
          } else if (titleArr && titleArr.text) {
            chartTitle = titleArr.text;
          }
          return { chartTitle };
        } catch (_) {
          return { chartTitle: '' };
        }
      }
    }).then((results) => {
      const r = results?.map(item => item.result).find(result => result?.chartTitle);
      sendResponse(r || { chartTitle: '' });
    }).catch((e) => {
      console.warn('[Tyarchive BG] getChartTitle failed:', e);
      sendResponse({ chartTitle: '' });
    });
    return true; // keep channel open
  }


  // ── copyToClipboard ───────────────────────────────────────────────
  if (request.action === 'copyToClipboard' && sender.tab && sender.tab.id) {
    const text = request.text || '';
    chrome.scripting.executeScript({
      target: { tabId: sender.tab.id },
      func: (clipText) => {
        return navigator.clipboard.writeText(clipText)
          .then(() => ({ ok: true }))
          .catch((e) => ({ ok: false, err: e.message }));
      },
      args: [text]
    }).then((results) => {
      const result = results && results[0] && results[0].result;
      sendResponse(result || { ok: false });
    }).catch((e) => {
      console.error('[Tyarchive BG] scripting.executeScript failed:', e);
      sendResponse({ ok: false, err: e.message });
    });
    return true; // keep channel open for async sendResponse
  }

  // ── parseExcel: inject xlsx.full.min.js into page main world, parse bytes ──
  if (request.action === 'parseExcel' && sender.tab && sender.tab.id) {
    const { byteArray, xlsxUrl } = request;

    // First inject xlsx.full.min.js into the tab's main world (if not already there),
    // then run the parsing logic and return station records.
    chrome.scripting.executeScript({
      target: { tabId: sender.tab.id },
      world: 'MAIN',
      func: (arr, xlsxSrc) => {
        // Returns a Promise; chrome.scripting resolves it automatically.
        return new Promise((resolve, reject) => {
          const doProcess = () => {
            try {
              const XLSX = window.XLSX;
              const wb   = XLSX.read(new Uint8Array(arr), { type: 'array' });
              const ws   = wb.Sheets[wb.SheetNames[0]];
              const rows = XLSX.utils.sheet_to_json(ws, { defval: '' });

              // Mirror generate_data.py: filter country == '中国', keep 4 columns
              const china = rows.filter(r => String(r['country'] || '').trim() === '中国');

              const formatId = (val) => {
                if (val === null || val === undefined) return '';
                const s = String(val).trim();
                if (s === '' || s === 'nan' || s === 'NaN') return '';
                const n = parseFloat(s);
                if (!isNaN(n) && isFinite(n)) return String(Math.round(n));
                return s;
              };

              const stations = china.map(r => {
                let usaf    = formatId(r['USAF']     ?? r['usaf']     ?? '');
                if (usaf) usaf = usaf.padStart(5, '0');
                const domesId = formatId(r['domes_id'] ?? r['Domes_id'] ?? r['domesid'] ?? '');
                const level1  = String(r['level1']   ?? r['Level1']   ?? '').trim();
                const cnName  = String(r['cn_name']  ?? r['CN_Name']  ?? r['name']     ?? '').trim();
                return { USAF: usaf, domes_id: domesId, level1, cn_name: cnName };
              }).filter(s => s.USAF || s.domes_id || s.cn_name);

              resolve(stations);
            } catch (e) {
              reject(e.message || String(e));
            }
          };

          if (window.XLSX) {
            doProcess();
          } else {
            const s = document.createElement('script');
            s.src = xlsxSrc;
            s.onload = () => { s.remove(); doProcess(); };
            s.onerror = () => reject('Failed to load xlsx.full.min.js');
            document.head.appendChild(s);
          }
        });
      },
      args: [byteArray, xlsxUrl]
    }).then((results) => {
      const stations = results && results[0] && results[0].result;
      if (Array.isArray(stations)) {
        sendResponse({ ok: true, stations });
      } else {
        sendResponse({ ok: false, error: 'No station array returned' });
      }
    }).catch((e) => {
      console.error('[Tyarchive BG] parseExcel failed:', e);
      sendResponse({ ok: false, error: e.message || String(e) });
    });
    return true;
  }

  // ── saveStationsJson: download updated stations.json to Downloads folder ───
  if (request.action === 'saveStationsJson') {
    const json    = request.json || '[]';
    const dataUrl = 'data:application/json;charset=utf-8,' + encodeURIComponent(json);
    chrome.downloads.download(
      { url: dataUrl, filename: 'stations.json', saveAs: false, conflictAction: 'overwrite' },
      (downloadId) => sendResponse({ ok: !!downloadId })
    );
    return true;
  }

  // ── fetchAvgTemp: open the configured average page and poll its result ─────
  // Opens a new tab to the URL configured in settings.json, with station/date,
  // waits for the page to load, then polls the first
  // <code class="copy-num" title="Click to copy"> element every 1.5 s until it
  // has a stable (non-transient) value, or 30 s have elapsed.
  // Returns { ok: true, avg, hourlyMax, hourlyMin, hourlyPointCount } or { ok: false, error }.
  // If the page returns "unable", the values are empty (data missing for that date).
  if (request.action === 'fetchAvgTemp') {
    const { station, date } = request;
    const includeExtrema = request.includeExtrema === true;
    if (!station || !date) {
      sendResponse({ ok: false, error: 'Missing station or date' });
      return false;
    }

    (async () => {
      let newTab;
      try {
        const settingsUrl = chrome.runtime.getURL('settings.json');
        const settingsResponse = await fetch(settingsUrl);
        if (!settingsResponse.ok) throw new Error('Unable to load settings.json');
        const settings = await settingsResponse.json();
        const baseUrl = new URL(settings.avgPageBaseUrl || 'http://localhost:1004/');
        baseUrl.searchParams.set('station', station);
        baseUrl.searchParams.set('date', date);
        const url = baseUrl.toString();

        // 1. Open the helper page in a background tab (not focused)
        newTab = await chrome.tabs.create({ url, active: false });
        const tabId = newTab.id;

        // 2. Wait for the tab's initial page load to complete (up to 10 s)
        await new Promise((resolve) => {
          const timeout = setTimeout(() => {
            chrome.tabs.onUpdated.removeListener(listener);
            resolve(); // proceed even if still "loading"
          }, 10000);

          const listener = (updatedTabId, info) => {
            if (updatedTabId === tabId && info.status === 'complete') {
              clearTimeout(timeout);
              chrome.tabs.onUpdated.removeListener(listener);
              resolve();
            }
          };
          chrome.tabs.onUpdated.addListener(listener);
        });

        // 3. Poll the DOM until the avg value is ready (up to 30 s, every 1.5 s).
        //    Transient / not-yet-computed states to skip:
        //      - element absent (null)
        //      - empty text ""
        //      - placeholder strings: "calculating", "loading", "…", "--", "..."
        const POLL_INTERVAL_MS = 1500;
        const POLL_TIMEOUT_MS  = 30000;
        // Values that mean "not ready yet — keep polling".
        // NOTE: "unable" is intentionally NOT here; it is a terminal result
        // (page finished computing but data is missing) → breaks the loop immediately.
        const TRANSIENT = new Set(['', 'calculating', 'loading', '…', '--', '...']);


        let pageData = null;
        let lastPageData = null;
        let elapsed = 0;

        while (elapsed < POLL_TIMEOUT_MS) {
          await new Promise(r => setTimeout(r, POLL_INTERVAL_MS));
          elapsed += POLL_INTERVAL_MS;

          let results;
          try {
            results = await chrome.scripting.executeScript({
              target: { tabId },
              args: [includeExtrema],
              func: (includeExtrema) => {
                // Primary target: the copy-num code element
                const avgEl = document.querySelector('code.copy-num[title="Click to copy"]');
                const avg = avgEl?.textContent.trim() || '';
                const hourlyMax = includeExtrema ? (document.querySelector('.extrema-max code.copy-num')?.textContent.trim() || '') : '';
                const hourlyMin = includeExtrema ? (document.querySelector('.extrema-min code.copy-num')?.textContent.trim() || '') : '';
                const hourlyPointCount = includeExtrema
                  ? (document.querySelector('summary .hourly-count-short, .hourly-count-short')?.textContent.trim() || '')
                  : '';
                // Fallback: if the page shows "unable" in the surrounding container
                // before populating code.copy-num, detect it early so we don't
                // keep polling unnecessarily for the full 30 s.
                const container = document.querySelector('span.e8');
                const unable = !!container && container.textContent.toLowerCase().includes('unable');
                return { avg, hourlyMax, hourlyMin, hourlyPointCount, unable };
              }
            });
          } catch (scriptErr) {
            // Tab may still be navigating after load; keep polling
            console.warn(`[Tyarchive BG] fetchAvgTemp script error at ${elapsed} ms:`, scriptErr.message);
            continue;
          }

          const val = results && results[0] && results[0].result;
          if (val) lastPageData = val;

          // The daily average may be unavailable even when hourly observations
          // exist (for example, the special station's page can show "unable"
          // above a populated Hourly Extrema section). Keep those results
          // independent and wait for the hourly fields when they were requested.
          const isReady = value => value && !TRANSIENT.has(value.toLowerCase());
          const extremaReady = !includeExtrema ||
            (isReady(val?.hourlyMax) && isReady(val?.hourlyMin) && isReady(val?.hourlyPointCount));
          const averageReady = isReady(val?.avg) || val?.unable;
          if ((averageReady && extremaReady) || (val?.unable && !includeExtrema)) {
            pageData = val;
            console.log(`[Tyarchive BG] fetchAvgTemp: got page values after ${elapsed} ms`, pageData);
            break;
          }

          console.log(`[Tyarchive BG] fetchAvgTemp: polling (${elapsed} ms) — value=${JSON.stringify(val)}`);
        }

        if (!pageData) {
          pageData = lastPageData;
          console.warn(`[Tyarchive BG] fetchAvgTemp: timed out after ${elapsed} ms; returning available values`, pageData);
        }

        // "unable" applies to the daily average only; hourly observations may
        // still be present and must be returned for special stations.
        const usable = value => value && !TRANSIENT.has(value.toLowerCase()) ? value : '';
        sendResponse({
          ok: true,
          avg: pageData?.unable ? '' : usable(pageData?.avg),
          hourlyMax: usable(pageData?.hourlyMax),
          hourlyMin: usable(pageData?.hourlyMin),
          hourlyPointCount: usable(pageData?.hourlyPointCount)
        });

      } catch (err) {
        console.error('[Tyarchive BG] fetchAvgTemp error:', err);
        sendResponse({ ok: false, error: err.message || String(err) });
      } finally {
        // Always close the helper tab when done (success or failure)
        if (newTab && newTab.id) {
          try { await chrome.tabs.remove(newTab.id); } catch (_) {}
        }
      }
    })();

    return true; // keep message channel open for async sendResponse
  }

});
