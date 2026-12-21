// Tyarchive Extractor - Content Script (no iframe, uses Shadow DOM for style isolation)
(function () {
  'use strict';

  const WRAPPER_ID = 'tyarchive-extractor-root';

  // The refreshed realtime page renders its controls and chart inside a
  // same-origin realtime.html iframe. Resolve that document for page actions.
  function getRealtimeDocument() {
    const docs = [document];
    for (const frame of document.querySelectorAll('iframe')) {
      try {
        if (frame.contentDocument) docs.push(frame.contentDocument);
      } catch (_) {}
    }
    return docs.find(doc => doc.getElementById('search') ||
      doc.querySelector('button.category-button[data-category="雨温曲线"]')) || document;
  }

  // Open the rain/temperature chart category after the realtime page and its
  // embedded app finish loading, so the station search is ready immediately.
  function autoOpenRainTempCategory() {
    const path = window.location.pathname.replace(/\/+$/, '') || '/';
    if (path !== '/realtime') return;

    let attempts = 0;
    let clickAttempts = 0;
    let lastClickAt = 0;
    const maxAttempts = 480; // allow up to two minutes for slow SPA/iframe startup
    const poller = setInterval(() => {
      attempts += 1;
      const pageDoc = getRealtimeDocument();
      if (document.readyState !== 'complete' || pageDoc.readyState !== 'complete') {
        if (attempts >= maxAttempts) {
          clearInterval(poller);
          console.warn('[Tyarchive] 雨温曲线 button was not ready before timeout');
        }
        return;
      }

      const button = pageDoc.querySelector(
        'button.rt-primary-tab.category-button[data-category="雨温曲线"]'
      ) || Array.from(pageDoc.querySelectorAll('button.category-button'))
        .find(el => (el.textContent || '').trim() === '雨温曲线');
      if (!button) {
        if (attempts >= maxAttempts) {
          clearInterval(poller);
          console.warn('[Tyarchive] 雨温曲线 button was not found before timeout');
        }
        return;
      }

      const isSelected = button.classList.contains('active') ||
        button.classList.contains('category-button-active');
      const search = pageDoc.getElementById('search');
      const searchIsVisible = !!search && (() => {
        const style = pageDoc.defaultView.getComputedStyle(search);
        const rect = search.getBoundingClientRect();
        return style.display !== 'none' && style.visibility !== 'hidden' &&
          rect.width > 0 && rect.height > 0;
      })();

      // Click at least once even when the page adds an "active" class before
      // the new view is actually mounted. Retry a few times if startup races
      // with the page's event handlers or content initialization.
      if (clickAttempts === 0 ||
          (clickAttempts < 4 && Date.now() - lastClickAt >= 1200 && !(isSelected && searchIsVisible))) {
        button.click();
        clickAttempts += 1;
        lastClickAt = Date.now();
        console.log('[Tyarchive] Automatically opened 雨温曲线 after page load');
      }

      if (clickAttempts > 0 && isSelected && searchIsVisible && Date.now() - lastClickAt >= 700) {
        clearInterval(poller);
        return;
      }

      if (attempts >= maxAttempts) {
        clearInterval(poller);
        console.warn('[Tyarchive] 雨温曲线 did not become ready after retrying');
      }
    }, 250);
  }

  // The site can navigate from /index to /realtime without a full document
  // reload. Keep watching the top-level route so that this transition starts
  // the same category selection flow as a direct visit.
  function watchRealtimeRoute() {
    const watcherKey = '__tyarchiveRealtimeRouteWatcher';
    if (document.documentElement[watcherKey]) return;
    document.documentElement[watcherKey] = true;

    const normalizePath = () => window.location.pathname.replace(/\/+$/, '') || '/';
    let lastPath = normalizePath();
    const checkRoute = () => {
      const path = normalizePath();
      if (path !== lastPath) {
        lastPath = path;
        if (path === '/realtime') {
          console.log('[Tyarchive] Realtime route detected; opening 雨温曲线');
          autoOpenRainTempCategory();
        }
      }
    };

    window.addEventListener('popstate', checkRoute);
    window.addEventListener('hashchange', checkRoute);
    setInterval(checkRoute, 300); // also catches history.pushState/replaceState
  }

  watchRealtimeRoute();
  if ((window.location.pathname.replace(/\/+$/, '') || '/') === '/realtime') {
    autoOpenRainTempCategory();
  }

  // ── Toggle if already injected ──────────────────────────────────────────────
  const existingRoot = document.getElementById(WRAPPER_ID);
  if (existingRoot) {
    const panel = existingRoot.shadowRoot.getElementById('panel');
    panel.style.display = panel.style.display === 'none' ? 'flex' : 'none';
    return;
  }

  // ── Create host element with Shadow DOM (isolates our CSS from the page) ────
  const host = document.createElement('div');
  host.id = WRAPPER_ID;
  document.documentElement.appendChild(host);                 // attach to <html>, not <body>

  const shadow = host.attachShadow({ mode: 'open' });

  // ── Styles (scoped inside shadow root) ─────────────────────────────────────
  const style = document.createElement('style');
  style.textContent = `
    *, *::before, *::after { box-sizing: border-box; margin: 0; padding: 0; }

    #panel {
      position: fixed;
      top: 0;
      left: 0;
      width: 340px;
      height: auto;
      max-height: 95vh;
      background: #0f172a;
      border: 1px solid #334155;
      border-left: none;
      border-radius: 0 12px 12px 0;
      box-shadow: 5px 10px 40px rgba(0,0,0,0.7);
      z-index: 2147483647;
      display: flex;
      flex-direction: column;
      overflow: hidden;
      font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif;
      font-size: 14px;
      color: #f8fafc;
    }

    /* ── Header ── */
    #drag-header {
      height: 42px;
      min-height: 42px;
      background: #1e293b;
      border-bottom: 1px solid #334155;
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 0 14px;
      cursor: grab;
      user-select: none;
    }
    #drag-header:active { cursor: grabbing; }
    #header-title {
      font-size: 13px;
      font-weight: 600;
      color: #cbd5e1;
      display: flex;
      align-items: center;
      gap: 8px;
    }
    #close-btn {
      background: none;
      border: none;
      color: #94a3b8;
      cursor: pointer;
      font-size: 22px;
      line-height: 1;
      width: 28px;
      height: 28px;
      border-radius: 5px;
      display: flex;
      align-items: center;
      justify-content: center;
      transition: background 0.15s;
    }
    #close-btn:hover { background: rgba(255,255,255,0.12); }

    /* ── Body ── */
    #body {
      flex: 1;
      display: flex;
      flex-direction: column;
      padding: 14px 14px 10px;
      overflow: hidden;
      background: radial-gradient(circle at top left, rgba(59,130,246,0.08), transparent 50%), #0f172a;
    }

    /* ── Search ── */
    #search-wrap {
      position: relative;
      margin-bottom: 12px;
    }
    #search-icon {
      position: absolute;
      left: 11px;
      top: 50%;
      transform: translateY(-50%);
      color: #64748b;
      pointer-events: none;
      display: flex;
      align-items: center;
    }
    #search-input {
      width: 100%;
      padding: 10px 14px 10px 36px;
      border-radius: 8px;
      border: 1px solid #334155;
      background: rgba(30,41,59,0.8);
      color: #f8fafc;
      font-size: 13px;
      outline: none;
      transition: border-color 0.2s, box-shadow 0.2s;
    }
    #search-input:focus {
      border-color: #3b82f6;
      box-shadow: 0 0 0 3px rgba(59,130,246,0.2);
    }
    #search-input::placeholder { color: #64748b; }

    /* ── Target date input + avg toggle row ── */
    #date-wrap {
      margin-top: 8px;
      border-top: 1px solid #334155;
      padding-top: 8px;
    }
    #date-label {
      display: block;
      font-size: 11px;
      font-weight: 600;
      color: #64748b;
      text-transform: uppercase;
      letter-spacing: 0.06em;
      margin-bottom: 5px;
    }
    #date-row {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 5px;
    }
    #target-date-input {
      width: auto;
      min-width: 0;
      flex: 1 1 auto;
      padding: 8px 10px;
      border-radius: 8px;
      border: 1px solid #334155;
      background: rgba(30,41,59,0.8);
      color: #f8fafc;
      font-size: 13px;
      font-family: monospace;
      letter-spacing: 0.06em;
      outline: none;
      transition: border-color 0.2s, box-shadow 0.2s;
    }
    #target-date-input:focus {
      border-color: #3b82f6;
      box-shadow: 0 0 0 3px rgba(59,130,246,0.2);
    }
    #target-date-input::placeholder { color: #64748b; }

    /* ── Average-fetch toggle buttons ── */
    .fetch-avg-toggle {
      flex-shrink: 0;
      padding: 6px 5px;
      border-radius: 8px;
      border: 1px solid #475569;
      background: rgba(51,65,85,0.4);
      color: #64748b;
      font-size: 10px;
      font-weight: 600;
      cursor: pointer;
      white-space: nowrap;
      transition: background 0.2s, border-color 0.2s, color 0.2s;
      font-family: inherit;
      letter-spacing: 0.02em;
      line-height: 1.2;
      text-align: center;
    }
    .fetch-avg-toggle:hover {
      background: rgba(71,85,105,0.55);
      border-color: #64748b;
      color: #94a3b8;
    }
    .fetch-avg-toggle.active {
      background: rgba(16,185,129,0.18);
      border-color: #10b981;
      color: #6ee7b7;
    }
    .fetch-avg-toggle.active:hover {
      background: rgba(16,185,129,0.30);
      border-color: #34d399;
      color: #a7f3d0;
    }
    #fetch-internal-avg-toggle.active {
      background: rgba(239,68,68,0.18);
      border-color: #ef4444;
      color: #fca5a5;
    }
    #fetch-internal-avg-toggle.active:hover {
      background: rgba(239,68,68,0.30);
      border-color: #f87171;
      color: #fecaca;
    }
    #direct-retrieve-section {
      margin-top: 9px;
      border-top: 1px solid #334155;
      padding-top: 9px;
    }
    #direct-actions { display: flex; gap: 6px; }
    #direct-retrieve-btn, #direct-table-btn, #direct-copy-btn {
      width: 100%;
      border: 1px solid #3b82f6;
      border-radius: 8px;
      background: #1d4ed8;
      color: #fff;
      font-family: inherit;
      font-weight: 700;
      cursor: pointer;
    }
    #direct-retrieve-btn, #direct-table-btn {
      flex: 1 1 0;
      min-width: 0;
      padding: 11px 5px;
      font-size: 12px;
    }
    #direct-copy-btn { padding: 6px 10px; font-size: 12px; }
    #direct-retrieve-btn:hover, #direct-table-btn:hover, #direct-copy-btn:hover { background: #2563eb; }
    #direct-retrieve-btn:disabled, #direct-table-btn:disabled { opacity: 0.65; cursor: wait; }
    #direct-result[hidden] { display: none; }
    #direct-result { margin-top: 8px; }
    #direct-result-text {
      margin: 0 0 6px;
      padding: 8px;
      border: 1px solid #334155;
      border-radius: 7px;
      background: #0f172a;
      color: #e2e8f0;
      font: 12px/1.6 monospace;
      white-space: pre;
      tab-size: 8;
      overflow-x: auto;
      user-select: text;
    }
    #extrema-toggle-row { margin-top: 7px; }
    #hourly-extrema-toggle {
      width: 100%;
      padding: 7px 10px;
      border-radius: 8px;
      border: 1px solid #475569;
      background: rgba(51,65,85,0.4);
      color: #94a3b8;
      font-size: 11px;
      font-weight: 600;
      cursor: pointer;
      transition: background 0.2s, border-color 0.2s, color 0.2s;
      font-family: inherit;
    }
    #hourly-extrema-toggle.active {
      background: rgba(16,185,129,0.18);
      border-color: #10b981;
      color: #6ee7b7;
    }

    /* ── Table container ── */
    #table-wrap {
      flex: 1;
      max-height: 40%;
      overflow-y: auto;
      border-radius: 8px;
      border: 1px solid #334155;
      background: #1e293b;
    }
    #table-wrap::-webkit-scrollbar { width: 7px; }
    #table-wrap::-webkit-scrollbar-track { background: #1e293b; }
    #table-wrap::-webkit-scrollbar-thumb { background: #475569; border-radius: 4px; }

    table { width: 100%; border-collapse: collapse; }
    thead {
      position: sticky;
      top: 0;
      background: rgba(15,23,42,0.97);
      z-index: 1;
    }
    th {
      padding: 10px 14px;
      font-size: 11px;
      font-weight: 600;
      text-transform: uppercase;
      letter-spacing: 0.06em;
      color: #94a3b8;
      border-bottom: 1px solid #334155;
      text-align: left;
      white-space: nowrap;
    }
    td {
      padding: 8px 14px;
      font-size: 13px;
      color: #cbd5e1;
      border-bottom: 1px solid rgba(51,65,85,0.45);
      vertical-align: middle;
    }
    .station-name {
      font-size: 13px;
      font-weight: 500;
      color: #e2e8f0;
      line-height: 1.4;
    }
    .hourly-extrema {
      margin-top: 5px;
      color: #fbbf24;
      font-size: 11px;
      line-height: 1.35;
      font-variant-numeric: tabular-nums;
    }
    .hourly-extrema-line { display: block; }
    .hourly-extrema-alert { color: #f87171; font-weight: 700; }
    .station-ids {
      display: flex;
      gap: 6px;
      margin-top: 5px;
      flex-wrap: wrap;
    }
    .btn-id {
      padding: 3px 10px;
      border-radius: 20px;
      border: 1px solid #475569;
      background: rgba(51,65,85,0.5);
      color: #94a3b8;
      font-size: 13px;
      font-weight: 500;
      cursor: pointer;
      transition: background 0.15s, border-color 0.15s, color 0.15s;
      white-space: nowrap;
      font-family: inherit;
    }
    .btn-id:hover  { background: rgba(71,85,105,0.7); border-color: #64748b; color: #cbd5e1; }
    .btn-id:active { transform: scale(0.95); }
    .btn-id.copied { background: rgba(16,185,129,0.2); border-color: #10b981; color: #10b981; }
    tbody tr:hover td { background: rgba(51,65,85,0.35); }
    tbody tr:last-child td { border-bottom: none; }

    .btn-select {
      padding: 5px 11px;
      border-radius: 6px;
      border: none;
      background: #3b82f6;
      color: #fff;
      font-size: 12px;
      font-weight: 500;
      cursor: pointer;
      transition: background 0.2s, transform 0.1s;
      white-space: nowrap;
    }
    .btn-select:hover  { background: #2563eb; }
    .btn-select:active { transform: scale(0.94); }
    .btn-copied { background: #10b981 !important; }

    .empty-row td {
      text-align: center;
      padding: 36px;
      color: #64748b;
      font-size: 13px;
    }
    .error-row td { color: #f87171; }

    /* ── Toast message ── */
    #toast {
      position: absolute;
      bottom: 40px;
      left: 50%;
      transform: translateX(-50%) translateY(12px);
      background: #7f1d1d;
      border: 1px solid #ef4444;
      color: #fca5a5;
      font-size: 12px;
      font-weight: 500;
      padding: 7px 14px;
      border-radius: 8px;
      white-space: nowrap;
      opacity: 0;
      pointer-events: none;
      transition: opacity 0.2s ease, transform 0.2s ease, background 0.15s, border-color 0.15s, color 0.15s;
      z-index: 10;
      cursor: pointer;
    }
    #toast.show {
      opacity: 1;
      transform: translateX(-50%) translateY(0);
      pointer-events: auto;
    }
    #toast.success {
      background: #052e16;
      border-color: #16a34a;
      color: #86efac;
    }
    /* date label inside success toast rendered larger */
    #toast .toast-date {
      font-size: 16px;
      font-weight: 700;
      letter-spacing: 0.02em;
    }
    /* red highlight for toast when target date has no data */
    #toast.no-data {
      background: #7f1d1d;
      border-color: #ef4444;
      color: #fca5a5;
    }
    /* red select button when target date has no data */
    .btn-select.no-data {
      background: #dc2626 !important;
      color: #fff !important;
    }
    /* amber highlight for station mismatch warning toast */
    #toast.warning {
      background: #78350f;
      border-color: #f59e0b;
      color: #fde68a;
      font-weight: 600;
    }

    /* ── Result button (replaces Select after successful retrieval) ── */
    .btn-result {
      padding: 5px 11px;
      border-radius: 6px;
      border: none;
      background: #059669;
      color: #fff;
      font-size: 11px;
      font-weight: 600;
      cursor: pointer;
      transition: background 0.2s, transform 0.1s;
      white-space: nowrap;
      font-family: monospace;
      letter-spacing: 0.04em;
    }
    .btn-result:hover  { background: #047857; }
    .btn-result:active { transform: scale(0.94); }
    .btn-result.flash  { background: #10b981 !important; }

    /* ── Station-type radio toggle ── */
    .station-type-wrap {
      display: flex;
      gap: 4px;
      margin-top: 6px;
    }
    .station-type-wrap label {
      display: flex;
      align-items: center;
      gap: 3px;
      padding: 2px 8px;
      border-radius: 20px;
      border: 1px solid #475569;
      background: rgba(51,65,85,0.4);
      color: #94a3b8;
      font-size: 11px;
      font-weight: 500;
      cursor: pointer;
      transition: background 0.15s, border-color 0.15s, color 0.15s;
      user-select: none;
    }
    .station-type-wrap input[type="radio"] { display: none; }
    .station-type-wrap label:has(input:checked) {
      background: rgba(59,130,246,0.22);
      border-color: #3b82f6;
      color: #93c5fd;
    }

    /* ── Add-station section ── */
    #add-station-section {
      margin-top: 8px;
      border-top: 1px solid #334155;
      padding-top: 8px;
    }
    #add-station-form {
      display: flex;
      flex-wrap: wrap;
      gap: 5px;
      align-items: center;
    }
    #add-name, #add-id {
      flex: 1 1 0;
      min-width: 60px;
      padding: 5px 9px;
      border-radius: 7px;
      border: 1px solid #334155;
      background: rgba(30,41,59,0.85);
      color: #f8fafc;
      font-size: 12px;
      outline: none;
      transition: border-color 0.2s;
    }
    #add-name:focus, #add-id:focus { border-color: #3b82f6; }
    #add-name::placeholder, #add-id::placeholder { color: #64748b; }
    .add-type-wrap {
      display: flex;
      gap: 4px;
    }
    .add-type-wrap label {
      display: flex;
      align-items: center;
      gap: 3px;
      padding: 3px 8px;
      border-radius: 20px;
      border: 1px solid #475569;
      background: rgba(51,65,85,0.4);
      color: #94a3b8;
      font-size: 11px;
      font-weight: 500;
      cursor: pointer;
      transition: background 0.15s, border-color 0.15s, color 0.15s;
      user-select: none;
    }
    .add-type-wrap input[type="radio"] { display: none; }
    .add-type-wrap label:has(input:checked) {
      background: rgba(59,130,246,0.22);
      border-color: #3b82f6;
      color: #93c5fd;
    }
    #add-btn {
      padding: 5px 11px;
      border-radius: 7px;
      border: none;
      background: #3b82f6;
      color: #fff;
      font-size: 15px;
      font-weight: 700;
      cursor: pointer;
      line-height: 1;
      transition: background 0.2s;
    }
    #add-btn:hover { background: #2563eb; }

    /* ── Manual station badge + delete ── */
    .manual-badge {
      display: inline-block;
      padding: 1px 6px;
      border-radius: 10px;
      background: rgba(20,184,166,0.2);
      border: 1px solid #14b8a6;
      color: #2dd4bf;
      font-size: 10px;
      font-weight: 600;
      margin-left: 6px;
      vertical-align: middle;
    }
    .btn-delete-manual {
      background: none;
      border: none;
      color: #64748b;
      font-size: 14px;
      cursor: pointer;
      padding: 0 4px;
      line-height: 1;
      transition: color 0.15s;
    }
    .btn-delete-manual:hover { color: #f87171; }

    /* ── Status bar ── */
    #body { position: relative; }
    #status-bar {
      margin-top: 8px;
      font-size: 11px;
      color: #64748b;
      text-align: right;
    }

    /* ── Update button ── */
    #update-section {
      margin-top: 8px;
      border-top: 1px solid #334155;
      padding-top: 8px;
    }
    #update-btn {
      width: 100%;
      padding: 7px 14px;
      border-radius: 8px;
      border: 1px solid #6d28d9;
      background: rgba(109,40,217,0.12);
      color: #a78bfa;
      font-size: 12px;
      font-weight: 600;
      cursor: pointer;
      transition: background 0.2s, border-color 0.2s, color 0.2s;
      display: flex;
      align-items: center;
      justify-content: center;
      gap: 6px;
      font-family: inherit;
      letter-spacing: 0.02em;
    }
    #update-btn:hover:not(:disabled) {
      background: rgba(109,40,217,0.28);
      border-color: #7c3aed;
      color: #c4b5fd;
    }
    #update-btn:disabled { opacity: 0.55; cursor: not-allowed; }
    #update-btn.updating {
      background: rgba(59,130,246,0.12);
      border-color: #3b82f6;
      color: #93c5fd;
    }
    #update-btn.success {
      background: rgba(16,185,129,0.15);
      border-color: #10b981;
      color: #6ee7b7;
    }
    #update-btn.fail {
      background: rgba(239,68,68,0.12);
      border-color: #ef4444;
      color: #fca5a5;
    }
  `;
  shadow.appendChild(style);

  // ── Panel HTML ──────────────────────────────────────────────────────────────
  const panel = document.createElement('div');
  panel.id = 'panel';
  panel.innerHTML = `
    <div id="drag-header">
      <span id="header-title">
        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <circle cx="9" cy="5" r="1"/><circle cx="9" cy="12" r="1"/><circle cx="9" cy="19" r="1"/>
          <circle cx="15" cy="5" r="1"/><circle cx="15" cy="12" r="1"/><circle cx="15" cy="19" r="1"/>
        </svg>
        Tyarchive Extractor
      </span>
      <button id="close-btn" title="Close">&#x00D7;</button>
    </div>
    <div id="body">
      <div id="search-wrap">
        <span id="search-icon">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/>
          </svg>
        </span>
        <input id="search-input" type="text" placeholder="Search by name, province, USAF or Domes ID…" autocomplete="off" />
      </div>
      <div id="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Station</th>
              <th>Action</th>
            </tr>
          </thead>
          <tbody id="stations-body">
            <tr class="empty-row"><td colspan="5">Loading station data…</td></tr>
          </tbody>
        </table>
      </div>
      <div id="status-bar">Loading…</div>
      <div id="add-station-section">
        <div id="add-station-form">
          <input id="add-name" type="text" placeholder="名称（可选）" autocomplete="off" />
          <input id="add-id"   type="text" placeholder="站号" autocomplete="off" />
          <div class="add-type-wrap">
            <label><input type="radio" name="add-type" value="basic" checked> 国家站</label>
            <label><input type="radio" name="add-type" value="auto"> 自动站</label>
          </div>
          <button id="add-btn" title="添加站点">＋</button>
        </div>
      </div>
      <div id="update-section">
        <input type="file" id="excel-file-input" accept=".xlsx,.xls" style="display:none" />
        <button id="update-btn" title="从 Excel 更新站点列表（stations.json）">🔄 更新站点列表</button>
      </div>
      <div id="date-wrap">
        <label id="date-label" for="target-date-input">目标日期</label>
        <div id="date-row">
          <input id="target-date-input" type="text" placeholder="MM-DD" autocomplete="off" />
          <button id="fetch-internal-avg-toggle" class="fetch-avg-toggle" aria-pressed="false" title="使用当前实时图表数据视图中的平均气温">获取页内均温<br>关</button>
          <button id="fetch-external-avg-toggle" class="fetch-avg-toggle active" aria-pressed="true" title="从均温辅助页获取日均温（可能等待最长 30 秒）">获取页外均温<br>开</button>
        </div>
        <div id="extrema-toggle-row">
          <button id="hourly-extrema-toggle" class="active" aria-pressed="true">仅针对特殊站做极值检查</button>
        </div>
      </div>
      <div id="direct-retrieve-section">
        <div id="direct-actions">
          <button id="direct-retrieve-btn" type="button" title="获取当前站点数据，均温仅从页内获取">Directly Retrieve</button>
          <button id="direct-table-btn" type="button" title="复制当前站点全部日期的日期、最低、最高和平均气温">Copy Full Table</button>
        </div>
        <div id="direct-result" hidden>
          <pre id="direct-result-text" aria-live="polite"></pre>
          <button id="direct-copy-btn" type="button">Copy result</button>
        </div>
      </div>
      <div id="toast"></div>
    </div>
  `;
  shadow.appendChild(panel);

  // ── References ──────────────────────────────────────────────────────────────
  const dragHeader = shadow.getElementById('drag-header');
  const closeBtn = shadow.getElementById('close-btn');
  const searchInput = shadow.getElementById('search-input');
  const stationsBody = shadow.getElementById('stations-body');
  const statusBar = shadow.getElementById('status-bar');
  const toast = shadow.getElementById('toast');
  const targetDateInput = shadow.getElementById('target-date-input');
  const fetchInternalAvgToggle = shadow.getElementById('fetch-internal-avg-toggle');
  const fetchExternalAvgToggle = shadow.getElementById('fetch-external-avg-toggle');
  const hourlyExtremaToggle = shadow.getElementById('hourly-extrema-toggle');
  const directRetrieveBtn = shadow.getElementById('direct-retrieve-btn');
  const directTableBtn = shadow.getElementById('direct-table-btn');
  const directResult = shadow.getElementById('direct-result');
  const directResultText = shadow.getElementById('direct-result-text');
  const directCopyBtn = shadow.getElementById('direct-copy-btn');

  // ── Average-source toggles: external defaults ON; both may be OFF ──────────
  let fetchInternalAvgEnabled = false;
  let fetchExternalAvgEnabled = true;
  const renderAvgToggles = () => {
    fetchInternalAvgToggle.classList.toggle('active', fetchInternalAvgEnabled);
    fetchInternalAvgToggle.setAttribute('aria-pressed', String(fetchInternalAvgEnabled));
    fetchInternalAvgToggle.innerHTML = `获取页内均温<br>${fetchInternalAvgEnabled ? '开' : '关'}`;
    fetchExternalAvgToggle.classList.toggle('active', fetchExternalAvgEnabled);
    fetchExternalAvgToggle.setAttribute('aria-pressed', String(fetchExternalAvgEnabled));
    fetchExternalAvgToggle.innerHTML = `获取页外均温<br>${fetchExternalAvgEnabled ? '开' : '关'}`;
  };
  fetchInternalAvgToggle.addEventListener('click', () => {
    fetchInternalAvgEnabled = !fetchInternalAvgEnabled;
    if (fetchInternalAvgEnabled) fetchExternalAvgEnabled = false;
    renderAvgToggles();
  });
  fetchExternalAvgToggle.addEventListener('click', () => {
    fetchExternalAvgEnabled = !fetchExternalAvgEnabled;
    if (fetchExternalAvgEnabled) fetchInternalAvgEnabled = false;
    renderAvgToggles();
  });

  let specialStationsOnly = true;
  hourlyExtremaToggle.addEventListener('click', () => {
    specialStationsOnly = !specialStationsOnly;
    hourlyExtremaToggle.classList.toggle('active', specialStationsOnly);
    hourlyExtremaToggle.setAttribute('aria-pressed', String(specialStationsOnly));
  });

  let specialStations = [];
  const specialStationsReady = fetch(chrome.runtime.getURL('settings.json'))
    .then(response => response.ok ? response.json() : Promise.reject(new Error('settings.json unavailable')))
    .then(settings => {
      specialStations = Array.isArray(settings['special stations']) ? settings['special stations'] : [];
    })
    .catch(error => console.warn('[Tyarchive] Unable to load special station settings:', error.message));

  // ── Set default target date to today in MM-DD format ────────────────────────
  (() => {
    const now = new Date();
    const mm = String(now.getMonth() + 1).padStart(2, '0');
    const dd = String(now.getDate()).padStart(2, '0');
    targetDateInput.value = `${mm}-${dd}`;
  })();

  let allStations = [];
  let toastTimer = null;
  let activeSelectBtn = null;   // btn-select that most recently triggered a search
  // Per-operation ID: incremented each time a Select button is clicked.
  // showTextDataView captures the ID at entry and discards stale results if it changed.
  let operationCounter = 0;
  let activeOpId = 0;   // 0 means no operation in flight
  let directNativeViewPending = false;
  // Persists retrieved results across renderTable re-renders.
  // Key: `${usaf}|${domesId}`, Value: { clipText, minLabel, maxLabel }
  const resultMap = new Map();
  // Persists user's manual station-type radio overrides across re-renders.
  // Key: same as resultMap (`${usaf}|${domesId}`), Value: 'basic' | 'auto'
  const typeOverrideMap = new Map();
  // Stations added manually by the user (not from stations.json)
  let manualStations = [];

  // ── Toast helper ─────────────────────────────────────────────────────────────
  // type: 'error' (default, red) | 'success' (green) | 'warning' (amber)
  // When type === 'success' the msg may contain a <span class="toast-date"> node;
  // pass an Element or an HTML string for msg in that case.
  // duration: optional duration in ms. If 0 or false, toast stays indefinitely until clicked/replaced.
  function showToast(msg, type = 'error', duration = null) {
    if (msg instanceof Node) {
      toast.innerHTML = '';
      toast.appendChild(msg);
    } else {
      toast.innerHTML = msg;   // allow inline HTML for date span
    }
    toast.classList.remove('success', 'warning');
    if (type === 'success') toast.classList.add('success');
    if (type === 'warning') toast.classList.add('warning');
    toast.classList.add('show');
    clearTimeout(toastTimer);

    let dur = duration;
    if (dur === null || dur === undefined) {
      dur = type === 'success' ? 5500 : type === 'warning' ? 6000 : 2500;
    }

    if (dur && dur > 0 && isFinite(dur)) {
      toastTimer = setTimeout(() => {
        toast.classList.remove('show', 'success', 'warning');
      }, dur);
    }
  }

  // Click on toast to dismiss manually
  toast.addEventListener('click', () => {
    toast.classList.remove('show', 'success', 'warning');
    clearTimeout(toastTimer);
  });

  // ── Custom data-view overlay styles (injected into shadow root once) ────────
  const dataViewStyle = document.createElement('style');
  dataViewStyle.textContent = `
    #dv-overlay {
      position: fixed;
      inset: 0;
      background: rgba(0,0,0,0.55);
      z-index: 2147483646;
      display: flex;
      align-items: center;
      justify-content: center;
      animation: dv-fade-in 0.18s ease;
    }
    @keyframes dv-fade-in { from { opacity:0; } to { opacity:1; } }

    #dv-box {
      background: #0f172a;
      border: 1px solid #334155;
      border-radius: 14px;
      box-shadow: 0 24px 80px rgba(0,0,0,0.7);
      width: min(92vw, 760px);
      max-height: 80vh;
      display: flex;
      flex-direction: column;
      overflow: hidden;
      font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif;
      color: #f8fafc;
    }
    #dv-header {
      padding: 14px 18px;
      background: #1e293b;
      border-bottom: 1px solid #334155;
      display: flex;
      align-items: center;
      justify-content: space-between;
      font-weight: 600;
      font-size: 14px;
      color: #cbd5e1;
      flex-shrink: 0;
    }
    #dv-close {
      background: none;
      border: none;
      color: #94a3b8;
      font-size: 22px;
      line-height: 1;
      cursor: pointer;
      width: 28px;
      height: 28px;
      border-radius: 6px;
      display: flex;
      align-items: center;
      justify-content: center;
      transition: background 0.15s;
    }
    #dv-close:hover { background: rgba(255,255,255,0.12); }
    #dv-copy {
      background: #3b82f6;
      border: none;
      color: #fff;
      font-size: 12px;
      font-weight: 500;
      padding: 6px 14px;
      border-radius: 7px;
      cursor: pointer;
      margin-right: 10px;
      transition: background 0.2s;
    }
    #dv-copy:hover { background: #2563eb; }
    #dv-copy.copied { background: #10b981; }
    #dv-body {
      overflow-y: auto;
      padding: 14px 18px 18px;
      flex: 1;
    }
    #dv-body::-webkit-scrollbar { width: 7px; }
    #dv-body::-webkit-scrollbar-track { background: #0f172a; }
    #dv-body::-webkit-scrollbar-thumb { background: #475569; border-radius: 4px; }
    .dv-section { margin-bottom: 22px; }
    .dv-series-name {
      font-size: 12px;
      font-weight: 600;
      color: #7dd3fc;
      text-transform: uppercase;
      letter-spacing: 0.06em;
      margin-bottom: 8px;
      padding-bottom: 6px;
      border-bottom: 1px solid #1e293b;
    }
    .dv-table {
      width: 100%;
      border-collapse: collapse;
      font-size: 12.5px;
    }
    .dv-table th {
      padding: 7px 12px;
      text-align: left;
      font-size: 11px;
      font-weight: 600;
      color: #94a3b8;
      background: rgba(30,41,59,0.8);
      border-bottom: 1px solid #334155;
      white-space: nowrap;
    }
    .dv-table td {
      padding: 6px 12px;
      color: #cbd5e1;
      border-bottom: 1px solid rgba(51,65,85,0.35);
      white-space: nowrap;
    }
    .dv-table tbody tr:hover td { background: rgba(51,65,85,0.3); }
    .dv-table tbody tr:last-child td { border-bottom: none; }
    .dv-empty { color: #64748b; font-size: 13px; padding: 24px 0; text-align: center; }
  `;
  shadow.appendChild(dataViewStyle);

  // ── showCustomDataView: extract ECharts data and show our own overlay ────────
  function showCustomDataView(chart) {
    const opt = chart.getOption();
    const xAxis = opt.xAxis && opt.xAxis[0];
    const series = opt.series || [];

    // x-axis categories / data
    const xData = (xAxis && (xAxis.data || [])) || [];

    // Remove existing overlay if any
    const existing = shadow.getElementById('dv-overlay');
    if (existing) existing.remove();

    const overlay = document.createElement('div');
    overlay.id = 'dv-overlay';

    // Build table HTML per series
    let tablesHtml = '';
    const hasX = xData.length > 0;

    series.forEach((s, si) => {
      const sName = s.name || `Series ${si + 1}`;
      const sData = s.data || [];
      if (!sData.length) return;

      // Detect if values are plain scalars or [x,y] pairs
      const sample = sData[0];
      const isPairs = Array.isArray(sample);

      let rows = '';
      if (hasX && !isPairs) {
        sData.forEach((val, i) => {
          const xLabel = xData[i] !== undefined ? xData[i] : i;
          const v = val === null || val === undefined ? '-' : val;
          rows += `<tr><td>${xLabel}</td><td>${v}</td></tr>`;
        });
        tablesHtml += `
          <div class="dv-section">
            <div class="dv-series-name">${sName}</div>
            <table class="dv-table">
              <thead><tr><th>时间 / 类别</th><th>数值</th></tr></thead>
              <tbody>${rows}</tbody>
            </table>
          </div>`;
      } else if (isPairs) {
        sData.forEach(pair => {
          const x = pair[0] !== undefined ? pair[0] : '-';
          const y = pair[1] !== undefined ? pair[1] : '-';
          rows += `<tr><td>${x}</td><td>${y}</td></tr>`;
        });
        tablesHtml += `
          <div class="dv-section">
            <div class="dv-series-name">${sName}</div>
            <table class="dv-table">
              <thead><tr><th>X</th><th>Y</th></tr></thead>
              <tbody>${rows}</tbody>
            </table>
          </div>`;
      } else {
        sData.forEach((val, i) => {
          const v = val === null || val === undefined ? '-' : val;
          rows += `<tr><td>${i}</td><td>${v}</td></tr>`;
        });
        tablesHtml += `
          <div class="dv-section">
            <div class="dv-series-name">${sName}</div>
            <table class="dv-table">
              <thead><tr><th>#</th><th>数值</th></tr></thead>
              <tbody>${rows}</tbody>
            </table>
          </div>`;
      }
    });

    if (!tablesHtml) tablesHtml = '<div class="dv-empty">暂无可提取的数据</div>';

    overlay.innerHTML = `
      <div id="dv-box">
        <div id="dv-header">
          <span>📊 数据视图</span>
          <div style="display:flex;align-items:center;">
            <button id="dv-copy">复制数据</button>
            <button id="dv-close">&#x00D7;</button>
          </div>
        </div>
        <div id="dv-body">${tablesHtml}</div>
      </div>
    `;
    shadow.appendChild(overlay);

    // Close on backdrop click or close button
    overlay.addEventListener('click', e => { if (e.target === overlay) overlay.remove(); });
    shadow.getElementById('dv-close').addEventListener('click', () => overlay.remove());

    // Copy-to-clipboard: build TSV
    shadow.getElementById('dv-copy').addEventListener('click', async function () {
      let tsv = '';
      series.forEach(s => {
        const sName = s.name || '';
        const sData = s.data || [];
        if (!sData.length) return;
        tsv += `# ${sName}\n`;
        const isPairs = Array.isArray(sData[0]);
        if (hasX && !isPairs) {
          sData.forEach((val, i) => {
            tsv += `${xData[i] !== undefined ? xData[i] : i}\t${val ?? ''}\n`;
          });
        } else if (isPairs) {
          sData.forEach(p => { tsv += `${p[0] ?? ''}\t${p[1] ?? ''}\n`; });
        } else {
          sData.forEach((val, i) => { tsv += `${i}\t${val ?? ''}\n`; });
        }
        tsv += '\n';
      });
      try { await navigator.clipboard.writeText(tsv); } catch (_) {
        const ta = document.createElement('textarea');
        ta.value = tsv;
        ta.style.cssText = 'position:fixed;opacity:0';
        document.body.appendChild(ta);
        ta.select();
        document.execCommand('copy');
        ta.remove();
      }
      this.textContent = '✓ 已复制';
      this.classList.add('copied');
      setTimeout(() => { this.textContent = '复制数据'; this.classList.remove('copied'); }, 1500);
    });

    console.log('[Tyarchive] Custom 数据视图 overlay shown');
  }

  function clickChartDataViewControl(canvas, pageWindow) {
    const target = canvas.parentElement;
    const rect = canvas.getBoundingClientRect();
    if (!target || rect.width < 200 || rect.height < 40) return;
    // The daily chart currently places 数据视图 first in its canvas toolbox.
    const options = {
      view: pageWindow, clientX: rect.right - 136, clientY: rect.top + 15,
      bubbles: true, cancelable: true, button: 0
    };
    const pointer = type => {
      if (!pageWindow.PointerEvent) return;
      target.dispatchEvent(new pageWindow.PointerEvent(type, {
        ...options, pointerId: 1, pointerType: 'mouse', isPrimary: true,
        buttons: type === 'pointerdown' ? 1 : 0
      }));
    };
    const mouse = type => target.dispatchEvent(new pageWindow.MouseEvent(type, {
      ...options, buttons: type === 'mousedown' ? 1 : 0
    }));
    pointer('pointermove');
    mouse('mousemove');
    pointer('pointerdown');
    mouse('mousedown');
    pointer('pointerup');
    mouse('mouseup');
    mouse('click');
  }

  // ── triggerDataView: open ECharts 数据视图 after chart renders ───────────────
  function triggerDataView({ nativeOnly = false, shouldContinue = () => true } = {}) {
    const pageDoc = getRealtimeDocument();
    const pageWindow = pageDoc.defaultView || window;
    let waited = 0;
    const INTERVAL = 300;
    const MAX_WAIT = 12000;  // chart may take several seconds to load data

    const poller = setInterval(() => {
      waited += INTERVAL;
      if (!shouldContinue()) {
        clearInterval(poller);
        return;
      }

      const canvas = pageDoc.querySelector('#chart canvas[data-zr-dom-id]') ||
        pageDoc.querySelector('canvas[data-zr-dom-id]');
      if (!canvas) {
        if (waited >= MAX_WAIT) { clearInterval(poller); console.warn('[Tyarchive] Chart canvas never appeared'); }
        return;
      }

      // Give the chart a bit more time to finish rendering data after canvas appears
      if (waited < 800) return;

      clearInterval(poller);
      console.log('[Tyarchive] Chart canvas found, attempting 数据视图…');

      // ── Strategy 0: Find the new HTML DOM "数据视图" button ─────────────────
      // The website was updated and now renders toolbox icons as custom HTML
      // elements above the chart rather than inside the ECharts canvas toolbox.
      const tryHTMLDataViewButton = () => {
        // 0a: search by title / aria-label / tooltip attribute
        const attrSelectors = [
          '[title*="数据视图"]',
          '[aria-label*="数据视图"]',
          '[data-title*="数据视图"]',
          '[tooltip*="数据视图"]',
          '[alt*="数据视图"]',
        ];
        for (const sel of attrSelectors) {
          const el = pageDoc.querySelector(sel);
          if (el) {
            el.click();
            console.log(`[Tyarchive] 数据视图 clicked via HTML attribute selector: ${sel}`);
            return true;
          }
        }

        // 0b: search by visible text content "数据视图" in small icon containers
        const allClickables = pageDoc.querySelectorAll(
          'button, [role="button"], [onclick], a, li, span, div'
        );
        for (const el of allClickables) {
          // Only look at elements whose direct or shallow text includes 数据视图
          const txt = el.textContent?.trim();
          if (txt && txt.includes('数据视图') && txt.length < 30) {
            el.click();
            console.log('[Tyarchive] 数据视图 clicked via text content match:', txt);
            return true;
          }
        }

        // 0c: ECharts renders toolbox icons as SVG <path> elements inside a
        // container that has a "title" child with text "数据视图".
        // Walk all SVG <title> elements to find the data-view icon group.
        const svgTitles = pageDoc.querySelectorAll('svg title, svg text, svg tspan');
        for (const t of svgTitles) {
          if ((t.textContent || '').includes('数据视图')) {
            // click the closest parent SVG or <g> element
            const clickTarget = t.closest('g') || t.closest('svg') || t.parentElement;
            if (clickTarget) {
              clickTarget.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));
              console.log('[Tyarchive] 数据视图 clicked via SVG title search');
              return true;
            }
          }
        }

        // 0d: Look for ECharts toolbox container elements that are rendered as
        // HTML (not canvas) — newer ECharts versions (≥5.4) support HTML toolbox.
        // The container usually has class names like "ec-extension-*" or
        // a data attribute "ec-toolbox".
        const toolboxSelectors = [
          '.ec-extension-data-zoom',
          '[class*="toolbox"]',
          '[class*="dataview"]',
          '[class*="data-view"]',
          '.chart-toolbox',
          '.chart-toolbar',
          '.rt-toolbox',
          '.rt-chart-toolbar',
        ];
        for (const sel of toolboxSelectors) {
          const container = pageDoc.querySelector(sel);
          if (container) {
            // Try to find the first icon inside that might be data-view
            const icons = container.querySelectorAll('button, [role="button"], svg, i, span');
            for (const icon of icons) {
              const iconTitle = icon.getAttribute('title') || icon.getAttribute('aria-label') || icon.textContent?.trim();
              if (iconTitle && iconTitle.includes('数据视图')) {
                icon.click();
                console.log('[Tyarchive] 数据视图 clicked via toolbox container child:', sel);
                return true;
              }
            }
          }
        }

        return false;
      };

      if (nativeOnly) {
        const htmlControl = Array.from(pageDoc.querySelectorAll(
          'button, [role="button"], [title*="数据视图"], [aria-label*="数据视图"], [data-title*="数据视图"]'
        )).find(element => {
          const rect = element.getBoundingClientRect();
          return rect.width > 0 && rect.height > 0 && (
            ['title', 'aria-label', 'data-title'].some(attr => (element.getAttribute(attr) || '').includes('数据视图')) ||
            (element.textContent || '').trim() === '数据视图'
          );
        });
        if (htmlControl) htmlControl.click();
        else clickChartDataViewControl(canvas, pageWindow);
        return;
      }

      if (tryHTMLDataViewButton()) return;

      // ── Strategy 1: Extract chart data directly in page's MAIN world ────────
      // Content scripts can't access window.echarts (isolated context). The
      // background injects into world:'MAIN', finds the ECharts instance, and
      // extracts series data via getOption() — returning TSV text that
      // showTextDataView() can consume directly.  No icon click needed.
      console.log('[Tyarchive] Extracting chart data via background MAIN world…');
      chrome.runtime.sendMessage({ action: 'triggerDataViewMain' }, (resp) => {
        if (resp && resp.ok && resp.data) {
          console.log('[Tyarchive] Direct data extraction succeeded, feeding to showTextDataView');
          showTextDataView(resp.data, resp.chartTitle || '', pageDoc, resp.seriesNames || []);
        } else {
          console.warn('[Tyarchive] MAIN-world extraction failed:', resp && resp.error);
          // Last resort: try canvas fallback (ZRender / MouseEvent spray)
          tryCanvasFallback();
        }
      });

      function tryCanvasFallback() {
        const zrEl = canvas.parentElement; // ZRender attaches its listeners HERE
        const rect  = canvas.getBoundingClientRect();

        // ── Strategy 2: ZRender handler.dispatch() ────────────────────────────
        // zrX/zrY are CSS-pixel offsets from the container top-left.
        const tryZRender = () => {
          try {
            const zr = zrEl.__zr || zrEl.zrender || zrEl._zr;
            if (zr && zr.handler) {
              const yPositions = [8, 12, 15, 18, 22, 26];
              const xPositions = [
                rect.width - 10, rect.width - 18, rect.width - 26,
                rect.width - 33, rect.width - 41, rect.width - 49,
                rect.width - 56, rect.width - 64, rect.width - 72,
                rect.width - 79, rect.width - 87, rect.width - 95,
              ];
              for (const zrY of yPositions) {
                for (const zrX of xPositions) {
                  try {
                    zr.handler.dispatch('mousemove', { zrX, zrY, type: 'mousemove', target: null });
                    zr.handler.dispatch('mousedown', { zrX, zrY, type: 'mousedown', target: null });
                    zr.handler.dispatch('mouseup',   { zrX, zrY, type: 'mouseup',   target: null });
                    zr.handler.dispatch('click',     { zrX, zrY, type: 'click',     target: null });
                  } catch (_) {}
                }
              }
              console.log('[Tyarchive] 数据视图 attempted via ZRender handler.dispatch()');
              return true;
            }
          } catch (e) { console.warn('[Tyarchive] ZRender dispatch error:', e); }
          return false;
        };

        if (tryZRender()) return;

        // ── Strategy 3: MouseEvent spray on ZRender container (NOT canvas) ───
        // ZRender ignores events dispatched directly on the <canvas> element.
        const yOffsets = [8, 12, 15, 18, 22, 26];
        const xOffsets = [10, 18, 26, 33, 41, 49, 56, 64, 72, 79, 87, 95];
        yOffsets.forEach(yOff => {
          xOffsets.forEach(xOff => {
            const evOpts = {
              clientX: rect.right - xOff,
              clientY: rect.top   + yOff,
              bubbles: true, cancelable: true
            };
            zrEl.dispatchEvent(new pageWindow.MouseEvent('mousemove', evOpts));
            zrEl.dispatchEvent(new pageWindow.MouseEvent('mousedown', evOpts));
            zrEl.dispatchEvent(new pageWindow.MouseEvent('mouseup',   evOpts));
            zrEl.dispatchEvent(new pageWindow.MouseEvent('click',     evOpts));
          });
        });
        console.log('[Tyarchive] 数据视图 attempted via zrContainer MouseEvent spray');
      }
    }, INTERVAL);
    return () => clearInterval(poller);
  }

  // ── watchNativeDataView: intercept ECharts native data-view textarea ─────────
  // ECharts sets textarea content via element.value (DOM property), NOT as an
  // HTML attribute — so the raw HTML always shows an empty textarea.
  // We observe DOM mutations, detect the textarea, read .value after a tick,
  // then hide the native panel and show our own styled overlay instead.
  function watchNativeDataView() {
    const pageDoc = getRealtimeDocument();
    const pageWindow = pageDoc.defaultView || window;
    const observer = new MutationObserver(mutations => {
      // Direct retrieval reads its own temporary data view without changing a
      // station-list result or copying the table automatically.
      if (directNativeViewPending) return;
      for (const mutation of mutations) {
        for (const node of mutation.addedNodes) {
          if (node.nodeType !== 1) continue;

          // ── NEW: detect the updated rt-data-view-table (website changed from textarea to table) ──
          const tbl = (node.classList && node.classList.contains('rt-data-view-table')) ? node
            : node.querySelector?.('table.rt-data-view-table');
          if (tbl) {
            setTimeout(() => {
              console.log('[Tyarchive] Native 数据视图 TABLE detected (rt-data-view-table)');

              // Hide the native ECharts data-view container
              let nativeContainer = tbl.parentElement;
              while (nativeContainer &&
                nativeContainer !== pageDoc.body &&
                nativeContainer !== pageDoc.documentElement) {
                const cs = pageWindow.getComputedStyle(nativeContainer);
                if (cs.position === 'absolute' && nativeContainer.style.zIndex) {
                  nativeContainer.style.display = 'none';
                  break;
                }
                nativeContainer = nativeContainer.parentElement;
              }

              // Convert table rows to the same tab-separated text that showTextDataView expects.
              // Table columns (0-indexed): 0=日期, 1=日降水量, 2=累计曲线, 3=9120气候值(降水),
              //   4=平均气温, 5=最高气温, 6=最低气温, 7=5日滑动均温, …
              // showTextDataView reads: cols[5]=max, cols[6]=min — matches exactly.
              const rows = Array.from(tbl.querySelectorAll('tbody tr'));
              if (!rows.length) {
                console.warn('[Tyarchive] rt-data-view-table has no body rows');
                return;
              }
              const tsvLines = rows.map(tr => {
                const cells = Array.from(tr.querySelectorAll('td'));
                return cells.map(td => (td.textContent || '').trim()).join('\t');
              });
              const syntheticText = tsvLines.join('\n');
              console.log('[Tyarchive] Converted table to TSV, rows:', rows.length);
              // Fetch chart title separately for native data-view path
              fetchChartTitle().then(title => showTextDataView(syntheticText, title, pageDoc));
            }, 60);

            return; // handled
          }

          // ── ORIGINAL: detect legacy ECharts textarea data-view ──
          const ta = (node.tagName === 'TEXTAREA') ? node
            : node.querySelector?.('textarea');
          if (!ta) continue;

          // ECharts data-view textareas have inline monospace font style
          const style = ta.getAttribute('style') || '';
          if (!style.includes('monospace') && !style.includes('font-family')) continue;

          // Use a short delay — ECharts sets .value slightly after DOM insertion
          setTimeout(() => {
            const text = ta.value;
            if (!text) return; // not a data-view textarea (empty)

            console.log('[Tyarchive] Native 数据视图 textarea detected, value length:', text.length);

            // Hide the native ECharts data-view container so it doesn't show
            // The textarea is usually nested inside a div added by ECharts
            let nativeContainer = ta.parentElement;
            // Walk up to find the outermost injected container (usually 2–3 levels)
            while (nativeContainer &&
              nativeContainer !== pageDoc.body &&
              nativeContainer !== pageDoc.documentElement) {
              const cs = pageWindow.getComputedStyle(nativeContainer);
              // ECharts data-view uses a full-cover absolutely-positioned div
              if (cs.position === 'absolute' && nativeContainer.style.zIndex) {
                nativeContainer.style.display = 'none';
                break;
              }
              nativeContainer = nativeContainer.parentElement;
            }

            // Parse the raw text and show in our custom overlay
            // Fetch chart title separately for native data-view path
            fetchChartTitle().then(title => showTextDataView(text, title, pageDoc));
          }, 60);

          return; // handle only the first matching textarea per mutation batch
        }
      }
    });

    observer.observe(pageDoc.body, { childList: true, subtree: true });
    console.log('[Tyarchive] MutationObserver watching for native 数据视图 textarea/table');
    return observer; // caller can disconnect() if needed
  }

  // ── fetchChartTitle: extract ECharts chart title via background MAIN world ─────
  // Used by native data-view paths (table/textarea) where the title isn't
  // available from the direct extraction response.
  function fetchChartTitle() {
    return new Promise((resolve) => {
      chrome.runtime.sendMessage({ action: 'getChartTitle' }, (resp) => {
        if (chrome.runtime.lastError) {
          console.warn('[Tyarchive] fetchChartTitle error:', chrome.runtime.lastError.message);
          resolve('');
          return;
        }
        resolve((resp && resp.chartTitle) || '');
      });
    });
  }

  function cleanTemperatureCell(value) {
    const text = String(value ?? '').trim();
    return text === 'NaN' || text === '-' ? '' : text;
  }

  function getTemperatureColumns(seriesNames = [], requireNamed = false) {
    const names = seriesNames.map(name => String(name || '').replace(/\s/g, '').replace(/[（(].*$/, ''));
    const avgIndex = names.findIndex(name => /^(日)?(平均气温|平均温度|均温)$/.test(name));
    const maxIndex = names.findIndex(name => /^(日)?(最高气温|最高温度|最高温)$/.test(name));
    const minIndex = names.findIndex(name => /^(日)?(最低气温|最低温度|最低温)$/.test(name));
    if (avgIndex >= 0 && maxIndex >= 0 && minIndex >= 0) {
      return { avg: avgIndex + 1, max: maxIndex + 1, min: minIndex + 1 };
    }
    // Legacy data views have a fixed column order and may omit series names.
    if (requireNamed && names.some(Boolean)) return null;
    return { avg: 4, max: 5, min: 6 };
  }

  function formatChartDate(value, defaultYear) {
    const text = String(value ?? '').trim();
    const full = text.match(/^(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})日?$/);
    const short = full ? null : text.match(/^(\d{1,2})(?:月|[-/])(\d{1,2})日?$/);
    if (!full && !short) return '';
    const year = Number(full ? full[1] : defaultYear);
    const month = Number(full ? full[2] : short[1]);
    const day = Number(full ? full[3] : short[2]);
    const date = new Date(Date.UTC(year, month - 1, day));
    if (date.getUTCFullYear() !== year || date.getUTCMonth() !== month - 1 || date.getUTCDate() !== day) return '';
    return `${year}-${String(month).padStart(2, '0')}-${String(day).padStart(2, '0')}`;
  }

  function buildFullTableText(chart, defaultYear) {
    const columns = getTemperatureColumns(chart.seriesNames || [], true);
    if (!columns) return null;
    const lastColumn = Math.max(columns.min, columns.max, columns.avg);
    const lines = [];
    for (const line of String(chart.data || '').split(/\r?\n/)) {
      const cells = line.split('\t');
      const date = formatChartDate(cells[0], defaultYear);
      if (!date || cells.length <= lastColumn) continue;
      const temperature = index => {
        const value = cleanTemperatureCell(cells[index]);
        return isTemperature(value) ? value : '';
      };
      lines.push([date, temperature(columns.min), temperature(columns.max), temperature(columns.avg)].join('\t'));
    }
    return lines.length ? { text: lines.join('\n'), count: lines.length } : null;
  }

  function findTemperatureRow(rawText, targetMMDD, seriesNames = []) {
    const parts = targetMMDD.match(/^(\d{2})-(\d{2})$/);
    if (!parts) return null;
    const targetDate = `${parts[1]}月${parts[2]}日`;
    const cols = String(rawText || '').split('\n')
      .map(line => line.trim().split('\t'))
      .find(row => row.length >= 7 && row[0].trim().startsWith(targetDate));
    if (!cols) return null;

    const columns = getTemperatureColumns(seriesNames);
    return {
      date: cols[0].trim(),
      avg: cleanTemperatureCell(cols[columns.avg]),
      max: cleanTemperatureCell(cols[columns.max]),
      min: cleanTemperatureCell(cols[columns.min])
    };
  }

  async function writeClipboard(text) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch (error) {
      console.warn('[Tyarchive] Clipboard API failed:', error.message);
    }
    try {
      const response = await new Promise((resolve, reject) => {
        chrome.runtime.sendMessage({ action: 'copyToClipboard', text }, resp => {
          if (chrome.runtime.lastError) return reject(new Error(chrome.runtime.lastError.message));
          resolve(resp);
        });
      });
      if (response?.ok) return true;
    } catch (error) {
      console.warn('[Tyarchive] Clipboard relay failed:', error.message);
    }
    const textarea = document.createElement('textarea');
    try {
      textarea.value = text;
      textarea.style.cssText = 'position:fixed;top:0;left:0;opacity:0.01;width:1px;height:1px';
      document.body.appendChild(textarea);
      textarea.select();
      return document.execCommand('copy');
    } catch (error) {
      console.warn('[Tyarchive] Clipboard fallback failed:', error.message);
      return false;
    } finally {
      textarea.remove();
    }
  }

  function getSelectedPageStation() {
    const pageDoc = getRealtimeDocument();
    const search = pageDoc.getElementById('search');
    const info = pageDoc.getElementById('station-info-display');
    const label = (search?.value || '').trim();
    const parts = label.match(/^([A-Za-z0-9]+)\s*[-－–]\s*(.+)$/);
    const metadata = (info?.textContent || '').trim().replace(/\s+/g, ' ');
    if (!parts || !info || !/经度.*纬度.*海拔/.test(metadata)) return null;
    const rect = info.getBoundingClientRect();
    const style = pageDoc.defaultView?.getComputedStyle(info);
    if (!rect.width || !rect.height || style?.visibility === 'hidden' || style?.display === 'none') return null;
    return {
      label, id: parts[1], metadata,
      isAuto: !!pageDoc.getElementById('toggleStationType')?.classList.contains('active')
    };
  }

  function sendExtensionRequest(request) {
    return new Promise((resolve, reject) => {
      chrome.runtime.sendMessage(request, response => {
        if (chrome.runtime.lastError) return reject(new Error(chrome.runtime.lastError.message));
        resolve(response);
      });
    });
  }

  async function readSelectedNativeDataView(station) {
    const pageDoc = getRealtimeDocument();
    const pageWindow = pageDoc.defaultView || window;
    const isVisible = element => {
      if (!element) return false;
      const rect = element.getBoundingClientRect();
      const style = pageWindow.getComputedStyle(element);
      return !!rect.width && !!rect.height && style.display !== 'none' && style.visibility !== 'hidden';
    };
    const readTable = table => {
      const rows = Array.from(table.querySelectorAll('tbody tr'));
      const lines = rows.map(row => Array.from(row.querySelectorAll('td'))
        .map(cell => (cell.textContent || '').trim()).join('\t'));
      const headers = Array.from(table.querySelectorAll('thead th'))
        .map(cell => (cell.textContent || '').trim());
      return lines.length ? { ok: true, data: lines.join('\n'), seriesNames: headers.slice(1) } : null;
    };
    const existing = Array.from(pageDoc.querySelectorAll('table.rt-data-view-table')).find(isVisible);
    if (existing) return readTable(existing);

    if (!isSamePageStation(station)) return null;

    directNativeViewPending = true;
    let openedTable = null;
    let cancelTrigger = null;
    try {
      cancelTrigger = triggerDataView({ nativeOnly: true, shouldContinue: () => isSamePageStation(station) });
      for (let attempt = 0; attempt < 150; attempt++) {
        await new Promise(resolve => setTimeout(resolve, 100));
        openedTable = Array.from(pageDoc.querySelectorAll('table.rt-data-view-table')).find(isVisible) || null;
        if (!isSamePageStation(station)) return null;
        if (openedTable) {
          const data = readTable(openedTable);
          if (data) return data;
        }
      }
      return null;
    } finally {
      if (cancelTrigger) cancelTrigger();
      // Close only the temporary view opened for this request.
      try {
        let container = openedTable?.parentElement;
        for (let depth = 0; container && container !== pageDoc.body && depth < 7; depth++, container = container.parentElement) {
          const close = Array.from(container.querySelectorAll('button, [role="button"], div, span'))
            .find(element => (element.textContent || '').trim() === '关闭' &&
              (element.matches('button, [role="button"]') || pageWindow.getComputedStyle(element).cursor === 'pointer'));
          if (close) {
            close.dispatchEvent(new pageWindow.MouseEvent('click', { bubbles: true, cancelable: true }));
            break;
          }
        }
      } finally {
        directNativeViewPending = false;
      }
    }
  }

  async function getSelectedStationChart(station, preferTable = false) {
    if (preferTable) {
      try {
        const table = await readSelectedNativeDataView(station);
        if (table?.data && getTemperatureColumns(table.seriesNames || [], true)) return table;
      } catch (error) {
        console.warn('[Tyarchive] Native data view unavailable:', error.message);
      }
    }
    try {
      const chart = await sendExtensionRequest({ action: 'triggerDataViewMain', stationLabel: station.label });
      if (chart?.ok && chart.data) return chart;
    } catch (error) {
      console.warn('[Tyarchive] Direct chart extraction unavailable:', error.message);
    }
    return preferTable ? null : readSelectedNativeDataView(station);
  }

  function isSamePageStation(station) {
    const current = getSelectedPageStation();
    return !!current && current.label === station.label && current.metadata === station.metadata && current.isAuto === station.isAuto;
  }

  directRetrieveBtn.addEventListener('click', async () => {
    // A typed query or an empty search box is not a selected station.
    const station = getSelectedPageStation();
    if (!station) return;
    if (activeOpId !== 0) {
      showToast('请等待当前站点数据获取完成后再操作');
      return;
    }
    const targetMMDD = (targetDateInput.value || '').trim();
    if (!/^\d{2}-\d{2}$/.test(targetMMDD)) {
      showToast('目标日期格式无效，请使用 MM-DD（如 05-09）');
      return;
    }
    const useInternalAvg = fetchInternalAvgEnabled;
    const opId = ++operationCounter;
    activeOpId = opId;
    directRetrieveBtn.disabled = true;
    directRetrieveBtn.textContent = 'Retrieving…';
    directResult.hidden = true;
    directCopyBtn.textContent = 'Copy result';
    try {
      const chart = await getSelectedStationChart(station);
      if (!chart?.ok || !chart.data) {
        showToast('未找到当前选中站点的图表数据');
        return;
      }
      const row = findTemperatureRow(chart.data, targetMMDD, chart.seriesNames || []);
      if (!row || (!isTemperature(row.min) && !isTemperature(row.max))) {
        showToast(row ? '该日期无气温数据' : '数据视图中无此日期');
        return;
      }
      // Direct retrieval never requests an external average.
      const avg = useInternalAvg && isTemperature(row.avg) ? row.avg : '';
      if (!isSamePageStation(station)) {
        showToast('页面站点已切换，请重新获取', 'warning');
        return;
      }
      const temperatures = [row.min, row.max];
      if (isTemperature(avg)) temperatures.push(avg);
      directResultText.textContent = [temperatures.join('\t'), station.label, station.metadata].join('\n');
      directResult.hidden = false;
    } catch (error) {
      console.warn('[Tyarchive] Direct retrieval failed:', error.message);
      showToast('获取当前站点数据失败');
    } finally {
      if (activeOpId === opId) activeOpId = 0;
      directRetrieveBtn.disabled = false;
      directRetrieveBtn.textContent = 'Directly Retrieve';
    }
  });

  directTableBtn.addEventListener('click', async () => {
    const station = getSelectedPageStation();
    if (!station) return;
    if (activeOpId !== 0) {
      showToast('请等待当前站点数据获取完成后再操作');
      return;
    }
    const opId = ++operationCounter;
    activeOpId = opId;
    directTableBtn.disabled = true;
    directTableBtn.textContent = 'Copying…';
    try {
      const chart = await getSelectedStationChart(station, true);
      if (!isSamePageStation(station)) {
        showToast('页面站点已切换，请重新获取', 'warning');
        return;
      }
      // The daily chart labels omit the year. The page shows the current year
      // in China for yearless dates. Explicit years in chart labels take priority.
      const year = Number(new Intl.DateTimeFormat('en-US', {
        timeZone: 'Asia/Shanghai', year: 'numeric'
      }).format(new Date()));
      const result = chart?.data ? buildFullTableText(chart, year) : null;
      if (!result) {
        showToast('未找到完整的逐日最低、最高和平均气温数据');
        return;
      }
      const copied = await writeClipboard(result.text);
      showToast(copied ? `✓ 已复制 ${result.count} 行` : '复制失败，请重试', copied ? 'success' : 'error');
    } catch (error) {
      console.warn('[Tyarchive] Full table copy failed:', error.message);
      showToast('复制逐日气温表失败');
    } finally {
      if (activeOpId === opId) activeOpId = 0;
      directTableBtn.disabled = false;
      directTableBtn.textContent = 'Copy Full Table';
    }
  });

  directCopyBtn.addEventListener('click', async () => {
    const text = directResultText.textContent;
    if (!text) return;
    const copied = await writeClipboard(text);
    directCopyBtn.textContent = copied ? 'Copied' : 'Copy failed';
    setTimeout(() => { directCopyBtn.textContent = 'Copy result'; }, 1800);
  });

  // ── showTextDataView: extract min/max temp from native ECharts textarea ────────
  // Column layout (0-indexed, tab-separated):
  //   0: date | 1: rainfall | 2: climate avg (1991-2020) | 3: (unused) |
  //   4: daily avg temp | 5: daily max temp | 6: daily min temp | (7+: rest)
  // Target: row whose date column (format: MM月DD日) matches the user-specified MM-DD target.
  async function showTextDataView(rawText, chartTitle = '', pageDoc = getRealtimeDocument(), seriesNames = []) {
    const isValid = value => cleanTemperatureCell(value) !== '';

    // ── Capture operation identity before any async work ─────────────────────
    // myOpId is compared at every checkpoint; if activeOpId changed, a newer
    // Select was clicked and this result belongs to a different station → discard.
    const myOpId = activeOpId;
    const currentBtn = activeSelectBtn;

    // Helper: close native ECharts data-view panel if present
    const closeNativeDataView = () => {
      const closeBtn = Array.from(pageDoc.querySelectorAll('div')).find((el) => {
        if ((el.textContent || '').trim() !== '关闭') return false;
        const style = el.getAttribute('style') || '';
        return /float:\s*right/i.test(style) && /cursor:\s*pointer/i.test(style);
      });
      if (closeBtn) {
        closeBtn.click();
        console.log('[Tyarchive] Clicked native "关闭" button');
      }
    };

    let isBasicStation = false;
    if (currentBtn && currentBtn.isConnected) {
      const row = currentBtn.closest('tr');
      const checkedRadio = row?.querySelector('input[type="radio"]:checked');
      isBasicStation = !checkedRadio || checkedRadio.value === 'basic';
    }

    // ── Station number verification ───────────────────────────────────────────
    // Compare the station number selected in the extension panel with the one
    // shown in the recently loaded chart title. If they don't match, warn the user,
    // ensure the toast never auto-disappears, keep the button ready as "Select",
    // and do NOT show the wrong values or copy wrong data.
    if (chartTitle && currentBtn) {
      const usaf = (currentBtn.getAttribute('data-usaf') || '').trim();
      const domesId = (currentBtn.getAttribute('data-domesid') || '').trim();
      const panelName = (currentBtn.getAttribute('data-name') || '').trim();
      const panelStation = (isBasicStation ? (usaf || domesId) : (domesId || usaf)) || usaf || domesId;

      // Extract station identifier from beginning of chart title (supports alphanumeric like Y5315)
      const leadingMatch = chartTitle.trim().match(/^([A-Za-z0-9]+)/);
      const chartStation = leadingMatch ? leadingMatch[1] : (chartTitle.match(/[A-Za-z0-9]+/)?.[0] || '');

      console.log(`[Tyarchive] Station verification — panel: "${panelStation}" (${panelName}), chart title: "${chartTitle}", extracted: "${chartStation}"`);

      const normPanel = panelStation.toUpperCase();
      const normUsaf = usaf.toUpperCase();
      const normDomes = domesId.toUpperCase();
      const normChart = chartStation.toUpperCase();
      const normTitle = chartTitle.toUpperCase();
      const normName = panelName.toUpperCase();

      const isNumericEqual = (a, b) => {
        if (!a || !b) return false;
        const na = parseInt(a.replace(/^0+/, ''), 10);
        const nb = parseInt(b.replace(/^0+/, ''), 10);
        return !isNaN(na) && !isNaN(nb) && na === nb;
      };

      const isMatch = (normPanel && normChart && normPanel === normChart) ||
                      (normUsaf && normChart && normUsaf === normChart) ||
                      (normDomes && normChart && normDomes === normChart) ||
                      (normPanel && normTitle.includes(normPanel)) ||
                      (normUsaf && normTitle.includes(normUsaf)) ||
                      (normDomes && normTitle.includes(normDomes)) ||
                      (normChart && normPanel && normPanel.includes(normChart)) ||
                      (normName && normTitle.includes(normName)) ||
                      isNumericEqual(normPanel, normChart) ||
                      isNumericEqual(normUsaf, normChart) ||
                      isNumericEqual(normDomes, normChart);

      if (!isMatch) {
        closeNativeDataView();

        // Show a persistent warning toast that NEVER auto-disappears (duration = 0)
        const warnMsg = `⚠️ 站号不匹配！面板: ${panelStation || panelName || '未知'} ≠ 图表: ${chartStation || '未知'}`;
        showToast(warnMsg, 'warning', 0);
        console.warn(`[Tyarchive] STATION MISMATCH! Panel station: ${panelStation}, Chart station: ${chartStation}, Chart title: "${chartTitle}"`);

        // In extension panel: ensure the target station does not show the wrong value
        // and remains ready to be clicked as "Select"
        if (currentBtn && currentBtn.isConnected) {
          currentBtn.classList.remove('btn-result', 'btn-copied', 'no-data');
          currentBtn.classList.add('btn-select');
          currentBtn.disabled = false;
          currentBtn.textContent = 'Select';
        }

        activeSelectBtn = null;
        if (activeOpId === myOpId) activeOpId = 0;  // release the operation lock
        return; // Do not copy or display wrong station data
      } else {
        console.log(`[Tyarchive] Station verification OK — panel: ${panelStation}, chart: ${chartStation}`);
      }
    }

    const targetMMDD = (targetDateInput.value || '').trim();
    const targetDateStr = /^\d{2}-\d{2}$/.test(targetMMDD) ? targetMMDD.replace('-', '月') + '日' : '';
    const targetRow = findTemperatureRow(rawText, targetMMDD, seriesNames);
    const internalAvg = targetRow?.avg || '';
    const max = targetRow?.max || '';
    const min = targetRow?.min || '';
    const dateFound = !!targetRow;
    const hasData = isValid(max) || isValid(min);
    const noData = !dateFound || !hasData;  // target date missing or both NaN

    const date = targetRow?.date || targetDateStr || targetMMDD;
    let clipText = `${min}\t${max}`;

    console.log(`[Tyarchive] Target: ${targetMMDD} (→ ${targetDateStr}) | dateFound=${dateFound} | min=${min || 'NaN'} max=${max || 'NaN'}`);

    // ── If no data, show error toast and restore button ────────────────────────
    if (noData) {
      if (activeOpId !== myOpId) {
        console.warn('[Tyarchive] showTextDataView: stale noData result discarded (op superseded)');
        return;
      }
      closeNativeDataView();
      // Target date not in data or both min/max are empty → red toast
      const reason = !dateFound ? '数据视图中无此日期' : '该日期无气温数据';
      showToast(`✗ ${date}  ${reason}`);
      // Also turn the Select button red
      if (currentBtn && currentBtn.isConnected) {
        currentBtn.classList.add('no-data');
        currentBtn.disabled = false;
        currentBtn.textContent = 'Select';
      }
      activeSelectBtn = null;
      if (activeOpId === myOpId) activeOpId = 0;
      return;
    }

    // Keep one source choice for the full station lookup, even if the toggles
    // are changed while an external request is still pending.
    const useInternalAvg = fetchInternalAvgEnabled;
    const useExternalAvg = fetchExternalAvgEnabled;
    let avg = useInternalAvg && isValid(internalAvg) ? internalAvg : '';
    let hourlyMax = '';
    let hourlyMin = '';
    let hourlyPointCount = '';
    let showHourlyExtrema = false;
    if (isBasicStation && hasData && currentBtn && useExternalAvg) {
      await specialStationsReady;
      const usafRaw = currentBtn.getAttribute('data-usaf') || '';
      const domesRaw = currentBtn.getAttribute('data-domesid') || '';
      const stationName = currentBtn.getAttribute('data-name') || '';
      // Station number: pad to 5 digits
      const stationNum = usafRaw.padStart(5, '0');
      const isSpecialStation = specialStations.some(item => {
        const configuredId = String(item?.['station id'] || '').trim();
        const configuredName = String(item?.['station name'] || '').trim();
        return (configuredId && [usafRaw, domesRaw, stationNum].includes(configuredId)) ||
          (configuredName && configuredName === stationName);
      });
      showHourlyExtrema = !specialStationsOnly || isSpecialStation;

      if (useExternalAvg) {
        // Build full YYYY-MM-DD date from the MM-DD input and current year
        const now = new Date();
        const yyyy = String(now.getFullYear());
        const fullDate = `${yyyy}-${targetMMDD}`;

        console.log(`[Tyarchive] Fetching auxiliary temperature data: station=${stationNum} date=${fullDate}`);

        // Show a waiting state on the button
        if (currentBtn.isConnected) {
          currentBtn.textContent = '⏳avg…';
          currentBtn.disabled = true;
        }

        try {
          const avgResp = await new Promise((resolve, reject) => {
            chrome.runtime.sendMessage(
              { action: 'fetchAvgTemp', station: stationNum, date: fullDate, includeExtrema: showHourlyExtrema },
              (resp) => {
                if (chrome.runtime.lastError) return reject(new Error(chrome.runtime.lastError.message));
                resolve(resp);
              }
            );
          });

          if (avgResp && avgResp.ok) {
            avg = avgResp.avg || '';
            if (showHourlyExtrema) {
              hourlyMax = avgResp.hourlyMax || '';
              hourlyMin = avgResp.hourlyMin || '';
              hourlyPointCount = avgResp.hourlyPointCount || '';
            }
            console.log(`[Tyarchive] Avg temp received: "${avg}"`);
          } else {
            console.warn('[Tyarchive] fetchAvgTemp failed:', avgResp?.error);
          }
        } catch (e) {
          console.warn('[Tyarchive] fetchAvgTemp error:', e.message);
        }
      }
    }

    // ── Guard: discard if a newer operation started while we awaited avg ──────
    if (activeOpId !== myOpId) {
      console.warn('[Tyarchive] showTextDataView: result discarded — operation was superseded while fetching avg');
      // Restore the button that originally launched this op (if still in DOM)
      if (currentBtn && currentBtn.isConnected && currentBtn.classList.contains('btn-select')) {
        currentBtn.disabled = false;
        currentBtn.textContent = 'Select';
      }
      return;
    }

    // ── Build final clip text ────────────────────────────────────────────────
    // Include a valid average from the currently selected source.
    const fetchedAvg = hasData && !!currentBtn && isValid(avg) &&
      (useInternalAvg || (isBasicStation && useExternalAvg));
    clipText = fetchedAvg ? `${min}\t${max}\t${avg}` : `${min}\t${max}`;
    console.log(`[Tyarchive] Copying to clipboard: "${clipText}"`);

    const copied = await writeClipboard(clipText);
    if (copied) {
      closeNativeDataView();
    }

    // ── Success: show toast with enlarged date ────────────────────────────────
    const minLabel = min || '—';
    const maxLabel = max || '—';
    const avgLabel = fetchedAvg ? (avg || '—') : undefined;
    const avgPart = fetchedAvg ? ` / avg ${avgLabel}` : '';
    const hourlyPart = showHourlyExtrema
      ? `<br>24小时整点最低: ${formatHourlyValue(hourlyMin, isTemperature(hourlyMin) && isTemperature(min) && Number(hourlyMin) < Number(min))}` +
        `<br>24小时整点最高: ${formatHourlyValue(hourlyMax, isTemperature(hourlyMax) && isTemperature(max) && Number(hourlyMax) > Number(max))}` +
        `<br>有记录整点总数：${formatHourlyValue(hourlyPointCount, hourlyPointCount !== '' && Number(hourlyPointCount) < 25)}`
      : '';
    showToast(`✓ <span class="toast-date">${date}</span>  min ${minLabel} / max ${maxLabel}${avgPart}${hourlyPart}`, 'success');

    // ── Persist result so re-renders (search bar) keep the button state ────
    if (currentBtn && currentBtn.isConnected) {
      const stationKey = `${currentBtn.getAttribute('data-usaf') ?? ''}|${currentBtn.getAttribute('data-domesid') ?? ''}`;
      resultMap.set(stationKey, {
        clipText, minLabel, maxLabel, avgLabel, hourlyMin, hourlyMax, hourlyPointCount,
        showHourlyExtrema
      });

      const btn = currentBtn;
      const detailsCell = btn.closest('tr')?.querySelector('td:first-child');
      if (detailsCell && showHourlyExtrema) {
        let extrema = detailsCell.querySelector('.hourly-extrema');
        if (!extrema) {
          extrema = document.createElement('div');
          extrema.className = 'hourly-extrema';
          detailsCell.appendChild(extrema);
        }
        extrema.innerHTML = buildHourlyExtremaHtml(min, max, hourlyMin, hourlyMax, hourlyPointCount);
      }

      // Transform the button in-place immediately
      btn.classList.remove('btn-select', 'btn-copied', 'no-data');
      btn.classList.add('btn-result');
      btn.disabled = false;
      btn.removeAttribute('data-domesid');
      btn.removeAttribute('data-usaf');
      btn.removeAttribute('data-name');
      btn.setAttribute('data-result', clipText);
      btn.textContent = fetchedAvg
        ? `${minLabel}\t${maxLabel}\t${avgLabel}`
        : `${minLabel}\t${maxLabel}`;
    }
    activeSelectBtn = null;
    if (activeOpId === myOpId) activeOpId = 0;  // release the operation lock
  }

  // Start watching for native ECharts textarea immediately
  watchNativeDataView();

  // ── Render table ────────────────────────────────────────────────────────────
  function renderTable(stations) {
    if (stations.length === 0) {
      stationsBody.innerHTML = `<tr class="empty-row"><td colspan="2">No stations found.</td></tr>`;
      statusBar.textContent = '0 results';
      return;
    }

    const frag = document.createDocumentFragment();
    stations.forEach(s => {
      // Use empty string as the copy value when a field is missing
      const usaf = s.USAF ?? '';
      const domesId = s.domes_id ?? '';
      const province = s.level1 || '-';
      const name = s.cn_name || '-';

      // Label shown on pill button: the raw value, or a greyed placeholder
      const usafLabel = usaf || '—';
      const domesLabel = domesId || '—';

      // Determine default station type from the data rule, then check override
      const stationKey = `${usaf}|${domesId}`;
      const defaultType = (!!usaf && !domesId) ? 'basic'
        : (!!domesId && !usaf) ? 'auto'
          : 'basic';   // both or neither → default basic
      const currentType = typeOverrideMap.get(stationKey) ?? defaultType;
      const savedResult = resultMap.get(stationKey);

      // Unique name for this row's radio group (scoped to shadow root)
      const radioName = `stype-${stationKey.replace(/[^a-zA-Z0-9]/g, '_')}`;

      const isManual = !!s._manual;
      const manualBadge = isManual ? '<span class="manual-badge">自定义</span>' : '';
      const deleteBtn = isManual
        ? `<button class="btn-delete-manual" data-skey="${stationKey}" title="删除此站点">×</button>`
        : '';

      const resultBtnLabel = savedResult
        ? (savedResult.avgLabel !== undefined
          ? `${savedResult.minLabel}\t${savedResult.maxLabel}\t${savedResult.avgLabel}`
          : `${savedResult.minLabel}\t${savedResult.maxLabel}`)
        : '';

      const actionBtnHtml = savedResult
        ? `<button class="btn-result" data-result="${savedResult.clipText}">${resultBtnLabel}</button>${deleteBtn}`
        : `<button class="btn-select" data-domesid="${domesId}" data-usaf="${usaf}" data-name="${name}">Select</button>${deleteBtn}`;


      const tr = document.createElement('tr');
      const hourlyExtremaHtml = savedResult?.showHourlyExtrema
        ? `<div class="hourly-extrema">${buildHourlyExtremaHtml(savedResult.minLabel, savedResult.maxLabel, savedResult.hourlyMin, savedResult.hourlyMax, savedResult.hourlyPointCount)}</div>`
        : '';
      tr.innerHTML = `
        <td>
          <div class="station-name">${province} &middot; ${name}${manualBadge}</div>
          <div class="station-ids">
            <button class="btn-id" data-copy="${usaf}"   title="Copy USAF">${usafLabel}</button>
            <button class="btn-id" data-copy="${domesId}" title="Copy Domes ID">${domesLabel}</button>
          </div>
          <div class="station-type-wrap" data-skey="${stationKey}">
            <label title="国家站（使用 USAF）">
              <input type="radio" name="${radioName}" value="basic" ${currentType === 'basic' ? 'checked' : ''}>
              国家站
            </label>
            <label title="自动站（使用 Domes ID）">
              <input type="radio" name="${radioName}" value="auto" ${currentType === 'auto' ? 'checked' : ''}>
              自动站
            </label>
          </div>
          ${hourlyExtremaHtml}
        </td>
        <td>${actionBtnHtml}</td>
      `;
      frag.appendChild(tr);
    });

    stationsBody.innerHTML = '';
    stationsBody.appendChild(frag);

    // (delegated listener is attached once below, outside renderTable)

    statusBar.textContent = `${stations.length} stations`;
  }

  function escapeHtml(value) {
    return String(value).replace(/[&<>"']/g, char => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
    })[char]);
  }

  function isTemperature(value) {
    return value !== '' && value !== null && value !== undefined && Number.isFinite(Number(value));
  }

  function formatHourlyValue(value, alert) {
    const text = escapeHtml(value || '—');
    return alert ? `<span class="hourly-extrema-alert">${text}</span>` : text;
  }

  function buildHourlyExtremaHtml(dailyMin, dailyMax, hourlyMin, hourlyMax, hourlyPointCount) {
    const minAlert = isTemperature(hourlyMin) && isTemperature(dailyMin) && Number(hourlyMin) < Number(dailyMin);
    const maxAlert = isTemperature(hourlyMax) && isTemperature(dailyMax) && Number(hourlyMax) > Number(dailyMax);
    const countAlert = hourlyPointCount !== '' && Number.isFinite(Number(hourlyPointCount)) && Number(hourlyPointCount) < 25;
    return `<span class="hourly-extrema-line">24小时整点最低: ${formatHourlyValue(hourlyMin, minAlert)}</span>` +
      `<span class="hourly-extrema-line">24小时整点最高: ${formatHourlyValue(hourlyMax, maxAlert)}</span>` +
      `<span class="hourly-extrema-line">有记录整点总数：${formatHourlyValue(hourlyPointCount, countAlert)}</span>`;
  }

  // ── Shared helper: re-render respecting current search query ────────────────
  function getAllDisplayStations() {
    return [...manualStations, ...allStations];
  }
  function rerender() {
    const q = searchInput.value.toLowerCase().trim();
    if (!q) { renderTable(getAllDisplayStations()); return; }
    const filtered = getAllDisplayStations().filter(s =>
      (String(s.USAF || '')).toLowerCase().includes(q) ||
      (String(s.domes_id || '')).toLowerCase().includes(q) ||
      (s.level1 || '').toLowerCase().includes(q) ||
      (s.cn_name || '').toLowerCase().includes(q)
    );
    renderTable(filtered);
  }

  // ── Delegated click listener — attached ONCE so it never stacks up ──────────
  stationsBody.addEventListener('click', async e => {
    // Radio: save station-type override
    if (e.target.type === 'radio' && e.target.name?.startsWith('stype-')) {
      const wrap = e.target.closest('.station-type-wrap');
      if (wrap) typeOverrideMap.set(wrap.dataset.skey, e.target.value);
      return;
    }

    // Delete manual station
    if (e.target.classList.contains('btn-delete-manual')) {
      const skey = e.target.getAttribute('data-skey');
      manualStations = manualStations.filter(s => `${s.USAF ?? ''}|${s.domes_id ?? ''}` !== skey);
      resultMap.delete(skey);
      typeOverrideMap.delete(skey);
      rerender();
      return;
    }

    // Copy-ID buttons
    if (e.target.classList.contains('btn-id')) {
      const btn = e.target;
      const text = btn.getAttribute('data-copy');   // may be empty string
      try {
        await navigator.clipboard.writeText(text);
      } catch (_) {
        const ta = document.createElement('textarea');
        ta.value = text;
        ta.style.cssText = 'position:fixed;opacity:0';
        document.body.appendChild(ta);
        ta.select();
        document.execCommand('copy');
        ta.remove();
      }
      const orig = btn.textContent;
      btn.classList.add('copied');
      btn.textContent = '✓';
      setTimeout(() => { btn.classList.remove('copied'); btn.textContent = orig; }, 1200);
      return;
    }

    // Result buttons (already-retrieved — quick copy, no re-search)
    if (e.target.classList.contains('btn-result')) {
      const btn = e.target;
      const clipText = btn.getAttribute('data-result') || '';
      try { await navigator.clipboard.writeText(clipText); } catch (_) {
        const ta = document.createElement('textarea');
        ta.value = clipText;
        ta.style.cssText = 'position:fixed;opacity:0';
        document.body.appendChild(ta);
        ta.select();
        document.execCommand('copy');
        ta.remove();
      }
      // Brief flash to confirm copy
      btn.classList.add('flash');
      setTimeout(() => btn.classList.remove('flash'), 600);
      return;
    }

    // Select buttons
    if (e.target.classList.contains('btn-select')) {
      const btn = e.target;

      // ── Validate target date format (must be MM-DD) before doing anything ──
      const rawDate = (targetDateInput.value || '').trim();
      if (!/^\d{2}-\d{2}$/.test(rawDate)) {
        showToast('目标日期格式无效，请使用 MM-DD（如 05-09）');
        return;
      }

      // ── Block concurrent operations ──────────────────────────────────────────
      // If another Select is still in flight, reject the new click so the result
      // can never be attributed to the wrong station.
      if (activeOpId !== 0) {
        showToast('请等待当前站点数据获取完成后再操作');
        return;
      }

      // Prevent double-click / re-entry during the whole automation flow
      if (btn.disabled) return;
      btn.disabled = true;
      btn.textContent = '…';

      const usaf = btn.getAttribute('data-usaf');
      const domesId = btn.getAttribute('data-domesid');
      const name = btn.getAttribute('data-name');

      // Helper: pause for a given number of milliseconds
      const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

      // Stamp a unique ID for this operation; fail() releases the lock if it still owns it
      const opId = ++operationCounter;
      activeOpId = opId;

      // Helper: restore button state on failure and release the operation lock
      const fail = msg => {
        showToast(msg);
        btn.disabled = false;
        btn.textContent = 'Select';
        if (activeOpId === opId) activeOpId = 0;
      };

      // Remember which button triggered this search so we can transform it on success
      activeSelectBtn = btn;

      // Determine station type from the row's radio selection
      const row = btn.closest('tr');
      const checkedRadio = row?.querySelector('input[type="radio"]:checked');
      const isBasic = !checkedRadio || checkedRadio.value === 'basic';

      // Read current mode from the host page's toggle button
      const pageDoc = getRealtimeDocument();
      const pageWindow = pageDoc.defaultView || window;
      const modeToggle = pageDoc.getElementById('toggleStationType');
      const isAutoMode = modeToggle ? modeToggle.classList.contains('active') : false;
      const needsToggle = (isBasic && isAutoMode) || (!isBasic && !isAutoMode);

      // Every station has exactly one ID; radio only controls which website mode to use
      const stationNum = usaf || domesId;
      if (!stationNum) { fail('站点编号缺失！'); return; }
      console.log(`[Tyarchive] Selecting: ${name} (${stationNum}) [${isBasic ? '国家站模式' : '自动站模式'}]`);

      (async () => {
        // ── Step 1: locate the page's search box ──────────────────────────
        const pageSearch = pageDoc.getElementById('search');
        if (!pageSearch) { fail('未找到页面搜索框！'); return; }

        // ── Step 2: auto-toggle station mode if it doesn't match ───────────
        if (needsToggle && modeToggle) {
          console.log(`[Tyarchive] Mode mismatch — clicking toggle to switch mode`);
          modeToggle.click();
          await sleep(800);
        }

        // ── Step 3: wait 800 ms before touching anything ───────────────────
        await sleep(800);

        // ── Step 4: fill the search box and fire input events ──────────────
        const nativeInputSetter = Object.getOwnPropertyDescriptor(
          pageWindow.HTMLInputElement.prototype, 'value'
        ).set;
        nativeInputSetter.call(pageSearch, stationNum);
        pageSearch.dispatchEvent(new pageWindow.Event('input', { bubbles: true }));
        pageSearch.dispatchEvent(new pageWindow.Event('change', { bubbles: true }));
        pageSearch.focus();
        console.log(`[Tyarchive] Typed "${stationNum}" into search box`);

        // ── Step 5: wait 600 ms for the dropdown to appear ─────────────────
        await sleep(600);

        // ── Step 6: poll for the dropdown result (up to 4 s) ──────────────
        let firstItem = null;
        for (let waited = 0; waited < 4000; waited += 150) {
          const resultsList = pageDoc.getElementById('search-results');
          firstItem = resultsList && resultsList.querySelector('li');
          if (firstItem) break;
          await sleep(150);
        }

        if (!firstItem) {
          fail('未找到匹配的站点结果！');
          console.warn('[Tyarchive] Dropdown result not found');
          return;
        }

        firstItem.click();
        console.log(`[Tyarchive] Clicked result: ${firstItem.textContent.trim()}`);

        // ── Step 7: wait 800 ms after selecting result ─────────────────────
        await sleep(800);

        // ── Step 8: find and click the search submit button ────────────────
        const searchForm = pageSearch.closest('form');
        const submitBtn = searchForm
          ? searchForm.querySelector('button[type="submit"]')
          : pageDoc.querySelector('button[type="submit"] .fa-search')?.closest('button');

        if (!submitBtn) {
          fail('未找到提交按钮！');
          console.warn('[Tyarchive] Search submit button not found');
          return;
        }

        submitBtn.focus();
        const enterOpts = { key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true, cancelable: true };
        submitBtn.dispatchEvent(new KeyboardEvent('keydown', enterOpts));
        submitBtn.dispatchEvent(new KeyboardEvent('keypress', enterOpts));
        submitBtn.dispatchEvent(new KeyboardEvent('keyup', enterOpts));
        submitBtn.click();
        console.log('[Tyarchive] Submitted search form');

        // ── Step 9: wait 1 s before starting to watch for the chart ────────
        await sleep(1000);

        // ── Step 10: trigger data view ──────────────────────────────────────
        triggerDataView();

        // ── Intermediate visual feedback (will be overwritten by result btn) ─
        // Clear any previously highlighted select button
        const prev = stationsBody.querySelector('.btn-copied');
        if (prev && prev !== btn) { prev.classList.remove('btn-copied'); prev.textContent = 'Select'; }
        btn.textContent = '⏳';
        btn.disabled = false;
      })();
    }
  });

  // ── Load data (storage cache → bundled stations.json fallback) ─────────────
  (async () => {
    try {
      // Prefer stations cached by the Update button (chrome.storage.local)
      const stored = await chrome.storage.local.get('stations_override');
      if (stored.stations_override && stored.stations_override.length > 0) {
        allStations = stored.stations_override;
        renderTable(getAllDisplayStations());
        statusBar.textContent = `${allStations.length} stations (cached)`;
        return;
      }
      // Fall back to bundled stations.json
      const url = chrome.runtime.getURL('stations.json');
      const resp = await fetch(url);
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      allStations = await resp.json();
      renderTable(getAllDisplayStations());
    } catch (err) {
      console.error('[Tyarchive] Failed to load stations:', err);
      stationsBody.innerHTML = `<tr class="empty-row error-row"><td colspan="2">❌ Failed to load stations — check extension console.</td></tr>`;
      statusBar.textContent = 'Error';
    }
  })();

  // ── Search ──────────────────────────────────────────────────────────────────
  searchInput.addEventListener('input', () => rerender());

  // ── Add-station form ────────────────────────────────────────────────────────
  const addNameInput = shadow.getElementById('add-name');
  const addIdInput = shadow.getElementById('add-id');
  const addBtn = shadow.getElementById('add-btn');

  function doAddStation() {
    const idVal = addIdInput.value.trim();
    const nameVal = addNameInput.value.trim();
    if (!idVal) { showToast('请输入站号！'); return; }

    const selectedType = shadow.querySelector('input[name="add-type"]:checked')?.value || 'basic';
    const newStation = {
      cn_name: nameVal || idVal,
      level1: '',
      USAF: selectedType === 'basic' ? idVal : '',
      domes_id: selectedType === 'auto' ? idVal : '',
      _manual: true,
    };

    // Reject duplicates
    const key = `${newStation.USAF}|${newStation.domes_id}`;
    if (manualStations.some(s => `${s.USAF ?? ''}|${s.domes_id ?? ''}` === key)) {
      showToast('该站号已存在！');
      return;
    }

    manualStations.push(newStation);
    addIdInput.value = '';
    addNameInput.value = '';
    rerender();
    showToast(`✓ 已添加 ${newStation.cn_name}`, 'success');
  }

  addBtn.addEventListener('click', doAddStation);
  // Enter key in the ID field submits
  addIdInput.addEventListener('keydown', e => { if (e.key === 'Enter') doAddStation(); });

  // ── Update button: read Excel → parse → save to storage → re-render ─────────
  const updateBtn = shadow.getElementById('update-btn');
  const excelFileInput = shadow.getElementById('excel-file-input');

  function setUpdateBtnState(state, text) {
    updateBtn.classList.remove('updating', 'success', 'fail');
    if (state) updateBtn.classList.add(state);
    updateBtn.textContent = text;
    updateBtn.disabled = (state === 'updating');
  }

  updateBtn.addEventListener('click', () => {
    excelFileInput.value = ''; // allow re-selecting same file
    excelFileInput.click();
  });

  excelFileInput.addEventListener('change', async () => {
    const file = excelFileInput.files[0];
    if (!file) return;

    setUpdateBtnState('updating', '⏳ 正在解析…');

    try {
      // Read the Excel file as raw bytes
      const buffer = await file.arrayBuffer();
      const byteArray = Array.from(new Uint8Array(buffer));

      // Ask background to parse in the page's main world (xlsx.full.min.js)
      const xlsxUrl = chrome.runtime.getURL('xlsx.full.min.js');
      const stations = await new Promise((resolve, reject) => {
        chrome.runtime.sendMessage(
          { action: 'parseExcel', byteArray, xlsxUrl },
          (resp) => {
            if (chrome.runtime.lastError) return reject(new Error(chrome.runtime.lastError.message));
            if (resp && resp.ok) resolve(resp.stations);
            else reject(new Error(resp?.error || '解析失败'));
          }
        );
      });

      if (!stations || stations.length === 0) {
        throw new Error('未找到中国站点数据，请检查 Excel 文件列名（需含 country、USAF、domes_id、level1、cn_name）。');
      }

      // Persist to chrome.storage.local (survives panel close/reopen)
      await chrome.storage.local.set({ stations_override: stations });

      // Update in-memory list and re-render immediately
      allStations = stations;
      rerender();

      // Also ask background to save stations.json to Downloads folder
      const jsonStr = JSON.stringify(stations, null, 2);
      chrome.runtime.sendMessage({ action: 'saveStationsJson', json: jsonStr }, () => { });

      setUpdateBtnState('success', `✓ 已更新 ${stations.length} 个站点`);
      showToast(`✓ 已从 Excel 加载 ${stations.length} 个站点`, 'success');
      setTimeout(() => setUpdateBtnState(null, '🔄 更新站点列表'), 3500);

    } catch (err) {
      console.error('[Tyarchive] Update error:', err);
      setUpdateBtnState('fail', '❌ 更新失败');
      showToast('❌ ' + err.message);
      setTimeout(() => setUpdateBtnState(null, '🔄 更新站点列表'), 3500);
    }
  });

  // ── Close button ────────────────────────────────────────────────────────────
  closeBtn.addEventListener('click', () => { panel.style.display = 'none'; });

  // ── Message listener (icon click → background.js → toggleUI) ───────────────
  chrome.runtime.onMessage.addListener((request, sender, sendResponse) => {
    if (request.action === 'toggleUI') {
      panel.style.display = panel.style.display === 'none' ? 'flex' : 'none';
      sendResponse({ status: 'ok' });
    }
  });

  // ── Drag ────────────────────────────────────────────────────────────────────
  let dragging = false, startX, startY, offX = 0, offY = 0;

  dragHeader.addEventListener('mousedown', e => {
    if (e.target === closeBtn) return;
    dragging = true;
    startX = e.clientX - offX;
    startY = e.clientY - offY;
    dragHeader.style.cursor = 'grabbing';
  });

  document.addEventListener('mousemove', e => {
    if (!dragging) return;
    offX = e.clientX - startX;
    offY = e.clientY - startY;
    panel.style.transform = `translate3d(${offX}px, ${offY}px, 0)`;
  });

  document.addEventListener('mouseup', () => {
    if (!dragging) return;
    dragging = false;
    dragHeader.style.cursor = 'grab';
  });

  // ── Auto-click 雨温曲线 tab 1 s after page load ─────────────────────────────
  setTimeout(() => {
    const btn = document.querySelector('a.category-button[data-category="雨温曲线"]');
    if (btn) {
      btn.click();
      console.log('[Tyarchive] Auto-clicked 雨温曲线 tab');
    } else {
      console.warn('[Tyarchive] 雨温曲线 tab not found');
    }
  }, 1000);

})();
