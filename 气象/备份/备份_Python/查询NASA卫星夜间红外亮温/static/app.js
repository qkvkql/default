(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);

  let currentResult = null;
  let elapsedTimer = null;
  let loadingStartMs = 0;
  let queryMode = "single"; // "single" | "multiday"
  let pollTimer = null;
  let systemNetworkPollTimer = null;
  let pinnedHeatmapCell = null;
  let selectedHeatmapCell = null;
  let heatmapViewStack = [];
  let heatmapDrilldownPending = false;
  let pendingLocateOptions = null;
  let savedDateRanges = [];
  let currentStorageDir = "";
  let coordinateMatchFocus = null;
  let heatmapAnnotations = [];
  let annotationRenderToken = 0;
  let activeHeatmapGridId = "mdHeatmapGrid";
  let activeHeatmapCardId = "heatmapCard";

  const SAT_LABELS = {
    noaa20: "NOAA-20",
    noaa21: "NOAA-21",
    snpp: "Suomi NPP",
  };

  function satLabel(satId, fallback) {
    if (fallback) return fallback;
    return SAT_LABELS[satId] || satId || "NOAA-20";
  }

  function satBadgeClass(satId) {
    if (satId === "noaa21") return "badge-sat-noaa21";
    if (satId === "snpp") return "badge-sat-snpp";
    return "badge-sat-noaa20";
  }

  function getSelectedSatellites() {
    return Array.from(document.querySelectorAll('input[name="satellite"]:checked'))
      .map((el) => el.value);
  }

  function setSelectedSatellites(satList) {
    const allowed = new Set((Array.isArray(satList) && satList.length ? satList : ["noaa20"]).map((s) => String(s).toLowerCase()));
    document.querySelectorAll('input[name="satellite"]').forEach((el) => {
      el.checked = allowed.has(el.value);
    });
    updateToggleAllSatsLabel();
  }

  function applyQualityBadge(el, isGood, flags, uncertPct) {
    if (!el) return;
    if (isGood === null || isGood === undefined) {
      el.className = "badge hidden";
      return;
    }
    const uncText = (uncertPct !== null && uncertPct !== undefined)
      ? ` · 不确定度 ${fmtNum(uncertPct, 2)}%`
      : "";
    if (isGood) {
      el.className = "badge badge-ok";
      el.textContent = `质量正常${uncText}`;
      el.title = `I05_quality_flags = 0 (Good Quality)${uncertPct !== null && uncertPct !== undefined ? `, I05 不确定度 ${uncertPct}%` : ""}`;
    } else {
      const fList = Array.isArray(flags) && flags.length ? flags.join(", ") : "异常";
      el.className = "badge badge-warn";
      el.textContent = `异常: ${fList}${uncText}`;
      el.title = `I05_quality_flags 触发异常旗标：${fList}`;
    }
  }

  function formatQualityLine(qfVal, isGood, flags, uncIdx, uncPct) {
    if (qfVal === null || qfVal === undefined) return "无质量旗标数据";
    const statusText = isGood
      ? "Good Quality (0)"
      : `异常 (${qfVal}: ${(Array.isArray(flags) && flags.length ? flags.join(", ") : "unknown")})`;
    const uncText = (uncPct !== null && uncPct !== undefined)
      ? ` · 不确定度 ${fmtNum(uncPct, 2)}% (index=${uncIdx ?? "--"})`
      : "";
    return `${statusText}${uncText}`;
  }

  function updateToggleAllSatsLabel() {
    const btn = $("btnToggleAllSats");
    if (!btn) return;
    const boxes = Array.from(document.querySelectorAll('input[name="satellite"]'));
    const allChecked = boxes.length > 0 && boxes.every((el) => el.checked);
    btn.textContent = allChecked ? "仅保留 NOAA-20" : "全选";
  }

  // -------------------- Helpers --------------------

  function escapeHtml(str) {
    if (str === null || str === undefined) return "";
    return String(str)
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#39;");
  }

  function fmtNum(val, digits = 2, suffix = "") {
    if (val === null || val === undefined || Number.isNaN(Number(val))) return "--";
    return `${Number(val).toFixed(digits)}${suffix}`;
  }

  function fmtSigned(val, digits = 2, suffix = "") {
    if (val === null || val === undefined || Number.isNaN(Number(val))) return "--";
    const n = Number(val);
    const sign = n > 0 ? "+" : "";
    return `${sign}${n.toFixed(digits)}${suffix}`;
  }

  function defaultYesterdayUtc() {
    const d = new Date(Date.now() - 24 * 3600 * 1000);
    return d.toISOString().slice(0, 10);
  }

  function defaultDaysAgoUtc(daysAgo) {
    const d = new Date(Date.now() - daysAgo * 24 * 3600 * 1000);
    return d.toISOString().slice(0, 10);
  }

  function setQueryMode(nextMode) {
    queryMode = nextMode === "multiday" ? "multiday" : "single";
    const isMulti = queryMode === "multiday";

    $("tabSingle").classList.toggle("active", !isMulti);
    $("tabSingle").setAttribute("aria-selected", String(!isMulti));
    $("tabMultiday").classList.toggle("active", isMulti);
    $("tabMultiday").setAttribute("aria-selected", String(isMulti));

    $("singleDateRow").classList.toggle("hidden", isMulti);
    $("multiDateFields").classList.toggle("hidden", !isMulti);
    $("multiOptionsBox").classList.toggle("hidden", !isMulti);
    $("btnToggleAllSats").classList.toggle("hidden", isMulti);

    $("satGroupLabel").innerHTML = isMulti
      ? `卫星数据源 <span class="hint">（多日平均仅支持单选）</span>`
      : `卫星数据源 <span class="hint">（可多选，提升低温中心捕获率）</span>`;

    $("labelZenith").textContent = isMulti ? "可选观测角阈值 (°)" : "最大 sensor_zenith (°)";
    $("btnSubmit").querySelector(".btn-text").textContent = isMulti ? "计算多日平均亮温" : "查询夜间亮温";

    // Switch satellite inputs between checkbox (multi) and radio (single)
    const inputs = Array.from(document.querySelectorAll('input[name="satellite"]'));
    let firstChecked = inputs.find((el) => el.checked)?.value || "noaa20";
    inputs.forEach((el) => {
      el.type = isMulti ? "radio" : "checkbox";
      if (isMulti) {
        el.checked = (el.value === firstChecked);
      }
    });
    if (!isMulti) {
      updateToggleAllSatsLabel();
    }
  }

  function parseCoordPair(raw) {
    if (!raw) return null;
    const text = raw.trim().replace(/，/g, ",").replace(/[°]/g, "");
    const parts = text.split(/[,\s;/]+/).filter(Boolean);
    if (parts.length < 2) return null;
    const lat = Number(parts[0]);
    const lon = Number(parts[1]);
    if (!Number.isFinite(lat) || !Number.isFinite(lon)) return null;
    if (lat < -90 || lat > 90 || lon < -180 || lon > 180) return null;
    return { lat, lon };
  }

  function showError(message, title = "查询失败") {
    $("errorTitle").textContent = title;
    $("errorMessage").textContent = message;
    $("errorBanner").classList.remove("hidden");
  }

  function clearError() {
    $("errorBanner").classList.add("hidden");
  }

  function setLoading(isLoading) {
    $("btnSubmit").disabled = isLoading;
    $("btnSubmit").querySelector(".btn-text").textContent = isLoading
      ? (queryMode === "multiday" ? "正在并行计算多日平均…" : "正在查询并下载分析…")
      : (queryMode === "multiday" ? "计算多日平均亮温" : "查询夜间亮温");

    const bar = $("progressBarFill");
    if (isLoading) {
      if (systemNetworkPollTimer) {
        clearInterval(systemNetworkPollTimer);
        systemNetworkPollTimer = null;
      }
      clearError();
      $("emptyState").classList.add("hidden");
      $("resultsContainer").classList.add("hidden");
      $("multidayResultsContainer").classList.add("hidden");
      $("loadingCard").classList.remove("hidden");
      $("loadingProgressText").textContent = "";
      if (bar) {
        bar.className = "progress-indeterminate";
        bar.style.width = "";
      }
      loadingStartMs = Date.now();
      $("loadingElapsed").textContent = "0s";
      elapsedTimer = setInterval(() => {
        const sec = Math.floor((Date.now() - loadingStartMs) / 1000);
        $("loadingElapsed").textContent = `${sec}s`;
      }, 1000);
    } else {
      $("loadingCard").classList.add("hidden");
      if (elapsedTimer) {
        clearInterval(elapsedTimer);
        elapsedTimer = null;
      }
      if (pollTimer) {
        clearTimeout(pollTimer);
        pollTimer = null;
      }
      if (systemNetworkPollTimer) {
        clearInterval(systemNetworkPollTimer);
        systemNetworkPollTimer = null;
      }
    }
  }

  async function startSystemNetworkPolling() {
    try {
      const first = await fetch("/api/system-network");
      const initial = (await first.json()).counters;
      if (!first.ok || !initial) return;
      const refresh = async () => {
        try {
          const response = await fetch("/api/system-network");
          const current = (await response.json()).counters;
          if (!response.ok || !current) return;
          const received = Math.max(0, Number(current.received_bytes) - Number(initial.received_bytes));
          const sent = Math.max(0, Number(current.sent_bytes) - Number(initial.sent_bytes));
          updateLoadingProgress({}, { received_bytes: received, sent_bytes: sent, total_bytes: received + sent });
        } catch {
          // Keep displaying the last successful system counter sample.
        }
      };
      await refresh();
      systemNetworkPollTimer = setInterval(refresh, 1000);
    } catch {
      updateLoadingProgress({}, null);
    }
  }

  function updateLoadingProgress(prog, systemTraffic) {
    prog = prog || {};
    if (prog.message) {
      $("loadingSubtitle").textContent = prog.message;
    }
    const bar = $("progressBarFill");
    const done = Number(prog.completed_passes || 0);
    const total = Number(prog.total_passes || 0);
    if (bar && total > 0) {
      const pct = Math.max(3, Math.min(100, (done / total) * 100));
      bar.className = "progress-determinate";
      bar.style.width = `${pct.toFixed(1)}%`;
    }
    const projectText = total > 0
      ? `项目读取 ${fmtNum(prog.downloaded_mb, 2)} MB · 轨次 ${done}/${total}`
      : "项目读取量统计中";
    const systemText = systemTraffic
      ? `整机网卡累计 ${formatBytes(systemTraffic.total_bytes)}（收 ${formatBytes(systemTraffic.received_bytes)} / 发 ${formatBytes(systemTraffic.sent_bytes)}）`
      : "整机网卡累计暂不可用";
    $("loadingProgressText").textContent = ` · ${projectText} · ${systemText}`;
  }

  // -------------------- Health / Auth status --------------------

  async function copyTextToClipboard(text, btnEl) {
    if (!text) return;
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      const ta = document.createElement("textarea");
      ta.value = text;
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      ta.remove();
    }
    if (btnEl) {
      const orig = btnEl.textContent;
      btnEl.textContent = "已复制";
      setTimeout(() => { btnEl.textContent = orig; }, 1200);
    }
  }

  function formatBytes(bytes) {
    const b = Number(bytes || 0);
    if (b < 1024) return `${b} B`;
    if (b < 1024 * 1024) return `${(b / 1024).toFixed(1)} KB`;
    return `${(b / 1024 / 1024).toFixed(2)} MB`;
  }

  function formatTrafficStats(traffic) {
    if (!traffic) return "--";
    const total = Number(traffic.bytes_downloaded || 0);
    const hasBreakdown = traffic.range_payload_bytes !== undefined
      || traffic.full_file_download_bytes !== undefined;
    if (!hasBreakdown) return `传输 ${formatBytes(total)}`;
    const range = Number(traffic.range_payload_bytes || 0);
    const rangeFailed = Number(traffic.range_failed_bytes || 0);
    const rangeRetry = Number(traffic.range_retry_bytes || 0);
    const fullFiles = Number(traffic.full_file_download_bytes || 0);
    const retriesText = rangeRetry > 0 ? ` · 重试/失败响应 ${formatBytes(rangeRetry)}` : "";
    const fallbackText = Number(traffic.fallback_passes || 0) > 0
      ? ` · 回退 ${traffic.fallback_passes} 轨`
      : "";
    const requestText = Number(traffic.range_request_attempts || 0) > 0
      ? ` · Range 请求 ${traffic.range_request_attempts} 次`
      : "";
    const baseline = Number(traffic.full_size_bytes || 0) > 0
      ? ` / 文件本体合计 ${formatBytes(traffic.full_size_bytes)}`
      : "";
    return `实收传输 ${formatBytes(total)}${baseline}（Range ${formatBytes(range)}，整文件 ${formatBytes(fullFiles)}；失败 Range ${formatBytes(rangeFailed)}${retriesText}${fallbackText}${requestText}）`;
  }

  async function checkHealth() {
    const badge = $("authBadge");
    try {
      const resp = await fetch("/api/health");
      const data = await resp.json();
      if (data.credentials_configured) {
        badge.textContent = `Earthdata 凭据已就绪 (${data.credential_source})`;
        badge.className = "status-pill status-ok";
      } else {
        badge.textContent = "未检测到 Earthdata 凭据";
        badge.className = "status-pill status-warn";
      }
      if ($("dbSizeHint") && data.db_size_bytes !== undefined) {
        $("dbSizeHint").textContent = `历史 ${data.history_count ?? 0} 条 · DB ${formatBytes(data.db_size_bytes)}`;
      }
      if ($("patchCacheHint") && data.patch_cache_count !== undefined) {
        $("patchCacheHint").textContent = `补丁缓存：${data.patch_cache_count} 轨 · ${formatBytes(data.patch_cache_size_bytes)}`;
      }
    } catch {
      badge.textContent = "服务状态未知";
      badge.className = "status-pill status-muted";
    }
  }

  // -------------------- Paste coord splitter --------------------

  function applyCoordSplit(rawText) {
    const parsed = parseCoordPair(rawText);
    if (!parsed) {
      showError("无法识别坐标格式，请粘贴类似 “62.0355, 129.6755” 的纬度与经度。", "坐标解析失败");
      return false;
    }
    clearError();
    $("inputLat").value = parsed.lat;
    $("inputLon").value = parsed.lon;
    return true;
  }

  // -------------------- Render Results --------------------

  function renderResult(data) {
    if (data && data.query_type === "multiday") {
      renderMultidayResult(data);
      return;
    }
    currentResult = data;
    $("emptyState").classList.add("hidden");
    $("multidayResultsContainer").classList.add("hidden");
    $("resultsContainer").classList.remove("hidden");

    const q = data.query || {};
    const rec = data.recommended || null;
    const passes = data.passes || [];
    const heroCard = $("recommendedCard");

    const sourceLabel = data.source_used === "nrt"
      ? "NRT 近实时"
      : data.source_used === "archive"
        ? "Archive 归档"
        : data.source_used === "archive+nrt" || data.source_used === "nrt+archive"
          ? "NRT + Archive 混合"
          : (data.source_used || "未知来源");

    const queriedSats = (q.satellites && q.satellites.length)
      ? q.satellites
      : (data.satellites_used && data.satellites_used.length ? data.satellites_used : ["noaa20"]);
    $("metaSatellites").textContent = queriedSats.map((s) => satLabel(s)).join(" / ");

    $("recSourceBadge").textContent = sourceLabel;
    $("recDateBadge").textContent = `UTC ${q.date || "--"}`;

    $("metaCoord").textContent = `${fmtNum(q.lat, 4)}, ${fmtNum(q.lon, 4)}`;
    $("metaMode").textContent = q.mode || "--";
    $("metaZenith").textContent = `< ${fmtNum(q.max_zenith, 1)}°`;
    const tr = data.traffic || null;
    $("metaTraffic").textContent = tr
      ? `${formatTrafficStats(tr)}${tr.cache_hits ? ` · 缓存命中 ${tr.cache_hits} 轨` : ""}`
      : "--";
    const prodsBySat = data.products_by_satellite || null;
    if (prodsBySat && Object.keys(prodsBySat).length > 0) {
      $("metaProducts").textContent = Object.entries(prodsBySat)
        .map(([sid, pr]) => `${satLabel(sid)}:${pr.l1b}/${pr.geo}`)
        .join(" · ");
    } else {
      const prod = data.products_used || {};
      $("metaProducts").textContent = prod.l1b
        ? `${prod.l1b} / ${prod.geo}`
        : "--";
    }
    $("metaPassCount").textContent = `${passes.length} 轨`;

    const warningsBox = $("warningsBox");
    const warns = Array.isArray(data.warnings) ? data.warnings.filter(Boolean) : [];
    if (warns.length > 0) {
      warningsBox.textContent = `提示：\n${warns.map((w) => `• ${w}`).join("\n")}`;
      warningsBox.classList.remove("hidden");
    } else {
      warningsBox.classList.add("hidden");
    }

    const recSatBadge = $("recSatBadge");
    const recQualityBadge = $("recQualityBadge");
    if (rec) {
      heroCard.className = "card hero-card state-clear";
      $("recStatusBadge").className = "badge badge-ok";
      $("recStatusBadge").textContent = "已选出最优夜间轨次";
      recSatBadge.textContent = satLabel(rec.satellite, rec.satellite_label);
      recSatBadge.className = `badge ${satBadgeClass(rec.satellite)}`;
      applyQualityBadge(recQualityBadge, rec.center_qf_is_good, rec.center_qf_flags, rec.center_uncert_pct);
      $("recTitle").textContent = "推荐 Band I5 原始亮温";
      $("recTempC").textContent = fmtNum(rec.center_bt_c, 2);
      $("recTempK").textContent = fmtNum(rec.center_bt_k, 2);
      $("recUtc").textContent = (rec.overpass_utc || "--").replace("T", " ").replace(".000Z", "Z");
      $("recZenith").textContent = fmtNum(rec.sensor_zenith_deg, 2, "°");
      $("recMedian").textContent = rec.window_median_c !== null && rec.window_median_c !== undefined
        ? `${fmtNum(rec.window_median_c, 2)}°C`
        : "--";
      $("recDistance").textContent = fmtNum(rec.geo_distance_km, 2, " km");
      $("recReason").textContent = rec.selection_reason || data.summary_message || "--";
      $("recMetricsWrap").classList.remove("hidden");
    } else if (passes.length > 0) {
      heroCard.className = "card hero-card state-warn";
      recSatBadge.className = "badge hidden";
      recQualityBadge.className = "badge hidden";
      $("recStatusBadge").className = "badge badge-warn";
      $("recStatusBadge").textContent =
        data.status === "zenith_exceeded"
          ? "观测角超出阈值"
          : (data.status === "all_cloudy" ? "旧版判云记录" : "无符合条件推荐轨次");
      $("recTitle").textContent = "未自动推荐中心像元亮温";
      $("recTempC").textContent = "--";
      $("recTempK").textContent = "--";
      $("recUtc").textContent = "--";
      $("recZenith").textContent = "--";
      $("recMedian").textContent = "--";
      $("recDistance").textContent = "--";
      $("recReason").textContent = data.summary_message || "请查看下方全部轨次明细及窗口最低亮温。";
      $("recMetricsWrap").classList.add("hidden");
    } else {
      heroCard.className = "card hero-card state-empty";
      recSatBadge.className = "badge hidden";
      recQualityBadge.className = "badge hidden";
      $("recStatusBadge").className = "badge badge-muted";
      $("recStatusBadge").textContent = "无过境数据";
      $("recTitle").textContent = "当日未命中配对夜间轨次";
      $("recReason").textContent = data.summary_message || "指定日期和位置未检索到完整的夜间过境数据。";
      $("recMetricsWrap").classList.add("hidden");
    }

    // Highlight absolute coldest & warmest extreme pixels across ALL queried passes/satellites
    const extremesGrid = $("extremesGrid");
    const coldestBox = $("coldestBox");
    const warmestBox = $("warmestBox");
    const validMinPasses = passes.filter(
      (p) => !p.error && p.window_min_c !== null && p.window_min_c !== undefined
    );
    const coldestPass = validMinPasses.length > 0
      ? validMinPasses.reduce((a, b) => (Number(a.window_min_c) <= Number(b.window_min_c) ? a : b))
      : null;

    const validMaxPasses = passes.filter(
      (p) => !p.error && p.window_max_c !== null && p.window_max_c !== undefined
    );
    const warmestPass = validMaxPasses.length > 0
      ? validMaxPasses.reduce((a, b) => (Number(a.window_max_c) >= Number(b.window_max_c) ? a : b))
      : null;

    if (coldestPass) {
      const minLat = coldestPass.window_min_lat;
      const minLon = coldestPass.window_min_lon;
      const hasCoord = minLat !== null && minLat !== undefined && minLon !== null && minLon !== undefined;
      const coordText = hasCoord ? `${fmtNum(minLat, 5)}, ${fmtNum(minLon, 5)}` : "无坐标";
      const minZen = coldestPass.window_min_sensor_zenith_deg ?? coldestPass.sensor_zenith_deg;

      coldestBox.classList.remove("hidden");
      $("coldestTitle").textContent = passes.length > 1
        ? `全部轨次最低亮温（半径 ${fmtNum(coldestPass.window_radius_km ?? q.window_radius_km ?? 2.5, 1)} km）`
        : `窗口最低亮温（半径 ${fmtNum(coldestPass.window_radius_km ?? q.window_radius_km ?? 2.5, 1)} km）`;
      $("coldestSatBadge").textContent = satLabel(coldestPass.satellite, coldestPass.satellite_label);
      $("coldestSatBadge").className = `badge ${satBadgeClass(coldestPass.satellite)}`;
      applyQualityBadge($("coldestQualityBadge"), coldestPass.window_min_qf_is_good, coldestPass.window_min_qf_flags, coldestPass.window_min_uncert_pct);
      $("coldestTempC").textContent = fmtNum(coldestPass.window_min_c, 2);
      $("coldestTempK").textContent = fmtNum(coldestPass.window_min_k, 2);
      $("coldestCoord").textContent = coordText;
      $("btnCopyColdest").dataset.coord = hasCoord ? `${Number(minLat).toFixed(5)}, ${Number(minLon).toFixed(5)}` : "";
      $("btnCopyColdest").classList.toggle("hidden", !hasCoord);

      const utcC = (coldestPass.overpass_utc || "--").replace("T", " ").replace(/\.000Z$/, "Z");
      const zenNoteC = coldestPass.zenith_exceeded ? " (超观测角)" : "";
      $("coldestMeta").textContent = `距目标 ${fmtNum(coldestPass.window_min_distance_km, 2)} km · 观测角 ${fmtNum(minZen, 1)}°${zenNoteC} · ${utcC}`;
    } else {
      coldestBox.classList.add("hidden");
    }

    if (warmestPass) {
      const maxLat = warmestPass.window_max_lat;
      const maxLon = warmestPass.window_max_lon;
      const hasCoord = maxLat !== null && maxLat !== undefined && maxLon !== null && maxLon !== undefined;
      const coordText = hasCoord ? `${fmtNum(maxLat, 5)}, ${fmtNum(maxLon, 5)}` : "无坐标";
      const maxZen = warmestPass.window_max_sensor_zenith_deg ?? warmestPass.sensor_zenith_deg;

      warmestBox.classList.remove("hidden");
      $("warmestTitle").textContent = passes.length > 1
        ? `全部轨次最高亮温（半径 ${fmtNum(warmestPass.window_radius_km ?? q.window_radius_km ?? 2.5, 1)} km）`
        : `窗口最高亮温（半径 ${fmtNum(warmestPass.window_radius_km ?? q.window_radius_km ?? 2.5, 1)} km）`;
      $("warmestSatBadge").textContent = satLabel(warmestPass.satellite, warmestPass.satellite_label);
      $("warmestSatBadge").className = `badge ${satBadgeClass(warmestPass.satellite)}`;
      applyQualityBadge($("warmestQualityBadge"), warmestPass.window_max_qf_is_good, warmestPass.window_max_qf_flags, warmestPass.window_max_uncert_pct);
      $("warmestTempC").textContent = fmtNum(warmestPass.window_max_c, 2);
      $("warmestTempK").textContent = fmtNum(warmestPass.window_max_k, 2);
      $("warmestCoord").textContent = coordText;
      $("btnCopyWarmest").dataset.coord = hasCoord ? `${Number(maxLat).toFixed(5)}, ${Number(maxLon).toFixed(5)}` : "";
      $("btnCopyWarmest").classList.toggle("hidden", !hasCoord);

      const utcW = (warmestPass.overpass_utc || "--").replace("T", " ").replace(/\.000Z$/, "Z");
      const zenNoteW = warmestPass.zenith_exceeded ? " (超观测角)" : "";
      $("warmestMeta").textContent = `距目标 ${fmtNum(warmestPass.window_max_distance_km, 2)} km · 观测角 ${fmtNum(maxZen, 1)}°${zenNoteW} · ${utcW}`;
    } else {
      warmestBox.classList.add("hidden");
    }

    extremesGrid.classList.toggle("hidden", !coldestPass && !warmestPass);

    // Passes table
    const tbody = $("passesTableBody");
    tbody.innerHTML = "";

    if (passes.length === 0) {
      const tr = document.createElement("tr");
      tr.innerHTML = `<td colspan="8" style="text-align:center;color:#708299;padding:24px;">当日无配对夜间轨次</td>`;
      tbody.appendChild(tr);
    } else {
      passes.forEach((p, idx) => {
        const isRec = Boolean(p.is_recommended);
        const tr = document.createElement("tr");
        tr.className = `pass-row${isRec ? " is-recommended" : ""}`;
        tr.dataset.idx = String(idx);

        const utcShort = (p.overpass_utc || "--").replace("T", " ").replace(/\.000Z$/, "Z");
        const granuleShort = p.l1b_granule_id || p.pair_key || "--";

        const tags = [];
        if (isRec) tags.push(`<span class="badge badge-ok">已推荐 #1</span>`);
        if (p.zenith_exceeded) tags.push(`<span class="badge badge-muted">超观测角</span>`);
        if (p.center_bt_c === null || p.center_bt_c === undefined) {
          tags.push(`<span class="badge badge-warn">中心缺测</span>`);
        }
        if (p.error) tags.push(`<span class="badge badge-err">读取异常</span>`);
        const hasQfIssue = (
          p.center_qf_is_good === false
          || p.window_min_qf_is_good === false
          || p.window_max_qf_is_good === false
        );
        if (hasQfIssue) {
          tags.push(`<span class="badge badge-warn" title="展开详情查看 I05_quality_flags">含质量异常旗标</span>`);
        } else if (p.center_qf_is_good === true && p.window_min_qf_is_good === true && p.window_max_qf_is_good === true) {
          tags.push(`<span class="badge badge-outline" title="中心与极值像元 I05_quality_flags 均为 0">像元正常</span>`);
        }
        if (tags.length === 0) tags.push(`<span class="badge badge-outline">可用</span>`);

        const hasMinCoord = p.window_min_lat !== null && p.window_min_lat !== undefined && p.window_min_lon !== null && p.window_min_lon !== undefined;
        const minCoordStr = hasMinCoord ? `${fmtNum(p.window_min_lat, 4)}, ${fmtNum(p.window_min_lon, 4)}` : "--";
        const minTempStr = (p.window_min_c !== null && p.window_min_c !== undefined)
          ? `${fmtNum(p.window_min_c, 2)}°C`
          : "--";
        const winSub = `中位 ${fmtNum(p.window_median_c, 2)}°C · std ${fmtNum(p.window_std_k, 2)} K`;

        const hasMaxCoord = p.window_max_lat !== null && p.window_max_lat !== undefined && p.window_max_lon !== null && p.window_max_lon !== undefined;
        const maxCoordStr = hasMaxCoord ? `${fmtNum(p.window_max_lat, 4)}, ${fmtNum(p.window_max_lon, 4)}` : "--";
        const maxTempStr = (p.window_max_c !== null && p.window_max_c !== undefined)
          ? `${fmtNum(p.window_max_c, 2)}°C`
          : "--";
        const maxSub = (p.window_max_k !== null && p.window_max_k !== undefined)
          ? `${fmtNum(p.window_max_k, 2)} K · 距 ${fmtNum(p.window_max_distance_km, 2)} km`
          : "--";

        const cmm = p.center_minus_median_k;
        const cmmText = fmtSigned(cmm, 2, " K");

        tr.innerHTML = `
          <td>
            <div style="margin-bottom:3px;"><span class="badge ${satBadgeClass(p.satellite)}">${escapeHtml(satLabel(p.satellite, p.satellite_label))}</span></div>
            <span class="mono">${escapeHtml(utcShort)}</span>
            <span class="sub-val">${escapeHtml(p.pair_key || "")}</span>
          </td>
          <td>
            <span class="granule-short" title="${escapeHtml(granuleShort)}">${escapeHtml(granuleShort)}</span>
            <span class="sub-val">距目标 ${fmtNum(p.geo_distance_km, 2)} km</span>
          </td>
          <td class="mono">${fmtNum(p.sensor_zenith_deg, 2)}°</td>
          <td>
            <strong class="mono">${fmtNum(p.center_bt_c, 2)}°C</strong>
            <span class="sub-val">${fmtNum(p.center_bt_k, 2)} K</span>
          </td>
          <td>
            <strong class="mono">${escapeHtml(minTempStr)}</strong>
            <span class="sub-val">坐标 ${escapeHtml(minCoordStr)}</span>
            <span class="sub-val">${escapeHtml(winSub)}</span>
          </td>
          <td>
            <strong class="mono">${escapeHtml(maxTempStr)}</strong>
            <span class="sub-val">坐标 ${escapeHtml(maxCoordStr)}</span>
            <span class="sub-val">${escapeHtml(maxSub)}</span>
          </td>
          <td class="mono">${escapeHtml(cmmText)}</td>
          <td><div class="tag-stack">${tags.join("")}</div></td>
        `;

        // Expandable detail row
        const detailTr = document.createElement("tr");
        detailTr.className = "detail-row hidden";

        detailTr.innerHTML = `
          <td colspan="8">
            <div class="detail-grid">
              <div class="detail-box">
                <h4>配对 Granule ID</h4>
                <p><strong>卫星 / 来源:</strong> <span class="badge ${satBadgeClass(p.satellite)}">${escapeHtml(satLabel(p.satellite, p.satellite_label))}</span> <span class="mono">${escapeHtml(p.source_used || data.source_used || "--")}</span></p>
                <p><strong>L1B:</strong> <span class="mono">${escapeHtml(p.l1b_granule_id || "--")}</span></p>
                <p><strong>GEO:</strong> <span class="mono">${escapeHtml(p.geo_granule_id || "--")}</span></p>
                <p><strong>原始 I05 索引:</strong> <span class="mono">${escapeHtml(p.center_raw_index ?? "--")}</span></p>
                <p><strong>读取方式 / 流量:</strong> <span class="mono">${escapeHtml(p.fetch_mode || "--")} · ${fmtNum(p.traffic_mb, 2)} MB / ${fmtNum(p.full_size_mb, 1)} MB</span></p>
              </div>
              <div class="detail-box">
                <h4>像元与窗口统计（含极值坐标）</h4>
                <p><strong>最低温像元:</strong> <span class="mono">${fmtNum(p.window_min_c, 2)}°C / ${fmtNum(p.window_min_k, 2)} K</span></p>
                <p><strong>最低温坐标:</strong> <span class="mono">${hasMinCoord ? `${fmtNum(p.window_min_lat, 5)}, ${fmtNum(p.window_min_lon, 5)}` : "--"}</span>${hasMinCoord ? `<button type="button" class="inline-copy-btn" data-coord="${fmtNum(p.window_min_lat, 5)}, ${fmtNum(p.window_min_lon, 5)}">复制</button>` : ""}</p>
                <p><strong>最低温距目标:</strong> ${fmtNum(p.window_min_distance_km, 3)} km · 观测角 ${fmtNum(p.window_min_sensor_zenith_deg ?? p.sensor_zenith_deg, 2)}°</p>
                <p><strong>最高温像元:</strong> <span class="mono">${fmtNum(p.window_max_c, 2)}°C / ${fmtNum(p.window_max_k, 2)} K</span></p>
                <p><strong>最高温坐标:</strong> <span class="mono">${hasMaxCoord ? `${fmtNum(p.window_max_lat, 5)}, ${fmtNum(p.window_max_lon, 5)}` : "--"}</span>${hasMaxCoord ? `<button type="button" class="inline-copy-btn" data-coord="${fmtNum(p.window_max_lat, 5)}, ${fmtNum(p.window_max_lon, 5)}">复制</button>` : ""}</p>
                <p><strong>最高温距目标:</strong> ${fmtNum(p.window_max_distance_km, 3)} km · 观测角 ${fmtNum(p.window_max_sensor_zenith_deg ?? p.sensor_zenith_deg, 2)}°</p>
                <p><strong>VJ103 最近像元:</strong> ${fmtNum(p.pixel_lat, 4)}, ${fmtNum(p.pixel_lon, 4)} (偏离 ${fmtNum(p.geo_distance_km, 3)} km)</p>
                <p><strong>窗口有效像元:</strong> ${escapeHtml(p.window_pixel_count ?? 0)} 个（半径 ${fmtNum(p.window_radius_km, 1)} km）</p>
                <p><strong>窗口范围 (K):</strong> min ${fmtNum(p.window_min_k, 2)} / median ${fmtNum(p.window_median_k, 2)} / max ${fmtNum(p.window_max_k, 2)} / std ${fmtNum(p.window_std_k, 2)}</p>
              </div>
              <div class="detail-box">
                <h4>筛选、质量旗标与不确定度</h4>
                <p><strong>观测角阈值状态:</strong> ${p.zenith_exceeded ? `超出阈值 (≥ ${fmtNum(q.max_zenith, 1)}°)` : "阈值内"}</p>
                <p><strong>中心像元质量:</strong> <span class="mono">${escapeHtml(formatQualityLine(p.center_qf_value, p.center_qf_is_good, p.center_qf_flags, p.center_uncert_index, p.center_uncert_pct))}</span></p>
                <p><strong>最低温像元质量:</strong> <span class="mono">${escapeHtml(formatQualityLine(p.window_min_qf_value, p.window_min_qf_is_good, p.window_min_qf_flags, p.window_min_uncert_index, p.window_min_uncert_pct))}</span></p>
                <p><strong>最高温像元质量:</strong> <span class="mono">${escapeHtml(formatQualityLine(p.window_max_qf_value, p.window_max_qf_is_good, p.window_max_qf_flags, p.window_max_uncert_index, p.window_max_uncert_pct))}</span></p>
                <p><strong>窗口异常旗标像元:</strong> ${p.window_bad_qf_count !== null && p.window_bad_qf_count !== undefined ? `${escapeHtml(p.window_bad_qf_count)} / ${escapeHtml(p.window_pixel_count ?? 0)} 个` : "--"}</p>
                ${p.selection_reason ? `<p><strong>排序说明:</strong> ${escapeHtml(p.selection_reason)}</p>` : `<p>未入选推荐（见观测角阈值或中心缺测状态）。</p>`}
                ${p.error ? `<p style="color:#b42318;"><strong>错误:</strong> ${escapeHtml(p.error)}</p>` : ""}
              </div>
            </div>
          </td>
        `;

        detailTr.querySelectorAll(".inline-copy-btn").forEach((btn) => {
          btn.addEventListener("click", (ev) => {
            ev.stopPropagation();
            copyTextToClipboard(btn.dataset.coord, btn);
          });
        });

        tr.addEventListener("click", () => {
          detailTr.classList.toggle("hidden");
        });

        tbody.appendChild(tr);
        tbody.appendChild(detailTr);
      });
    }

    // Metadata
    const schemaInfo = {
      source_used: data.source_used,
      sources_by_satellite: data.sources_by_satellite || null,
      satellites_used: data.satellites_used || null,
      products_by_satellite: data.products_by_satellite || null,
      products_used: data.products_used,
      traffic: data.traffic || null,
      files_kept: data.files_kept,
      cleaned_files_count: data.cleaned_files_count,
      warnings: data.warnings || [],
    };
    $("schemaMetaContent").textContent = JSON.stringify(schemaInfo, null, 2);
    if (!heatmapDrilldownPending) {
      heatmapViewStack = [];
      coordinateMatchFocus = null;
    }
    if (data.single_heatmap?.grid_cells?.length) {
      renderHeatmap(data.single_heatmap.grid_shape, data.single_heatmap.grid_cells, {
        gridId: "singleHeatmapGrid",
        legendId: "singleHeatmapLegend",
        tooltipId: "singleHeatmapTooltip",
        cardId: "singleHeatmapCard",
        breadcrumbId: "singleHeatmapBreadcrumb",
        backId: "singleHeatmapBackBtn",
      });
    }
  }

  // -------------------- Multi-day Rendering --------------------

  function tempToColor(val, minVal, maxVal) {
    const span = Math.max(0.01, maxVal - minVal);
    const t = Math.max(0, Math.min(1, (val - minVal) / span));
    // Palette: deep blue -> cyan -> yellow -> orange -> red
    const stops = [
      [0.0, [29, 78, 216]],
      [0.3, [6, 182, 212]],
      [0.58, [253, 224, 71]],
      [0.82, [249, 115, 22]],
      [1.0, [185, 28, 28]],
    ];
    for (let i = 0; i < stops.length - 1; i++) {
      const [t0, c0] = stops[i];
      const [t1, c1] = stops[i + 1];
      if (t >= t0 && t <= t1) {
        const f = (t - t0) / (t1 - t0);
        const r = Math.round(c0[0] + (c1[0] - c0[0]) * f);
        const g = Math.round(c0[1] + (c1[1] - c0[1]) * f);
        const b = Math.round(c0[2] + (c1[2] - c0[2]) * f);
        return `rgb(${r}, ${g}, ${b})`;
      }
    }
    return "rgb(185, 28, 28)";
  }

  function renderHeatmap(gridShape, cells, options = {}) {
    activeHeatmapGridId = options.gridId || "mdHeatmapGrid";
    activeHeatmapCardId = options.cardId || "heatmapCard";
    const container = $(activeHeatmapGridId);
    const legend = $(options.legendId || "heatmapLegend");
    const tooltip = $(options.tooltipId || "mdHeatmapTooltip");
    pinnedHeatmapCell = null;
    selectedHeatmapCell = null;
    tooltip.classList.add("hidden");
    tooltip.classList.remove("coordinate-match-tooltip");
    container.innerHTML = "";

    const rows = gridShape?.[0] || 0;
    const cols = gridShape?.[1] || 0;
    if (!rows || !cols || !Array.isArray(cells) || !cells.length) {
      legend.innerHTML = "";
      return;
    }

    let minVal = Infinity;
    let maxVal = -Infinity;
    for (const c of cells) {
      const v = Number(c.mean_bt_c);
      if (c.mean_bt_c !== null && c.mean_bt_c !== undefined && Number.isFinite(v)) {
        if (v < minVal) minVal = v;
        if (v > maxVal) maxVal = v;
      }
    }
    if (!Number.isFinite(minVal)) { minVal = -50; maxVal = -20; }

    legend.innerHTML = `<span>${fmtNum(minVal, 1)}°C</span><span class="hm-legend-bar"></span><span>${fmtNum(maxVal, 1)}°C</span>`;

    const cellMap = new Map();
    const elementMap = new Map();
    cells.forEach((c) => cellMap.set(`${c.row},${c.col}`, c));
    const nativePixelSpacing = Number(currentResult?.grid_spacing_km ?? currentResult?.single_heatmap?.grid_spacing_km ?? 0) <= 0.3751;
    const isDetailView = nativePixelSpacing && rows * cols <= 100 * 100;
    const canZoom = ["multiday", "single"].includes(currentResult?.query_type) && !isDetailView;

    const px = cols > 35 ? 12 : (cols > 23 ? 18 : 26);
    container.style.gridTemplateColumns = `repeat(${cols}, ${px}px)`;

    for (let r = rows - 1; r >= 0; r--) {
      for (let c = 0; c < cols; c++) {
        const div = document.createElement("div");
        div.style.width = `${px}px`;
        div.style.height = `${px}px`;
        const info = cellMap.get(`${r},${c}`);
        if (info) div._heatmapInfo = info;
        if (!info) {
          div.className = "hm-cell hm-outside";
        } else if (info.mean_bt_c === null || info.mean_bt_c === undefined) {
          div.className = "hm-cell hm-nodata";
          div.textContent = "·";
        } else {
          div.className = "hm-cell";
          div.style.background = tempToColor(Number(info.mean_bt_c), minVal, maxVal);
          if (info.is_coldest && info.is_warmest) {
            div.classList.add("hm-coldest", "hm-warmest");
            div.textContent = "▲▼";
          } else if (info.is_coldest) {
            div.classList.add("hm-coldest");
            div.textContent = "▼";
          } else if (info.is_warmest) {
            div.classList.add("hm-warmest");
            div.textContent = "▲";
          } else if (info.is_center) {
            div.classList.add("hm-center");
            div.textContent = "●";
          }
          const showInfo = (ev, pinned) => {
            const annotationNames = div._heatmapAnnotations || [];
            const singleView = currentResult?.query_type === "single";
            const role = info.is_coldest
              ? (singleView ? " [最冷]" : " [平均最低]")
              : (info.is_warmest ? (singleView ? " [最热]" : " [平均最高]") : (info.is_center ? " [中心]" : ""));
            const details = escapeHtml(
              `${fmtNum(info.mean_bt_c, 2)}°C${role}\n` +
              `${info.satellite_label ? `卫星 ${info.satellite_label} · 轨次 ${info.pair_key || "--"}\n` : ""}` +
              `(${fmtNum(info.lat, 5)}, ${fmtNum(info.lon, 5)})\n` +
              `距中心 ${fmtNum(info.distance_km, 2)} km · 有效 ${info.valid_days} 天\n` +
              `${currentResult?.query_type === "single" ? "单日网格点亮温" : "网格点多日均温"} · 间距 ${fmtNum(currentResult?.grid_spacing_km ?? currentResult?.single_heatmap?.grid_spacing_km, 3)} km`
            );
            tooltip.classList.toggle("heatmap-annotation-tooltip", annotationNames.length > 0);
            tooltip.innerHTML = `${annotationNames.length ? `<div class="annotation-tooltip-name">${annotationNames.map((a) => escapeHtml(a.name)).join("<br>")}</div>` : ""}<div class="heatmap-tooltip-text">${details}</div>${canZoom ? `<button type="button" class="btn-link heatmap-zoom-btn">查看此处细节</button>` : ""}`;
            tooltip.classList.remove("hidden");
            if (annotationNames.length) {
              const rect = div.getBoundingClientRect();
              const left = Math.max(12, Math.min(rect.left + rect.width / 2 - tooltip.offsetWidth / 2, window.innerWidth - tooltip.offsetWidth - 12));
              let top = rect.top - tooltip.offsetHeight - 17;
              tooltip.classList.toggle("annotation-tooltip-arrow-top", top < 12);
              if (top < 12) top = Math.min(window.innerHeight - tooltip.offsetHeight - 12, rect.bottom + 17);
              tooltip.style.left = `${left}px`;
              tooltip.style.top = `${Math.max(12, top)}px`;
              tooltip.style.setProperty("--annotation-tip-x", `${Math.max(18, Math.min(tooltip.offsetWidth - 18, rect.left + rect.width / 2 - left))}px`);
            } else {
              tooltip.classList.remove("annotation-tooltip-arrow-top");
              const left = Math.min(ev.clientX + 12, window.innerWidth - tooltip.offsetWidth - 12);
              const top = Math.min(ev.clientY + 12, window.innerHeight - tooltip.offsetHeight - 12);
              tooltip.style.left = `${Math.max(12, left)}px`;
              tooltip.style.top = `${Math.max(12, top)}px`;
            }
            if (pinned) pinnedHeatmapCell = div;
          };
          div.addEventListener("click", (ev) => {
            ev.stopPropagation();
            if (pinnedHeatmapCell === div) {
              pinnedHeatmapCell = null;
              selectedHeatmapCell = null;
              tooltip.classList.add("hidden");
            } else {
              tooltip.classList.remove("coordinate-match-tooltip");
              selectedHeatmapCell = info;
              showInfo(ev, true);
              const zoomButton = tooltip.querySelector(".heatmap-zoom-btn");
              if (zoomButton) zoomButton.addEventListener("click", (zoomEv) => {
                zoomEv.stopPropagation();
                zoomIntoHeatmapCell(selectedHeatmapCell);
              });
            }
          });
          div.addEventListener("mouseenter", (ev) => {
            if (!pinnedHeatmapCell) showInfo(ev, false);
          });
          div.addEventListener("mouseleave", () => {
            if (!pinnedHeatmapCell) tooltip.classList.add("hidden");
          });
        }
        container.appendChild(div);
        if (info) elementMap.set(`${r},${c}`, div);
      }
    }
    if (coordinateMatchFocus) {
      let matchInfo = null;
      let matchElement = null;
      let best = Infinity;
      for (const info of cells) {
        const dy = (Number(info.lat) - coordinateMatchFocus.pixelLat) * 111.32;
        const dx = (((Number(info.lon) - coordinateMatchFocus.pixelLon + 540) % 360) - 180) * 111.32 * Math.cos(coordinateMatchFocus.pixelLat * Math.PI / 180);
        const d2 = dx * dx + dy * dy;
        if (d2 < best) {
          best = d2;
          matchInfo = info;
          matchElement = elementMap.get(`${info.row},${info.col}`);
        }
      }
      if (matchInfo && matchElement && best < 0.02) {
        matchElement.classList.add("hm-coordinate-match");
        matchElement.textContent = "⌖";
        const rect = matchElement.getBoundingClientRect();
        const matchTempLabel = currentResult?.query_type === "single" ? "单日亮温" : "多日平均亮温";
        const matchDaysLine = currentResult?.query_type === "single"
          ? `卫星：${matchInfo.satellite_label || "--"} · 轨次：${matchInfo.pair_key || "--"}`
          : `有效天数：${matchInfo.valid_days}/${currentResult?.query?.total_days ?? "--"} 天`;
        tooltip.innerHTML = `<div class="coordinate-match-heading">坐标匹配像元</div><div class="heatmap-tooltip-text">输入坐标：(${fmtNum(coordinateMatchFocus.inputLat, 6)}, ${fmtNum(coordinateMatchFocus.inputLon, 6)})\n像元中心：(${fmtNum(matchInfo.lat, 5)}, ${fmtNum(matchInfo.lon, 5)})\n偏移：${fmtNum(Math.sqrt(best), 3)} km\n${matchTempLabel}：${fmtNum(matchInfo.mean_bt_c, 2)}°C\n${matchDaysLine}</div>`;
        tooltip.classList.add("coordinate-match-tooltip");
        tooltip.classList.remove("hidden");
        tooltip.style.left = `${Math.max(12, Math.min(rect.left + rect.width + 12, window.innerWidth - tooltip.offsetWidth - 12))}px`;
        tooltip.style.top = `${Math.max(12, Math.min(rect.top, window.innerHeight - tooltip.offsetHeight - 12))}px`;
        pinnedHeatmapCell = matchElement;
        selectedHeatmapCell = matchInfo;
      }
    }
    if (options.breadcrumbId) updateHeatmapNavigation(options.breadcrumbId, options.backId);
    else if (!options.gridId) updateHeatmapNavigation();
    const annotationToken = ++annotationRenderToken;
    void loadAnnotations(annotationToken);
  }

  function renderAnnotationList(items) {
    const list = $("annotationsList");
    if (!list) return;
    if (!items.length) {
      list.innerHTML = `<p class="empty-hint">暂无坐标注释。</p>`;
      return;
    }
    list.innerHTML = "";
    for (const item of items) {
      const el = document.createElement("div");
      el.className = "annotation-item";
      el.innerHTML = `
        <div class="annotation-item-top"><div><div class="annotation-item-name">${escapeHtml(item.name)}</div><div class="annotation-item-coordinate">${Number(item.lat).toFixed(6)}, ${Number(item.lon).toFixed(6)}</div></div>
        <div class="annotation-item-actions"><button type="button" class="btn-link annotation-edit">编辑</button><button type="button" class="btn-link btn-link-danger annotation-delete">删除</button></div></div>
        <div class="annotation-editor hidden"><input class="annotation-edit-name" type="text" maxlength="120" value="${escapeHtml(item.name)}" /><input class="annotation-edit-coord" type="text" value="${Number(item.lat)}, ${Number(item.lon)}" /><div class="annotation-editor-actions"><button type="button" class="btn btn-secondary btn-sm annotation-save">保存</button><button type="button" class="btn-link annotation-cancel">取消</button></div></div>`;
      el.querySelector(".annotation-edit").addEventListener("click", () => el.querySelector(".annotation-editor").classList.toggle("hidden"));
      el.querySelector(".annotation-cancel").addEventListener("click", () => el.querySelector(".annotation-editor").classList.add("hidden"));
      el.querySelector(".annotation-save").addEventListener("click", async () => {
        const name = el.querySelector(".annotation-edit-name").value.trim();
        const coord = parseCoordPair(el.querySelector(".annotation-edit-coord").value);
        if (!name || !coord) {
          showError("请填写名称和有效的“纬度, 经度”坐标。", "注释信息无效");
          return;
        }
        const response = await fetch(`/api/annotations/${item.id}`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name, ...coord }) });
        const result = await response.json();
        if (!response.ok) return showError(result.error || "保存注释失败。", "注释保存失败");
        clearError();
        await reloadAnnotationsAndHeatmap();
      });
      el.querySelector(".annotation-delete").addEventListener("click", async () => {
        if (!confirm(`确定要删除坐标注释“${item.name}”吗？`)) return;
        const response = await fetch(`/api/annotations/${item.id}`, { method: "DELETE" });
        if (response.ok) await reloadAnnotationsAndHeatmap();
      });
      list.appendChild(el);
    }
  }

  async function loadAnnotations(renderToken = null) {
    try {
      const response = await fetch("/api/annotations", { cache: "no-store" });
      if (!response.ok) return;
      const items = await response.json();
      heatmapAnnotations = Array.isArray(items) ? items : [];
      renderAnnotationList(heatmapAnnotations);
      if (renderToken !== null && renderToken === annotationRenderToken && ["multiday", "single"].includes(currentResult?.query_type)) {
        applyHeatmapAnnotations(heatmapAnnotations, renderToken);
      }
    } catch {
      // Keep the already rendered heatmap usable if local annotation loading fails.
    }
  }

  async function reloadAnnotationsAndHeatmap() {
    await loadAnnotations();
    if (["multiday", "single"].includes(currentResult?.query_type)) {
      if (currentResult.query_type === "single" && currentResult.single_heatmap) {
        renderHeatmap(currentResult.single_heatmap.grid_shape, currentResult.single_heatmap.grid_cells, {
          gridId: "singleHeatmapGrid", legendId: "singleHeatmapLegend", tooltipId: "singleHeatmapTooltip", cardId: "singleHeatmapCard",
          breadcrumbId: "singleHeatmapBreadcrumb", backId: "singleHeatmapBackBtn",
        });
      } else renderHeatmap(currentResult.grid_shape, currentResult.grid_cells);
    }
  }

  async function addHeatmapAnnotation() {
    const name = $("annotationName").value.trim();
    const coord = parseCoordPair($("annotationCoord").value);
    if (!name || !coord) {
      showError("请填写注释名称和有效的“纬度, 经度”坐标。", "注释信息无效");
      return;
    }
    const response = await fetch("/api/annotations", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, ...coord }),
    });
    const result = await response.json();
    if (!response.ok) {
      showError(result.error || "添加注释失败。", "注释添加失败");
      return;
    }
    clearError();
    $("annotationName").value = "";
    $("annotationCoord").value = "";
    await reloadAnnotationsAndHeatmap();
  }

  function applyHeatmapAnnotations(items, renderToken) {
    if (renderToken !== annotationRenderToken) return;
    const grid = $(activeHeatmapGridId);
    const cells = Array.from(grid.querySelectorAll(".hm-cell:not(.hm-outside)"));
    const q = currentResult?.query || {};
    const spacing = Number(currentResult?.grid_spacing_km ?? currentResult?.single_heatmap?.grid_spacing_km ?? 0.375);
    for (const annotation of items) {
      if (haversineKm(Number(q.lat), Number(q.lon), Number(annotation.lat), Number(annotation.lon)) > Number(q.window_radius_km || 0) + 1e-6) continue;
      let nearest = null;
      let nearestDistance = Infinity;
      for (const div of cells) {
        const info = div._heatmapInfo;
        if (!info) continue;
        const dy = (Number(info.lat) - Number(annotation.lat)) * 111.32;
        const dx = (((Number(info.lon) - Number(annotation.lon) + 540) % 360) - 180) * 111.32 * Math.cos(Number(annotation.lat) * Math.PI / 180);
        const dist = Math.hypot(dx, dy);
        if (dist < nearestDistance) {
          nearest = { div, info };
          nearestDistance = dist;
        }
      }
      if (!nearest || nearestDistance > spacing * 0.9) continue;
      nearest.div.classList.add("hm-annotated");
      if (!nearest.div._heatmapAnnotations) nearest.div._heatmapAnnotations = [];
      nearest.div._heatmapAnnotations.push(annotation);
      let marks = nearest.div.querySelector(".hm-annotation-marks");
      if (!marks) {
        marks = document.createElement("span");
        marks.className = "hm-annotation-marks";
        nearest.div.appendChild(marks);
      }
      const mark = document.createElement("span");
      mark.textContent = "◆";
      mark.title = annotation.name;
      marks.appendChild(mark);
    }
  }

  function haversineKm(lat1, lon1, lat2, lon2) {
    const rad = Math.PI / 180;
    const dLat = (lat2 - lat1) * rad;
    const dLon = (lon2 - lon1) * rad;
    const a = Math.sin(dLat / 2) ** 2 + Math.cos(lat1 * rad) * Math.cos(lat2 * rad) * Math.sin(dLon / 2) ** 2;
    return 6371.0088 * 2 * Math.asin(Math.sqrt(Math.min(1, a)));
  }

  function matchCoordinateToPixel(coordInputId = "heatmapMatchCoord") {
    const inputId = typeof coordInputId === "string" ? coordInputId : "heatmapMatchCoord";
    const inputEl = $(inputId);
    const parsed = parseCoordPair(inputEl ? inputEl.value : "");
    if (!parsed) {
      showError("请输入有效坐标，格式为“纬度, 经度”。", "坐标格式错误");
      return;
    }
    const base = heatmapViewStack.length ? heatmapViewStack[0] : currentResult;
    const q = base?.query;
    if (!["multiday", "single"].includes(base?.query_type) || !q) {
      showError("请先打开一张单日或多日平均热力图，再进行坐标匹配。", "没有可匹配的查询");
      return;
    }
    const distance = haversineKm(Number(q.lat), Number(q.lon), parsed.lat, parsed.lon);
    const radius = Number(q.window_radius_km || 0);
    if (distance > radius + 1e-6) {
      showError(`输入坐标距查询中心 ${fmtNum(distance, 2)} km，超出当前搜索半径 ${fmtNum(radius, 2)} km。`, "坐标超出搜索范围");
      return;
    }
    const kmLat = 111.32;
    const kmLon = kmLat * Math.max(0.05, Math.cos(Number(q.lat) * Math.PI / 180));
    const dLatKm = (parsed.lat - Number(q.lat)) * kmLat;
    const dLon = ((parsed.lon - Number(q.lon) + 540) % 360) - 180;
    const dLonKm = dLon * kmLon;
    const pixelStep = 0.375;
    const locateHalfCells = 25; // 51 x 51 native 375m pixels
    const locateRadiusKm = locateHalfCells * pixelStep; // 9.375 km
    const pixelX = Math.round(dLonKm / pixelStep) * pixelStep;
    const pixelY = Math.round(dLatKm / pixelStep) * pixelStep;
    const pixelLat = Number(q.lat) + pixelY / kmLat;
    const pixelLon = ((Number(q.lon) + pixelX / kmLon + 540) % 360) - 180;

    coordinateMatchFocus = { inputLat: parsed.lat, inputLon: parsed.lon, pixelLat, pixelLon };
    $("inputLat").value = pixelLat;
    $("inputLon").value = pixelLon;
    $("coordPaste").value = `${pixelLat}, ${pixelLon}`;
    pendingLocateOptions = {
      window_radius_km: locateRadiusKm,
      grid_half_cells: locateHalfCells,
      clip_center_lat: Number(q.lat),
      clip_center_lon: Number(q.lon),
      clip_radius_km: radius,
      cache_only: true,
    };
    if (base.query_type === "single") {
      $("inputDate").value = q.date || "";
      $("selectMode").value = q.mode || "auto";
      $("inputZenith").value = q.max_zenith ?? 30;
      setSelectedSatellites(q.satellites || base.satellites_used || ["noaa20"]);
      heatmapDrilldownPending = true;
      setQueryMode("single");
      runQuery();
      return;
    }
    $("inputStartDate").value = q.start_date;
    $("inputEndDate").value = q.end_date;
    $("selectModeMulti").value = q.mode || "auto";
    setSelectedSatellites([base.satellite || q.satellite || "noaa20"]);
    $("checkMultiZenithFilter").checked = q.max_zenith !== null && q.max_zenith !== undefined;
    if (q.max_zenith !== null && q.max_zenith !== undefined) $("inputZenith").value = q.max_zenith;
    $("checkFilterBadQf").checked = q.filter_bad_qf ?? true;
    $("checkTemporalFilter").checked = q.enable_temporal_filter ?? true;
    $("inputMinBtC").value = q.min_bt_c ?? -100;
    $("inputMaxBtC").value = q.max_bt_c ?? 60;
    $("inputMadZ").value = q.mad_z_threshold ?? 3.5;
    $("inputMinDevK").value = q.min_deviation_k ?? 20;
    heatmapDrilldownPending = true;
    setQueryMode("multiday");
    runMultidayQuery();
  }

  function updateHeatmapNavigation(crumbId = "heatmapBreadcrumb", backId = "heatmapBackBtn") {
    const back = backId ? $(backId) : null;
    const crumb = $(crumbId);
    if (!crumb) return;
    if (back) back.classList.toggle("hidden", heatmapViewStack.length === 0);
    const q = currentResult?.query || {};
    const radius = Number(q.window_radius_km || 0);
    const spacing = Number(currentResult?.grid_spacing_km ?? currentResult?.single_heatmap?.grid_spacing_km ?? 0);
    if (q.grid_half_cells && q.clip_radius_km !== null && q.clip_radius_km !== undefined) {
      const side = Number(q.grid_half_cells) * 2 + 1;
      crumb.textContent = `定位视图 ${side}×${side}（裁切于原半径 ${fmtNum(q.clip_radius_km, 1)} km 内 · 仅用缓存） · 网格间距 ${fmtNum(spacing, 3)} km`;
    } else {
      crumb.textContent = `当前半径 ${fmtNum(radius, 1)} km · 网格间距 ${fmtNum(spacing, 3)} km`;
    }
  }

  function zoomIntoHeatmapCell(info) {
    if (!info || heatmapDrilldownPending) return;
    const q = currentResult?.query || {};
    const currentRadius = Number(q.window_radius_km || 0);
    const spacing = Number(currentResult?.grid_spacing_km ?? currentResult?.single_heatmap?.grid_spacing_km ?? 0.375);
    const edgeSafeRadius = Math.max(0.5, currentRadius - Number(info.distance_km || 0) + spacing);
    const nextRadius = Math.max(0.5, Math.min(currentRadius / 4, edgeSafeRadius));
    if (!(nextRadius < currentRadius)) return;

    $("inputLat").value = info.lat;
    $("inputLon").value = info.lon;
    $("coordPaste").value = `${info.lat}, ${info.lon}`;
    $("inputRadius").value = nextRadius;
    if (currentResult?.query_type === "single") {
      const singleQuery = currentResult;
      $("inputDate").value = q.date;
      $("selectMode").value = q.mode || "auto";
      $("inputZenith").value = q.max_zenith ?? 30;
      setSelectedSatellites(q.satellites || singleQuery.satellites_used || ["noaa20"]);
      heatmapDrilldownPending = true;
      setQueryMode("single");
      runQuery();
      return;
    }
    if (q.start_date) $("inputStartDate").value = q.start_date;
    if (q.end_date) $("inputEndDate").value = q.end_date;
    if (q.mode) $("selectModeMulti").value = q.mode;
    $("checkMultiZenithFilter").checked = q.max_zenith !== null && q.max_zenith !== undefined;
    if (q.max_zenith !== null && q.max_zenith !== undefined) $("inputZenith").value = q.max_zenith;
    $("checkFilterBadQf").checked = q.filter_bad_qf ?? true;
    $("checkTemporalFilter").checked = q.enable_temporal_filter ?? true;
    if (q.min_bt_c !== undefined) $("inputMinBtC").value = q.min_bt_c;
    if (q.max_bt_c !== undefined) $("inputMaxBtC").value = q.max_bt_c;
    if (q.mad_z_threshold !== undefined) $("inputMadZ").value = q.mad_z_threshold;
    if (q.min_deviation_k !== undefined) $("inputMinDevK").value = q.min_deviation_k;
    if (q.satellite) setSelectedSatellites([q.satellite]);
    heatmapDrilldownPending = true;
    runMultidayQuery();
  }

  function formatDayCellShort(cell) {
    if (!cell || cell.bt_c === null || cell.bt_c === undefined) {
      if (cell && cell.status === "all_anomalous") {
        return `<span class="badge badge-warn">全异常剔除</span>`;
      }
      return `<span class="sub-val">--</span>`;
    }
    const tag = cell.status === "fallback"
      ? ` <span class="badge badge-warn" style="padding:1px 5px;font-size:10px;">回退</span>`
      : "";
    const zen = cell.zenith_deg !== null && cell.zenith_deg !== undefined
      ? `zen ${fmtNum(cell.zenith_deg, 1)}°`
      : "";
    return `<strong class="mono">${fmtNum(cell.bt_c, 2)}°C</strong>${tag}<span class="sub-val">${escapeHtml(zen)}</span>`;
  }

  function formatRejectedList(label, cell) {
    const rej = cell?.rejected || [];
    if (!rej.length) return `<p><strong>${label}:</strong> 无剔除轨次</p>`;
    const items = rej.map((r) => `${r.bt_c !== null ? fmtNum(r.bt_c, 2) + "°C" : "--"} (${r.overpass_utc?.slice(11, 16) || "--"}Z) — ${r.reason}`);
    return `<p><strong>${label} 剔除 (${rej.length}):</strong><br/>${items.map((x) => `• ${escapeHtml(x)}`).join("<br/>")}</p>`;
  }

  function exportCurrentHeatmapHtml(data = currentResult, exportContext = null) {
    const isSingleHeatmap = data?.query_type === "single";
    const heatmap = isSingleHeatmap ? data.single_heatmap : data;
    if (!heatmap || !Array.isArray(heatmap.grid_cells) || !heatmap.grid_cells.length) {
      showError("当前没有可导出的亮温分布图。", "无法导出");
      return;
    }
    const recommendedPass = isSingleHeatmap ? data.recommended : null;
    const recommendedLowestC = recommendedPass?.window_min_c ?? recommendedPass?.center_bt_c;
    const rawExportName = exportContext && Object.prototype.hasOwnProperty.call(exportContext, "export_name")
      ? exportContext.export_name
      : (isSingleHeatmap ? $("singleHeatmapExportName")?.value : $("heatmapExportName")?.value);
    const exportName = String(rawExportName || "").trim();
    const exportHeadingSuffix = exportName ? ` - ${exportName}` : "";
    const exportHeading = `${isSingleHeatmap ? "单日亮温分布图" : "多日平均亮温分布图"}${exportHeadingSuffix}`;
    const exportDocTitle = `${isSingleHeatmap ? "单日 VIIRS 亮温分布图" : "多日平均亮温分布图"}${exportHeadingSuffix}`;
    const summaryMessage = isSingleHeatmap && recommendedPass
      ? `优质轨次的窗口最低亮温为 ${fmtNum(recommendedLowestC, 2)}°C（${fmtNum(recommendedPass.window_min_lat, 5)}, ${fmtNum(recommendedPass.window_min_lon, 5)}）；${recommendedPass.selection_reason || data.summary_message || "--"}`
      : (data.summary_message || heatmap.selection_rule || "");
    const exportSources = [];
    const exportSourceMap = new Map();
    const packedCells = heatmap.grid_cells.map((c) => {
      const flags = (c.is_center ? 1 : 0) | (c.is_coldest ? 2 : 0) | (c.is_warmest ? 4 : 0);
      const bt = (c.mean_bt_c === null || c.mean_bt_c === undefined) ? null : Number(c.mean_bt_c);
      if (!isSingleHeatmap) {
        return [c.row, c.col, bt, c.valid_days ?? 0, flags];
      }
      if (!c.pair_key && !c.satellite) {
        return [c.row, c.col, bt, c.valid_days ?? 0, flags, -1];
      }
      const key = `${c.satellite || ""}|${c.satellite_label || ""}|${c.pair_key || ""}|${c.overpass_utc || ""}`;
      let sIdx = exportSourceMap.get(key);
      if (sIdx === undefined) {
        sIdx = exportSources.length;
        exportSourceMap.set(key, sIdx);
        exportSources.push([c.satellite || null, c.satellite_label || null, c.pair_key || null, c.overpass_utc || null]);
      }
      return [c.row, c.col, bt, c.valid_days ?? 0, flags, sIdx];
    });
    const payload = {
      query_type: data.query_type,
      shape: heatmap.grid_shape || [],
      sources: isSingleHeatmap ? exportSources : [],
      packed_cells: packedCells,
      query: isSingleHeatmap
        ? { ...(data.query || {}), start_date: data.query?.date, end_date: data.query?.date, total_days: 1 }
        : (data.query || {}),
      satellite: data.satellite || null,
      satellite_label: data.satellite_label || null,
      satellites_used: data.satellites_used || [],
      sources_by_satellite: data.sources_by_satellite || {},
      source_used: data.source_used || null,
      products_used: data.products_used || {},
      summary_message: summaryMessage,
      heatmap_selection_rule: heatmap.selection_rule || null,
      grid_spacing_km: heatmap.grid_spacing_km,
      extrema_grid_spacing_km: data.extrema_grid_spacing_km,
      extrema_grid_cell_count: data.extrema_grid_cell_count,
      center: data.center || null,
      coldest_mean: data.coldest_mean || null,
      warmest_mean: data.warmest_mean || null,
      traffic: data.traffic || null,
      warnings: data.warnings || [],
      annotations: heatmapAnnotations,
      queried_at_utc: data.queried_at_utc || null,
      exported_at: new Date().toISOString(),
      export_name: exportName || null,
      export_context: exportContext,
    };
    const packed = JSON.stringify(payload).replace(/[<>&\u2028\u2029]/g, (ch) => ({
      "<": "\\u003c", ">": "\\u003e", "&": "\\u0026", "\u2028": "\\u2028", "\u2029": "\\u2029",
    })[ch]);
    const html = `<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>${escapeHtml(exportDocTitle)}</title><style>
:root{color-scheme:light;font-family:system-ui,-apple-system,"Segoe UI",sans-serif;color:#172033;background:#f4f7fb}*{box-sizing:border-box}body{margin:0;padding:24px}.page{max-width:1500px;margin:auto}.panel{background:#fff;border:1px solid #dbe3ef;border-radius:14px;padding:18px 20px;margin-bottom:16px;box-shadow:0 4px 16px #1e3a5f0d}h1{font-size:22px;margin:0 0 8px}.sub{color:#64748b;font-size:13px;line-height:1.6}.summary{font-size:14px;color:#334155;margin:12px 0}.meta{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:8px 16px;font-size:13px}.meta b{color:#475569}.legend{display:flex;align-items:center;gap:9px;font:12px ui-monospace,monospace;color:#64748b;margin-top:14px}.bar{width:160px;height:11px;border-radius:9px;background:linear-gradient(90deg,#1d4ed8,#06b6d4,#fde047,#f97316,#b91c1c)}.map-scroll{overflow:auto;padding:6px 0 12px}.grid{display:grid;gap:2px;width:max-content;background:#f1f5f9;border:1px solid #dbe3ef;border-radius:8px;padding:6px}.cell{display:grid;place-items:center;flex:none;border-radius:3px;font:700 11px ui-monospace,monospace;color:#fff;text-shadow:0 1px 2px #0009;cursor:pointer;user-select:none}.outside{background:transparent;cursor:default}.nodata{background:#e2e8f0;color:#64748b;text-shadow:none;cursor:default}.center{outline:2px solid #0f172a;outline-offset:-1px}.cold{outline:2px solid #2563eb;outline-offset:-1px}.warm{outline:2px solid #dc2626;outline-offset:-1px}.tooltip{position:fixed;z-index:5;max-width:min(340px,calc(100vw - 24px));padding:9px 12px;border-radius:8px;background:#0f2537;color:#f8fafc;box-shadow:0 8px 22px #0f172a40;white-space:pre-line;font:12px ui-monospace,monospace;user-select:text;pointer-events:none}.tooltip.hidden{display:none}.key{display:flex;gap:14px;flex-wrap:wrap;font-size:12px;color:#475569;margin-top:10px}.swatch{display:inline-block;width:11px;height:11px;border-radius:3px;border:2px solid;margin-right:4px;vertical-align:-1px}.params summary{cursor:pointer;font-weight:700}.params pre{overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere;background:#f8fafc;border-radius:8px;padding:12px;font-size:12px;color:#334155}.footer{font-size:11px;color:#94a3b8;margin:12px 2px}@media(max-width:640px){body{padding:12px}.panel{padding:14px}.cell{font-size:9px}}
</style></head><body><main class="page"><section class="panel"><h1>${escapeHtml(exportHeading)}</h1><div class="sub" id="subtitle"></div><p class="summary" id="summary"></p><div class="meta" id="meta"></div><div class="legend"><span id="min"></span><span class="bar"></span><span id="max"></span></div><div class="key"><span>● 查询中心</span><span>▼ 平均最低</span><span>▲ 平均最高</span><span>悬停查看；点击固定信息卡，再点击其他像元切换；点击空白处关闭。</span></div></section><section class="panel"><div class="map-scroll"><div class="grid" id="grid"></div></div></section><section class="panel params"><details><summary>查看完整查询参数和附加信息</summary><pre id="parameters"></pre></details><div class="footer" id="footer"></div></section></main><div class="tooltip hidden" id="tooltip"></div>
<script>const D=${packed};(()=>{const rows=Number(D.shape[0]||0),cols=Number(D.shape[1]||0),hy=(rows-1)/2,hx=(cols-1)/2,sp=Number(D.grid_spacing_km||.375),clat=Number(D.query.lat||0),clon=Number(D.query.lon||0),rad=Math.PI/180,kmLon=111.32*Math.max(.05,Math.cos(clat*rad)),srcs=D.sources||[],pc=D.packed_cells||[],cr=Math.cos(clat*rad);D.cells=pc.map(a=>{const r=a[0],c=a[1],lat=Math.max(-90,Math.min(90,clat+(r-hy)*sp/111.32)),lon=((clon+(c-hx)*sp/kmLon+180)%360)-180,dl=(lat-clat)*rad,dn=(lon-clon)*rad,h=Math.min(1,Math.sin(dl/2)**2+cr*Math.cos(lat*rad)*Math.sin(dn/2)**2),f=a[4]||0,s=a.length>5&&a[5]>=0?srcs[a[5]]:null;return{row:r,col:c,lat:+lat.toFixed(5),lon:+lon.toFixed(5),distance_km:+(12742.0176*Math.asin(Math.sqrt(h))).toFixed(3),mean_bt_c:a[2],valid_days:a[3],is_center:!!(f&1),is_coldest:!!(f&2),is_warmest:!!(f&4),satellite:s?s[0]:null,satellite_label:s?s[1]:null,pair_key:s?s[2]:null,overpass_utc:s?s[3]:null}});D.packed_cells=null;})();const G=document.getElementById("grid"),T=document.getElementById("tooltip");const rows=Number(D.shape[0]||0),cols=Number(D.shape[1]||0),map=new Map(D.cells.map(c=>[c.row+","+c.col,c]));const values=D.cells.filter(c=>c.mean_bt_c!==null&&c.mean_bt_c!==undefined&&Number.isFinite(Number(c.mean_bt_c))).map(c=>Number(c.mean_bt_c));let lo=Infinity,hi=-Infinity;for(const v of values){if(v<lo)lo=v;if(v>hi)hi=v}if(!Number.isFinite(lo)){lo=-50;hi=-20}document.getElementById("min").textContent=lo.toFixed(1)+"°C";document.getElementById("max").textContent=hi.toFixed(1)+"°C";const size=cols>35?12:(cols>23?18:26);G.style.gridTemplateColumns="repeat("+cols+","+size+"px)";for(const [label,value] of [["卫星",D.satellite_label||D.satellite||"--"],["日期范围",(D.query.start_date||"--")+" ~ "+(D.query.end_date||"--")],["搜索中心",Number(D.query.lat).toFixed(5)+", "+Number(D.query.lon).toFixed(5)],["搜索半径",(D.query.window_radius_km??"--")+" km"],["当前层级网格",D.shape.join(" × ")+" · 间距 "+(D.grid_spacing_km??"--")+" km"],["极值计算网格",(D.extrema_grid_spacing_km??D.grid_spacing_km??"--")+" km · "+(D.extrema_grid_cell_count??D.cells.length)+" 格"],["数据源",D.source_used||"--"],["查询时间",D.queried_at_utc||"--"]]){const e=document.createElement("div");e.innerHTML="<b></b> ";e.firstChild.textContent=label+":";e.append(document.createTextNode(" "+value));document.getElementById("meta").append(e)}document.getElementById("summary").textContent=D.summary_message;document.getElementById("subtitle").textContent=D.export_context?"目标坐标已吸附到最近的 375 米像元；图中仅显示目标搜索半径内、以该像元为中心的最终层级网格。悬停查看，点击固定信息卡。":"颜色表示当前显示层级各网格点的多日平均亮温。此文件可离线打开；未包含逐日明细和原始卫星数据。";document.getElementById("parameters").textContent=JSON.stringify({query:D.query,export_context:D.export_context,satellite:D.satellite,satellite_label:D.satellite_label,source_used:D.source_used,products_used:D.products_used,grid_shape:D.shape,grid_spacing_km:D.grid_spacing_km,extrema_grid_spacing_km:D.extrema_grid_spacing_km,extrema_grid_cell_count:D.extrema_grid_cell_count,center:D.center,coldest_mean:D.coldest_mean,warmest_mean:D.warmest_mean,traffic:D.traffic,warnings:D.warnings,queried_at_utc:D.queried_at_utc,exported_at:D.exported_at},null,2);document.getElementById("footer").textContent="导出时间："+D.exported_at+" · HTML ";function color(v){const stops=[[0,[29,78,216]],[.3,[6,182,212]],[.58,[253,224,71]],[.82,[249,115,22]],[1,[185,28,28]]];const t=Math.max(0,Math.min(1,(v-lo)/Math.max(.01,hi-lo)));for(let i=0;i<stops.length-1;i++){const[a,c]=stops[i], [b,d]=stops[i+1];if(t>=a&&t<=b){const f=(t-a)/(b-a);return"rgb("+c.map((x,j)=>Math.round(x+(d[j]-x)*f)).join(",")+")"}}return"#b91c1c"}let pinned=null;function hide(){pinned=null;T.classList.add("hidden")}function show(el,c,ev,fix){const role=c.is_coldest?" [平均最低]":c.is_warmest?" [平均最高]":c.is_center?" [中心]":"";T.textContent=Number(c.mean_bt_c).toFixed(2)+"°C"+role+"\\n("+Number(c.lat).toFixed(5)+", "+Number(c.lon).toFixed(5)+")\\n距中心 "+Number(c.distance_km).toFixed(2)+" km · 有效 "+c.valid_days+" 天\\n当前层级网格点均温 · 间距 "+D.grid_spacing_km+" km";T.classList.remove("hidden");const r=el.getBoundingClientRect(),x=ev?ev.clientX+12:r.right+12,y=ev?ev.clientY+12:r.top;T.style.left=Math.max(12,Math.min(x,innerWidth-T.offsetWidth-12))+"px";T.style.top=Math.max(12,Math.min(y,innerHeight-T.offsetHeight-12))+"px";if(fix)pinned=el}for(let r=rows-1;r>=0;r--){for(let c=0;c<cols;c++){const info=map.get(r+","+c),el=document.createElement("div");el.className="cell";el.style.width=size+"px";el.style.height=size+"px";if(!info)el.classList.add("outside");else if(info.mean_bt_c==null){el.classList.add("nodata");el.textContent="·"}else{el.style.background=color(Number(info.mean_bt_c));if(info.is_coldest){el.classList.add("cold");el.textContent="▼"}else if(info.is_warmest){el.classList.add("warm");el.textContent="▲"}else if(info.is_center){el.classList.add("center");el.textContent="●"}el.addEventListener("mouseenter",ev=>{if(!pinned)show(el,info,ev,false)});el.addEventListener("mouseleave",()=>{if(!pinned)T.classList.add("hidden")});el.addEventListener("click",ev=>{ev.stopPropagation();if(pinned===el)hide();else show(el,info,ev,true)})}G.append(el)}}document.addEventListener("click",ev=>{if(pinned&&!ev.target.closest(".cell")&&!ev.target.closest(".tooltip"))hide()});</script></body></html>`;
    const annotationAssets = `<style>html.heatmap-screenshot-mode{overflow-x:auto}.map-scroll.expanded{overflow:visible}.map-actions{display:flex;justify-content:flex-end;margin:0 0 8px}.map-expand{border:1px solid #cbd5e1;border-radius:7px;background:#fff;color:#334155;padding:7px 11px;font:600 12px system-ui,sans-serif;cursor:pointer}.map-expand:hover{background:#f1f5f9}.cell.ann-cell{position:relative;z-index:2;outline:3px solid #a21caf;outline-offset:1px;box-shadow:0 0 0 3px #f5d0fe,0 0 12px #a21caf99}.ann-mark{position:absolute;right:-5px;top:-6px;color:#701a75;font-size:9px;text-shadow:0 0 3px #fff;pointer-events:none}.ann-card{position:fixed;z-index:20;width:min(270px,calc(100vw - 24px));padding:10px 28px 11px 12px;border:2px solid #9333a6;border-radius:11px;background:#fff8ff;color:#3b1643;box-shadow:0 8px 24px #581c5c47;font:11.5px/1.55 ui-monospace,monospace;white-space:pre-line}.ann-card:after{content:"";position:absolute;left:var(--arrow-x,50%);bottom:-13px;transform:translateX(-50%);border-left:12px solid transparent;border-right:12px solid transparent;border-top:12px solid #9333a6}.ann-name{font:800 15px/1.3 system-ui,sans-serif;color:#701a75;margin-bottom:5px;overflow-wrap:anywhere}.ann-close{position:absolute;right:5px;top:4px;width:21px;height:21px;border:0;border-radius:50%;background:#f3e8f7;color:#701a75;font-size:17px;cursor:pointer}</style><script>(function(){const ann=D.annotations||[];const rad=Math.PI/180;function dist(a,b,c,d){const p=(c-a)*rad,q=(d-b)*rad,x=Math.sin(p/2)**2+Math.cos(a*rad)*Math.cos(c*rad)*Math.sin(q/2)**2;return 6371.0088*2*Math.asin(Math.sqrt(Math.min(1,x)))}for(const a of ann){if(dist(Number(D.query.lat),Number(D.query.lon),Number(a.lat),Number(a.lon))>Number(D.query.window_radius_km||0)+1e-6)continue;let best=null,bd=Infinity;for(const c of D.cells){const y=(Number(c.lat)-Number(a.lat))*111.32,x=(((Number(c.lon)-Number(a.lon)+540)%360)-180)*111.32*Math.cos(Number(a.lat)*rad),d=Math.hypot(x,y);if(d<bd){bd=d;best=c}}if(!best||bd>Number(D.grid_spacing_km||.375)*.9)continue;const index=(rows-1-best.row)*cols+best.col,cell=G.children[index];if(!cell)continue;cell.classList.add("ann-cell");const mark=document.createElement("span");mark.className="ann-mark";mark.textContent="◆";cell.append(mark);const card=document.createElement("div"),name=document.createElement("div"),body=document.createElement("div"),close=document.createElement("button");card.className="ann-card";name.className="ann-name";name.textContent=a.name;body.textContent=Number(best.mean_bt_c).toFixed(2)+"°C · 有效 "+best.valid_days+"/"+(D.query.total_days||"--")+" 天\\n注释坐标 "+Number(a.lat).toFixed(6)+", "+Number(a.lon).toFixed(6)+"\\n像元中心 "+Number(best.lat).toFixed(5)+", "+Number(best.lon).toFixed(5)+" · 偏移 "+bd.toFixed(3)+" km";close.className="ann-close";close.type="button";close.textContent="×";close.setAttribute("aria-label","关闭注释卡片");card.append(name,body,close);document.body.append(card);const rect=cell.getBoundingClientRect(),w=card.offsetWidth||270,h=card.offsetHeight||110,left=Math.max(10,Math.min(innerWidth-w-10,rect.left+rect.width/2-w/2)),top=Math.max(10,rect.top-h-18);card.style.left=left+"px";card.style.top=top+"px";card.style.setProperty("--arrow-x",Math.max(18,Math.min(w-20,rect.left+rect.width/2-left))+"px");close.addEventListener("click",()=>card.remove())}})();</script>`;
    const interactiveAnnotationAssets = annotationAssets
      .replace('<script>', '<style>.ann-card{display:none}</style><script>')
      .replace('cell.classList.add("ann-cell");', 'cell.classList.add("ann-cell");cell.__annotationInfo=best;cell.__annotationNames=(cell.__annotationNames||[]).concat([a.name]);')
      .replace('</script>', `</script><style>.ann-card{display:none}.tooltip.ann-tooltip{background:#fff8ff;color:#3b1643;border:2px solid #9333a6;border-radius:11px;padding:10px 12px;box-shadow:0 8px 24px #581c5c47}.tooltip.ann-tooltip:after{content:"";position:absolute;left:var(--tip-x,50%);bottom:-12px;transform:translateX(-50%);border-left:11px solid transparent;border-right:11px solid transparent;border-top:11px solid #9333a6}.tooltip.ann-tooltip.ann-arrow-top:after{top:-12px;bottom:auto;border-top:0;border-bottom:11px solid #9333a6}.ann-heading{font:800 15px/1.35 system-ui,sans-serif;color:#701a75;margin-bottom:5px;overflow-wrap:anywhere}</style><script>(function(){function showAnn(cell,fix){const c=cell.__annotationInfo,names=cell.__annotationNames||[];if(!c)return;T.replaceChildren();const h=document.createElement("div"),b=document.createElement("div");h.className="ann-heading";h.textContent=names.join(" · ");b.textContent=Number(c.mean_bt_c).toFixed(2)+"°C · 有效 "+c.valid_days+"/"+(D.query.total_days||"--")+" 天\\n注释像元中心 "+Number(c.lat).toFixed(5)+", "+Number(c.lon).toFixed(5)+"\\n距搜索中心 "+Number(c.distance_km).toFixed(2)+" km";T.append(h,b);T.classList.add("ann-tooltip");T.classList.remove("hidden");const r=cell.getBoundingClientRect(),w=T.offsetWidth,top0=r.top-T.offsetHeight-17,up=top0<12,top=up?Math.min(innerHeight-T.offsetHeight-12,r.bottom+17):top0,left=Math.max(12,Math.min(innerWidth-w-12,r.left+r.width/2-w/2));T.classList.toggle("ann-arrow-top",up);T.style.left=left+"px";T.style.top=Math.max(12,top)+"px";T.style.setProperty("--tip-x",Math.max(18,Math.min(w-18,r.left+r.width/2-left))+"px")}for(const cell of G.querySelectorAll(".ann-cell")){cell.addEventListener("mouseenter",ev=>{if(!pinned)showAnn(cell,false)});cell.addEventListener("click",ev=>{if(pinned===cell)showAnn(cell,true)})}function clearStyle(ev){const cell=ev.target.closest&&ev.target.closest(".cell");if(cell&&!cell.classList.contains("ann-cell")){T.classList.remove("ann-tooltip","ann-arrow-top")}}document.addEventListener("mouseover",clearStyle,true);document.addEventListener("click",clearStyle,true)})();</script>`);
    const screenshotScript = `<script>(function(){const b=document.getElementById("expandHeatmap"),w=document.querySelector(".map-scroll");b.addEventListener("click",()=>{const on=document.documentElement.classList.toggle("heatmap-screenshot-mode");w.classList.toggle("expanded",on);b.textContent=on?"恢复图表内滚动":"展开完整图";b.setAttribute("aria-pressed",String(on))})})();</script>`;
    const singleHeatmapAssets = `<style>.tooltip.single-info-tooltip{background:#eef8ff;color:#102a43;border:2px solid #2878a8;border-radius:9px;padding:9px 12px;box-shadow:0 8px 22px #102a4340}.single-info-heading{font:800 15px/1.35 system-ui,sans-serif;color:#701a75;margin-bottom:5px}</style><script>(function(){if(D.query_type!=="single")return;const exportSuffix=D.export_name?" - "+D.export_name:"";document.title="单日 VIIRS 亮温分布图"+exportSuffix;document.querySelector("h1").textContent="单日亮温分布图"+exportSuffix;document.getElementById("subtitle").textContent="每个网格点显示当日各有效卫星轨次中的最低亮温；注释像元默认遵循悬停显示、点击固定的卡片逻辑。";document.querySelector(".key").innerHTML="<span>● 查询中心</span><span>▼ 最冷像元</span><span>▲ 最热像元</span><span>悬停查看；点击固定信息卡，再点击其他像元切换；点击空白处关闭。</span>";const satMeta=document.querySelector("#meta div");if(satMeta){satMeta.lastChild.textContent=" "+(D.satellites_used||[]).map(s=>({noaa20:"NOAA-20",noaa21:"NOAA-21",snpp:"Suomi NPP"}[s]||s)).join("、")||D.satellite_label||D.satellite||"--"}for(const c of D.cells){const index=(rows-1-c.row)*cols+c.col,cell=G.children[index];if(!cell||c.mean_bt_c==null)continue;cell.__singleInfo=c;function showSingle(ev){const a=cell.__annotationNames||[];T.replaceChildren();if(a.length){const h=document.createElement("div");h.className="single-info-heading";h.textContent=a.join(" · ");T.append(h);T.classList.add("ann-tooltip")}else T.classList.remove("ann-tooltip","ann-arrow-top");const b=document.createElement("div");b.textContent=Number(c.mean_bt_c).toFixed(2)+"°C"+(c.is_warmest?" [最热]":c.is_coldest?" [最冷]":"")+"\\n卫星："+(c.satellite_label||c.satellite||"--")+"\\n轨次："+(c.pair_key||"--")+"\\n过境时间："+(c.overpass_utc||"--")+"\\n像元中心："+Number(c.lat).toFixed(5)+", "+Number(c.lon).toFixed(5)+"\\n距搜索中心："+Number(c.distance_km).toFixed(2)+" km";T.append(b);T.classList.add("single-info-tooltip");T.classList.remove("hidden");const r=cell.getBoundingClientRect(),w=T.offsetWidth;if(a.length){const up=r.top-T.offsetHeight-17<12,top=up?Math.min(innerHeight-T.offsetHeight-12,r.bottom+17):r.top-T.offsetHeight-17,left=Math.max(12,Math.min(innerWidth-w-12,r.left+r.width/2-w/2));T.classList.toggle("ann-arrow-top",up);T.style.left=left+"px";T.style.top=Math.max(12,top)+"px";T.style.setProperty("--tip-x",Math.max(18,Math.min(w-18,r.left+r.width/2-left))+"px")}else{T.style.left=Math.max(12,Math.min(ev.clientX+12,innerWidth-w-12))+"px";T.style.top=Math.max(12,Math.min(ev.clientY+12,innerHeight-T.offsetHeight-12))+"px"}}cell.addEventListener("mouseenter",ev=>{if(!pinned)showSingle(ev)});cell.addEventListener("click",ev=>{ev.stopImmediatePropagation();if(pinned===cell)hide();else{pinned=cell;showSingle(ev)}} ,true)}function clearSingle(ev){const cell=ev.target.closest&&ev.target.closest(".cell");if(cell&&!cell.__singleInfo)T.classList.remove("single-info-tooltip")}document.addEventListener("mouseover",clearSingle,true);document.addEventListener("click",clearSingle,true)})();</script>`;
    const htmlWithToolbar = html.replace(
      '<section class="panel"><div class="map-scroll">',
      '<section class="panel"><div class="map-actions"><button type="button" class="map-expand" id="expandHeatmap" aria-pressed="false" title="展开后移除图表内部的水平裁切，方便截图完整网格。">展开完整图</button></div><div class="map-scroll">',
    );
    const htmlWithAnnotations = htmlWithToolbar.replace("</body>", `${interactiveAnnotationAssets}${singleHeatmapAssets}${screenshotScript}</body>`);
    const blob = new Blob([htmlWithAnnotations], { type: "text/html;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    const q = data.query || {};
    anchor.href = url;
    const contextTag = exportContext ? `-at-${Number(exportContext.pixel_lat).toFixed(4)}-${Number(exportContext.pixel_lon).toFixed(4)}` : "";
    anchor.download = `viirs-heatmap-${q.start_date || q.date || "query"}-${q.end_date || q.date || ""}${contextTag}-${Number(q.window_radius_km || 0).toFixed(1)}km.html`;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  async function exportCoordinateCenteredSingleHeatmapHtml() {
    const rawCoordinate = $("singleHeatmapMatchCoord").value.trim();
    const parsed = rawCoordinate ? parseCoordPair(rawCoordinate) : null;
    if (rawCoordinate && !parsed) {
      showError("请输入有效坐标，格式为“纬度, 经度”。", "坐标格式错误");
      return;
    }
    const base = heatmapViewStack.length ? heatmapViewStack[0] : currentResult;
    const q = base?.query;
    if (base?.query_type !== "single" || !q) {
      showError("请先打开一条单日查询结果，再导出目标像元周边图。", "没有可导出的查询");
      return;
    }
    const target = parsed || { lat: Number(q.lat), lon: Number(q.lon) };
    const targetRadius = Number(q.window_radius_km || 0);
    const distance = haversineKm(Number(q.lat), Number(q.lon), target.lat, target.lon);
    if (distance > targetRadius + 1e-6) {
      showError(`输入坐标距原查询中心 ${fmtNum(distance, 2)} km，超出搜索半径 ${fmtNum(targetRadius, 2)} km。`, "坐标超出搜索范围");
      return;
    }
    const maxDim = Number($("singleHeatmapExportMaxDim").value);
    if (!Number.isInteger(maxDim) || maxDim < 51 || maxDim > 600) {
      showError("导出边长上限需为 51 到 600 之间的整数。", "参数错误");
      return;
    }
    const exportName = $("singleHeatmapExportName").value.trim();
    const maxRadiusForSize = Math.floor((maxDim - 1) / 2) * 0.375;
    const exportRadius = Math.max(0.5, Math.min(targetRadius, maxRadiusForSize));
    const kmLat = 111.32;
    const kmLon = kmLat * Math.max(0.05, Math.cos(Number(q.lat) * Math.PI / 180));
    const dLatKm = (target.lat - Number(q.lat)) * kmLat;
    const dLonKm = (((target.lon - Number(q.lon) + 540) % 360) - 180) * kmLon;
    const pixelLat = Number(q.lat) + Math.round(dLatKm / 0.375) * 0.375 / kmLat;
    const pixelLon = ((Number(q.lon) + Math.round(dLonKm / 0.375) * 0.375 / kmLon + 540) % 360) - 180;
    clearError();
    setLoading(true);
    $("loadingSubtitle").textContent = `正在生成以目标像元为中心的单日 375 米热力图（半径 ${fmtNum(exportRadius, 3)} km）…`;
    try {
      await startSystemNetworkPolling();
      const response = await fetch("/api/query", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          lat: pixelLat,
          lon: pixelLon,
          date: q.date,
          mode: q.mode || "auto",
          satellites: q.satellites || base.satellites_used || ["noaa20"],
          max_zenith: q.max_zenith ?? 30,
          window_radius_km: exportRadius,
          keep_files: false,
          fetch_mode: q.fetch_mode || "range",
          heatmap_grid_spacing_km: 0.375,
          clip_center_lat: Number(q.lat),
          clip_center_lon: Number(q.lon),
          clip_radius_km: targetRadius,
          cache_only: true,
          drilldown: true,
        }),
      });
      const result = await response.json();
      if (!response.ok || result.error) throw new Error(result.error || `HTTP ${response.status}`);
      await loadAnnotations();
      exportCurrentHeatmapHtml(result, {
        coordinate_source: parsed ? "heatmap_coordinate" : "initial_query_coordinate",
        input_lat: target.lat,
        input_lon: target.lon,
        pixel_lat: pixelLat,
        pixel_lon: pixelLon,
        pixel_spacing_km: 0.375,
        requested_radius_km: targetRadius,
        exported_map_radius_km: exportRadius,
        requested_max_grid_dimension: maxDim,
        actual_grid_shape: result.single_heatmap?.grid_shape,
        original_query_center: { lat: q.lat, lon: q.lon },
        satellites: q.satellites || base.satellites_used || [],
        export_name: exportName || null,
      });
    } catch (err) {
      showError(`生成单日目标像元热力图失败：${err.message || err}`, "导出失败");
    } finally {
      setLoading(false);
    }
  }

  async function exportCoordinateCenteredHeatmapHtml() {
    const rawCoordinate = $("heatmapMatchCoord").value.trim();
    const parsed = rawCoordinate ? parseCoordPair(rawCoordinate) : null;
    if (rawCoordinate && !parsed) {
      showError("请输入有效坐标，格式为“纬度, 经度”。", "坐标格式错误");
      return;
    }
    const base = heatmapViewStack.length ? heatmapViewStack[0] : currentResult;
    const q = base?.query;
    if (base?.query_type !== "multiday" || !q) {
      showError("请先打开一条多日平均查询结果，再导出目标像元周边图。", "没有可导出的查询");
      return;
    }
    const target = parsed || { lat: Number(q.lat), lon: Number(q.lon) };
    const distance = haversineKm(Number(q.lat), Number(q.lon), target.lat, target.lon);
    const targetRadius = Number(q.window_radius_km || 0);
    if (distance > targetRadius + 1e-6) {
      showError(`输入坐标距原查询中心 ${fmtNum(distance, 2)} km，超出搜索半径 ${fmtNum(targetRadius, 2)} km。`, "坐标超出搜索范围");
      return;
    }
    const kmLat = 111.32;
    const kmLon = kmLat * Math.max(0.05, Math.cos(Number(q.lat) * Math.PI / 180));
    const dLatKm = (target.lat - Number(q.lat)) * kmLat;
    const dLon = ((target.lon - Number(q.lon) + 540) % 360) - 180;
    const pixelLat = Number(q.lat) + Math.round(dLatKm / 0.375) * 0.375 / kmLat;
    const pixelLon = ((Number(q.lon) + Math.round(dLon * kmLon / 0.375) * 0.375 / kmLon + 540) % 360) - 180;
    const rawMaxDim = Number($("heatmapExportMaxDim").value);
    if (!Number.isInteger(rawMaxDim) || rawMaxDim < 51 || rawMaxDim > 600) {
      showError("导出边长上限需为 51 到 600 之间的整数。", "参数错误");
      return;
    }
    const exportName = $("heatmapExportName").value.trim();
    const maxRadiusForSize = Math.floor((rawMaxDim - 1) / 2) * 0.375;
    const exportRadius = Math.max(0.5, Math.min(targetRadius, maxRadiusForSize));
    const payload = {
      lat: pixelLat,
      lon: pixelLon,
      start_date: q.start_date,
      end_date: q.end_date,
      satellite: base.satellite || q.satellite,
      mode: q.mode || "auto",
      window_radius_km: exportRadius,
      keep_files: false,
      fetch_mode: q.fetch_mode || "range",
      max_zenith: q.max_zenith ?? null,
      filter_bad_qf: q.filter_bad_qf ?? true,
      enable_temporal_filter: q.enable_temporal_filter ?? true,
      min_bt_c: q.min_bt_c ?? -100,
      max_bt_c: q.max_bt_c ?? 60,
      mad_z_threshold: q.mad_z_threshold ?? 3.5,
      min_deviation_k: q.min_deviation_k ?? 20,
      drilldown: true,
      export_full_resolution: true,
      clip_center_lat: Number(q.lat),
      clip_center_lon: Number(q.lon),
      clip_radius_km: targetRadius,
      cache_only: true,
    };
    clearError();
    setLoading(true);
    $("loadingSubtitle").textContent = `正在生成以目标像元为中心的 375 米热力图（半径 ${fmtNum(exportRadius, 3)} km）…`;
    try {
      const startResp = await fetch("/api/multiday", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const startPayload = await startResp.json();
      if (!startResp.ok || startPayload.error) throw new Error(startPayload.error || `HTTP ${startResp.status}`);
      const jobId = startPayload.job_id;
      const poll = async () => {
        try {
          const response = await fetch(`/api/multiday/${jobId}`);
          const job = await response.json();
          if (!response.ok) throw new Error(job.error || `HTTP ${response.status}`);
          if (job.status === "running") {
            updateLoadingProgress(job.progress, job.system_network);
            pollTimer = setTimeout(poll, 1000);
            return;
          }
          setLoading(false);
          if (job.status !== "done" || !job.result) throw new Error(job.error || "目标像元热力图生成失败。");
          await loadAnnotations();
          exportCurrentHeatmapHtml(job.result, {
            coordinate_source: parsed ? "heatmap_coordinate" : "initial_query_coordinate",
            input_lat: target.lat,
            input_lon: target.lon,
            pixel_lat: pixelLat,
            pixel_lon: pixelLon,
            pixel_spacing_km: 0.375,
            requested_radius_km: targetRadius,
            exported_map_radius_km: exportRadius,
            requested_max_grid_dimension: rawMaxDim,
            actual_grid_shape: job.result.grid_shape,
            original_query_center: { lat: q.lat, lon: q.lon },
            export_name: exportName || null,
          });
        } catch (err) {
          setLoading(false);
          showError(`生成目标像元热力图失败：${err.message || err}`, "导出失败");
        }
      };
      pollTimer = setTimeout(poll, 500);
    } catch (err) {
      setLoading(false);
      showError(`启动热力图导出失败：${err.message || err}`, "导出失败");
    }
  }

  function renderMultidayResult(data) {
    currentResult = data;
    if (!coordinateMatchFocus) $("heatmapMatchCoord").value = "";
    $("emptyState").classList.add("hidden");
    $("resultsContainer").classList.add("hidden");
    $("multidayResultsContainer").classList.remove("hidden");

    const q = data.query || {};
    const center = data.center || {};
    const cold = data.coldest_mean || {};
    const warm = data.warmest_mean || {};
    const os = data.outlier_stats || {};
    const tr = data.traffic || {};

    $("mdSatBadge").textContent = satLabel(data.satellite, data.satellite_label);
    $("mdSatBadge").className = `badge ${satBadgeClass(data.satellite)}`;
    $("mdSourceBadge").textContent = data.source_used || "--";
    $("mdRangeBadge").textContent = `${q.start_date || "--"} ~ ${q.end_date || "--"} (${q.total_days || "--"}天)`;

    $("mdCenterTempC").textContent = fmtNum(center.mean_bt_c, 2);
    $("mdCenterTempK").textContent = fmtNum(center.mean_bt_k, 2);
    $("mdCenterDays").textContent = `${center.valid_days ?? 0} / ${center.total_days ?? 0} 天`;
    $("mdCenterStd").textContent = fmtNum(center.std_bt_k, 2, " K");
    $("mdCenterRange").textContent = (center.min_daily_c !== null && center.min_daily_c !== undefined)
      ? `${fmtNum(center.min_daily_c, 1)} ~ ${fmtNum(center.max_daily_c, 1)}°C`
      : "--";
    $("mdCenterFallback").textContent = `${center.fallback_days ?? 0} 天 / ${center.excluded_days ?? 0} 天`;

    // Coldest mean card
    const hasColdCoord = cold.lat !== null && cold.lat !== undefined && cold.lon !== null && cold.lon !== undefined;
    $("mdColdDaysBadge").textContent = `有效 ${cold.valid_days ?? 0}/${cold.total_days ?? 0} 天`;
    $("mdColdTempC").textContent = fmtNum(cold.mean_bt_c, 2);
    $("mdColdTempK").textContent = fmtNum(cold.mean_bt_k, 2);
    $("mdColdCoord").textContent = hasColdCoord ? `${fmtNum(cold.lat, 5)}, ${fmtNum(cold.lon, 5)}` : "--";
    $("btnCopyMdCold").dataset.coord = hasColdCoord ? `${Number(cold.lat).toFixed(5)}, ${Number(cold.lon).toFixed(5)}` : "";
    $("mdColdMeta").textContent = `距中心 ${fmtNum(cold.distance_km, 2)} km · 单日 ${fmtNum(cold.min_daily_c, 1)}~${fmtNum(cold.max_daily_c, 1)}°C · std ${fmtNum(cold.std_bt_k, 2)} K`;

    // Warmest mean card
    const hasWarmCoord = warm.lat !== null && warm.lat !== undefined && warm.lon !== null && warm.lon !== undefined;
    $("mdWarmDaysBadge").textContent = `有效 ${warm.valid_days ?? 0}/${warm.total_days ?? 0} 天`;
    $("mdWarmTempC").textContent = fmtNum(warm.mean_bt_c, 2);
    $("mdWarmTempK").textContent = fmtNum(warm.mean_bt_k, 2);
    $("mdWarmCoord").textContent = hasWarmCoord ? `${fmtNum(warm.lat, 5)}, ${fmtNum(warm.lon, 5)}` : "--";
    $("btnCopyMdWarm").dataset.coord = hasWarmCoord ? `${Number(warm.lat).toFixed(5)}, ${Number(warm.lon).toFixed(5)}` : "";
    $("mdWarmMeta").textContent = `距中心 ${fmtNum(warm.distance_km, 2)} km · 单日 ${fmtNum(warm.min_daily_c, 1)}~${fmtNum(warm.max_daily_c, 1)}°C · std ${fmtNum(warm.std_bt_k, 2)} K`;

    $("mdSummaryText").textContent = data.summary_message || "--";
    const warns = Array.isArray(data.warnings) ? data.warnings.filter(Boolean) : [];
    const mdWarningsBox = $("mdWarningsBox");
    if (warns.length) {
      mdWarningsBox.textContent = `提示：\n${warns.slice(0, 10).map((w) => `• ${w}`).join("\n")}${warns.length > 10 ? `\n… 另有 ${warns.length - 10} 条` : ""}`;
      mdWarningsBox.classList.remove("hidden");
    } else {
      mdWarningsBox.classList.add("hidden");
    }

    $("mdMetaCoord").textContent = `${fmtNum(q.lat, 4)}, ${fmtNum(q.lon, 4)}`;
    $("mdMetaGrid").textContent = `${data.grid_cell_count ?? 0} 格（热力图 ${fmtNum(data.grid_spacing_km, 3)} km）· 极值按 ${fmtNum(data.extrema_grid_spacing_km ?? data.grid_spacing_km, 3)} km 全范围网格计算（${data.extrema_grid_cell_count ?? data.grid_cell_count ?? 0} 格）`;
    $("mdMetaOutliers").textContent = `物理 ${os.physical_range_obs ?? 0} / 质量旗标 ${os.quality_flag_obs ?? 0} / 时序MAD ${os.temporal_outlier_obs ?? 0}`;
    const cacheTag = tr.cache_hits > 0 ? ` · 缓存命中 ${tr.cache_hits}/${(tr.cache_hits || 0) + (tr.cache_misses || 0)} 轨` : "";
    $("mdMetaTraffic").textContent = `${formatTrafficStats(tr)}${cacheTag}`;
    const prod = data.products_used || {};
    $("mdMetaProduct").textContent = prod.l1b ? `${prod.l1b} / ${prod.geo}` : "--";

    // Render 2D heatmap
    renderHeatmap(data.grid_shape, data.grid_cells);

    // Daily table
    const tbody = $("mdDailyTableBody");
    tbody.innerHTML = "";
    const daily = Array.isArray(data.daily) ? data.daily : [];
    if (!daily.length) {
      tbody.innerHTML = `<tr><td colspan="6" style="text-align:center;color:#708299;padding:20px;">无逐日数据</td></tr>`;
    } else {
      daily.forEach((d) => {
        const trRow = document.createElement("tr");
        trRow.className = "pass-row";
        const anyRej = (d.center?.rejected?.length || 0) + (d.coldest_mean?.rejected?.length || 0) + (d.warmest_mean?.rejected?.length || 0);
        const statusTags = [];
        if (d.pass_count === 0) statusTags.push(`<span class="badge badge-muted">无过境</span>`);
        else if (d.center?.status === "all_anomalous") statusTags.push(`<span class="badge badge-warn">中心全异常</span>`);
        else if (d.center?.status === "fallback") statusTags.push(`<span class="badge badge-warn">中心已回退</span>`);
        if (anyRej > 0) statusTags.push(`<span class="badge badge-outline">剔除 ${anyRej} 次</span>`);
        if (!statusTags.length) statusTags.push(`<span class="badge badge-ok">正常</span>`);

        trRow.innerHTML = `
          <td class="mono">${escapeHtml(d.date)}</td>
          <td class="mono">${d.pass_count ?? 0}</td>
          <td>${formatDayCellShort(d.center)}</td>
          <td>${formatDayCellShort(d.coldest_mean)}</td>
          <td>${formatDayCellShort(d.warmest_mean)}</td>
          <td><div class="tag-stack">${statusTags.join("")}</div></td>
        `;

        const detailTr = document.createElement("tr");
        detailTr.className = "detail-row hidden";
        detailTr.innerHTML = `
          <td colspan="6">
            <div class="detail-grid">
              <div class="detail-box">${formatRejectedList("中心像元", d.center)}</div>
              <div class="detail-box">${formatRejectedList("平均最低像元", d.coldest_mean)}</div>
              <div class="detail-box">${formatRejectedList("平均最高像元", d.warmest_mean)}</div>
            </div>
          </td>
        `;
        trRow.addEventListener("click", () => detailTr.classList.toggle("hidden"));
        tbody.appendChild(trRow);
        tbody.appendChild(detailTr);
      });
    }

    $("mdMetaContent").textContent = JSON.stringify(
      {
        filter_params: data.filter_params,
        outlier_stats: data.outlier_stats,
        traffic: data.traffic,
        warnings: data.warnings,
      },
      null,
      2
    );
  }

  // -------------------- Query submission --------------------

  function isValidIsoDate(raw) {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(raw)) return false;
    const [y, m, d] = raw.split("-").map(Number);
    if (m < 1 || m > 12 || d < 1 || d > 31) return false;
    const dt = new Date(Date.UTC(y, m - 1, d));
    return (
      dt.getUTCFullYear() === y &&
      dt.getUTCMonth() === m - 1 &&
      dt.getUTCDate() === d
    );
  }

  async function runMultidayQuery() {
    const lat = Number($("inputLat").value);
    const lon = Number($("inputLon").value);
    const startDate = $("inputStartDate").value.trim();
    const endDate = $("inputEndDate").value.trim();
    const satellites = getSelectedSatellites();
    const mode = $("selectModeMulti").value;
    const locateOpts = pendingLocateOptions;
    pendingLocateOptions = null;
    const windowRadiusKm = locateOpts ? locateOpts.window_radius_km : Number($("inputRadius").value);
    const keepFiles = $("checkKeepFiles").checked;
    const fetchMode = keepFiles ? "download" : $("selectFetchMode").value;
    const useZenFilter = $("checkMultiZenithFilter").checked;
    const maxZenith = useZenFilter ? Number($("inputZenith").value) : null;
    const filterBadQf = $("checkFilterBadQf").checked;
    const enableTemporalFilter = $("checkTemporalFilter").checked;
    const minBtC = Number($("inputMinBtC").value);
    const maxBtC = Number($("inputMaxBtC").value);
    const madZThreshold = Number($("inputMadZ").value);
    const minDeviationK = Number($("inputMinDevK").value);

    if (!Number.isFinite(lat) || lat < -90 || lat > 90 || !Number.isFinite(lon) || lon < -180 || lon > 180) {
      showError("请输入有效的经纬度。", "参数错误");
      return;
    }
    if (!Number.isFinite(windowRadiusKm) || windowRadiusKm < 0.5 || windowRadiusKm > 100) {
      showError("搜索半径应在 0.5 到 100 km 之间。", "参数错误");
      return;
    }
    if (!isValidIsoDate(startDate) || !isValidIsoDate(endDate)) {
      showError("请输入有效的开始日期与结束日期（YYYY-MM-DD）。", "日期格式错误");
      return;
    }
    if (satellites.length !== 1) {
      showError("多日平均模式下仅允许选择 1 颗 VIIRS 卫星。", "参数错误");
      return;
    }

    if (!heatmapDrilldownPending) heatmapViewStack = [];
    if (!heatmapDrilldownPending) coordinateMatchFocus = null;

    setLoading(true);
    $("loadingSubtitle").textContent = `正在启动 ${satLabel(satellites[0])} 多日平均任务（${startDate} ~ ${endDate}）…`;

    try {
      const startResp = await fetch("/api/multiday", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          lat,
          lon,
          start_date: startDate,
          end_date: endDate,
          satellite: satellites[0],
          mode,
          window_radius_km: windowRadiusKm,
          keep_files: keepFiles,
          fetch_mode: fetchMode,
          max_zenith: maxZenith,
          filter_bad_qf: filterBadQf,
          enable_temporal_filter: enableTemporalFilter,
          min_bt_c: minBtC,
          max_bt_c: maxBtC,
          mad_z_threshold: madZThreshold,
          min_deviation_k: minDeviationK,
          drilldown: heatmapDrilldownPending,
          ...(locateOpts ? {
            grid_half_cells: locateOpts.grid_half_cells,
            clip_center_lat: locateOpts.clip_center_lat,
            clip_center_lon: locateOpts.clip_center_lon,
            clip_radius_km: locateOpts.clip_radius_km,
            cache_only: locateOpts.cache_only,
          } : {}),
        }),
      });
      const startPayload = await startResp.json();
      if (!startResp.ok || startPayload.error) {
        heatmapDrilldownPending = false;
        setLoading(false);
        showError(startPayload.error || `HTTP ${startResp.status}`, "查询失败");
        $("emptyState").classList.remove("hidden");
        return;
      }

      const jobId = startPayload.job_id;
      const poll = async () => {
        try {
          const r = await fetch(`/api/multiday/${jobId}`);
          const job = await r.json();
          if (!r.ok) {
            heatmapDrilldownPending = false;
            setLoading(false);
            showError(job.error || `HTTP ${r.status}`, "任务状态查询失败");
            $("emptyState").classList.remove("hidden");
            return;
          }
          if (job.status === "running") {
            updateLoadingProgress(job.progress, job.system_network);
            pollTimer = setTimeout(poll, 1000);
          } else if (job.status === "done" && job.result) {
            setLoading(false);
            const wasDrilldown = heatmapDrilldownPending;
            if (wasDrilldown && currentResult) heatmapViewStack.push(currentResult);
            heatmapDrilldownPending = false;
            renderMultidayResult(job.result);
            if (!wasDrilldown) await loadHistory();
            await checkHealth();
          } else {
            heatmapDrilldownPending = false;
            setLoading(false);
            showError(job.error || "多日平均任务失败。", "查询失败");
            $("emptyState").classList.remove("hidden");
          }
        } catch (err) {
          heatmapDrilldownPending = false;
          setLoading(false);
          showError(`轮询任务失败：${err.message || err}`, "网络异常");
          $("emptyState").classList.remove("hidden");
        }
      };
      pollTimer = setTimeout(poll, 600);
    } catch (err) {
      heatmapDrilldownPending = false;
      setLoading(false);
      showError(`启动多日平均任务失败：${err.message || err}`, "请求失败");
      $("emptyState").classList.remove("hidden");
    }
  }

  async function runQuery(e) {
    if (e) e.preventDefault();
    if (queryMode === "multiday") {
      await runMultidayQuery();
      return;
    }
    const lat = Number($("inputLat").value);
    const lon = Number($("inputLon").value);
    const date = $("inputDate").value.trim();
    const mode = $("selectMode").value;
    const satellites = getSelectedSatellites();
    const maxZenith = Number($("inputZenith").value);
    const locateOpts = pendingLocateOptions;
    pendingLocateOptions = null;
    const windowRadiusKm = locateOpts ? locateOpts.window_radius_km : Number($("inputRadius").value);
    const keepFiles = $("checkKeepFiles").checked;
    const fetchMode = keepFiles ? "download" : $("selectFetchMode").value;

    if (!satellites.length) {
      showError("请至少勾选一颗卫星数据源（NOAA-20 / NOAA-21 / Suomi NPP）。", "参数错误");
      return;
    }

    if (fetchMode === "range") {
      $("loadingSubtitle").textContent = `已启用 HTTP Range 省流量分片读取，正在查询 ${satellites.map((s) => satLabel(s)).join("、")} 的目标区域数据块。`;
    } else {
      $("loadingSubtitle").textContent = `正在下载完整 L1B / GEO NetCDF-4 文件（${satellites.map((s) => satLabel(s)).join("、")}），可能耗时数十秒至数分钟，请耐心等待。`;
    }

    if (!Number.isFinite(lat) || lat < -90 || lat > 90) {
      showError("请输入有效的纬度（-90 到 90 之间）。", "参数错误");
      return;
    }
    if (!Number.isFinite(lon) || lon < -180 || lon > 180) {
      showError("请输入有效的经度（-180 到 180 之间）。", "参数错误");
      return;
    }
    if (!isValidIsoDate(date)) {
      showError("请输入有效的 UTC 日期，格式严格为 YYYY-MM-DD（例如：2026-01-15）。", "日期格式错误");
      $("inputDate").focus();
      return;
    }
    if (!Number.isFinite(maxZenith) || maxZenith <= 0 || maxZenith > 80) {
      showError("最大 sensor_zenith 阈值应在 1° 到 80° 之间。", "参数错误");
      return;
    }
    if (!Number.isFinite(windowRadiusKm) || windowRadiusKm < 0.5 || windowRadiusKm > 100) {
      showError("搜索半径应在 0.5 到 100 km 之间。", "参数错误");
      return;
    }

    if (!heatmapDrilldownPending) {
      heatmapViewStack = [];
      coordinateMatchFocus = null;
    }

    setLoading(true);
    try {
      await startSystemNetworkPolling();
      const resp = await fetch("/api/query", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          lat,
          lon,
          date,
          mode,
          satellites,
          max_zenith: maxZenith,
          window_radius_km: windowRadiusKm,
          keep_files: keepFiles,
          fetch_mode: fetchMode,
          drilldown: heatmapDrilldownPending,
          ...(locateOpts ? {
            grid_half_cells: locateOpts.grid_half_cells,
            clip_center_lat: locateOpts.clip_center_lat,
            clip_center_lon: locateOpts.clip_center_lon,
            clip_radius_km: locateOpts.clip_radius_km,
            cache_only: locateOpts.cache_only,
          } : {}),
        }),
      });
      const rawText = await resp.text();
      let payload = null;
      try {
        payload = rawText ? JSON.parse(rawText) : {};
      } catch {
        throw new Error(`服务端返回非 JSON 响应 (HTTP ${resp.status})，请查看启动终端中的 Flask 报错日志。`);
      }
      if (!resp.ok || payload.error) {
        heatmapDrilldownPending = false;
        showError(payload.error || `HTTP ${resp.status}`, "查询失败");
        $("emptyState").classList.remove("hidden");
        return;
      }
      const wasDrilldown = heatmapDrilldownPending;
      if (wasDrilldown && currentResult) heatmapViewStack.push(currentResult);
      renderResult(payload);
      heatmapDrilldownPending = false;
      if (!wasDrilldown) await loadHistory();
      await checkHealth();
    } catch (err) {
      heatmapDrilldownPending = false;
      showError(`网络或服务请求异常：${err.message || err}`, "请求失败");
      $("emptyState").classList.remove("hidden");
    } finally {
      setLoading(false);
    }
  }

  // -------------------- Export JSON --------------------

  function exportCurrentJson() {
    if (!currentResult) return;
    const q = currentResult.query || {};
    const fname = `viirs_i5_${q.date || "result"}_${fmtNum(q.lat, 3)}_${fmtNum(q.lon, 3)}.json`;
    const blob = new Blob([JSON.stringify(currentResult, null, 2)], {
      type: "application/json;charset=utf-8",
    });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = fname;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  }

  // -------------------- History --------------------

  async function loadHistory() {
    const list = $("historyList");
    try {
      const resp = await fetch("/api/history?limit=25");
      const items = await resp.json();
      if (!items.length) {
        list.innerHTML = `<p class="empty-hint">暂无查询记录。</p>`;
        return;
      }
      list.innerHTML = "";
      items.forEach((item) => {
        const el = document.createElement("div");
        el.className = "saved-item";
        const isMultiHist = String(item.target_date || "").includes("~") || String(item.status || "").startsWith("multiday");
        const btText = item.recommended_bt_c !== null && item.recommended_bt_c !== undefined
          ? `${fmtNum(item.recommended_bt_c, 1)}°C${isMultiHist ? " 均" : ""}`
          : (item.status === "all_cloudy" ? "旧版判云" : "无值");
        const statusCls = (item.status === "ok" || item.status === "multiday_ok")
          ? "badge-ok"
          : ((item.status === "all_cloudy" || item.status === "zenith_exceeded" || item.status === "multiday_partial") ? "badge-warn" : "badge-muted");

        el.innerHTML = `
          <div class="saved-item-top">
            <div>
              <div class="saved-item-title">${escapeHtml(item.name || item.target_date)}</div>
              <div class="saved-item-coordinate">${fmtNum(item.lat, 3)}, ${fmtNum(item.lon, 3)}</div>
              <div class="saved-item-meta">${escapeHtml(item.source_used || item.mode)} · ${item.pass_count} 轨</div>
            </div>
            <span class="badge ${statusCls}">${escapeHtml(btText)}</span>
          </div>
          ${item.note ? `<div class="saved-item-note">${escapeHtml(item.note)}</div>` : ""}
          <div class="saved-item-actions">
            <button type="button" class="btn-link act-edit">命名/备注</button>
            <button type="button" class="btn-link act-view">查看缓存结果</button>
            <button type="button" class="btn-link act-refill">回填重查</button>
            <button type="button" class="icon-del act-del" style="margin-left:auto;" title="删除记录">×</button>
          </div>
          <div class="history-editor hidden">
            <input class="history-name" type="text" maxlength="120" placeholder="这次查询的名称" value="${escapeHtml(item.name || "")}" />
            <textarea class="history-note" rows="2" maxlength="2000" placeholder="备注">${escapeHtml(item.note || "")}</textarea>
            <button type="button" class="btn btn-secondary btn-sm act-save-meta">保存名称和备注</button>
          </div>
        `;

        el.querySelector(".act-edit").addEventListener("click", () => {
          el.querySelector(".history-editor").classList.toggle("hidden");
        });
        el.querySelector(".act-save-meta").addEventListener("click", async () => {
          const response = await fetch(`/api/history/${item.id}`, {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              name: el.querySelector(".history-name").value,
              note: el.querySelector(".history-note").value,
            }),
          });
          if (response.ok) await loadHistory();
        });

        el.querySelector(".act-view").addEventListener("click", async () => {
          const r = await fetch(`/api/history/${item.id}`);
          if (!r.ok) return;
          const detail = await r.json();
          if (detail.result) {
            clearError();
            heatmapViewStack = [];
            renderResult(detail.result);
          }
        });
        el.querySelector(".act-refill").addEventListener("click", async () => {
          $("inputLat").value = item.lat;
          $("inputLon").value = item.lon;
          $("coordPaste").value = `${item.lat}, ${item.lon}`;
          try {
            const r = await fetch(`/api/history/${item.id}`);
            if (r.ok) {
              const detail = await r.json();
              const res = detail?.result || {};
              if (res.query_type === "multiday") {
                setQueryMode("multiday");
                $("inputStartDate").value = res.query?.start_date || "";
                $("inputEndDate").value = res.query?.end_date || "";
                $("selectModeMulti").value = res.query?.mode || "auto";
                if (res.query?.window_radius_km) $("inputRadius").value = res.query.window_radius_km;
                setSelectedSatellites([res.satellite || "noaa20"]);
              } else {
                setQueryMode("single");
                $("inputDate").value = item.target_date;
                $("selectMode").value = item.mode || "auto";
                $("inputZenith").value = item.max_zenith || 30;
                const sats = res.query?.satellites || res.satellites_used;
                if (Array.isArray(sats) && sats.length) {
                  setSelectedSatellites(sats);
                }
              }
            }
          } catch {
            $("inputDate").value = item.target_date;
          }
          $("inputLat").scrollIntoView({ behavior: "smooth", block: "center" });
        });
        el.querySelector(".act-del").addEventListener("click", async () => {
          const label = item.name || item.target_date || `ID ${item.id}`;
          if (!confirm(`确定要删除查询记录“${label}”吗？`)) return;
          await fetch(`/api/history/${item.id}`, { method: "DELETE" });
          await loadHistory();
        });
        list.appendChild(el);
      });
    } catch {
      list.innerHTML = `<p class="empty-hint">历史记录加载失败。</p>`;
    }
  }

  // -------------------- Saved Date Ranges --------------------

  async function loadDateRanges(selectedId = "") {
    const sel = $("selectSavedDateRange");
    const delBtn = $("btnDeleteSavedDateRange");
    if (!sel) return;
    try {
      const resp = await fetch("/api/date-ranges", { cache: "no-store" });
      if (!resp.ok) return;
      const items = await resp.json();
      savedDateRanges = Array.isArray(items) ? items : [];
      sel.innerHTML = `<option value="">-- 选择已保存的日期范围 --</option>`;
      savedDateRanges.forEach((item) => {
        const opt = document.createElement("option");
        opt.value = String(item.id);
        opt.textContent = `${item.name}（${item.start_date} ~ ${item.end_date}）`;
        sel.appendChild(opt);
      });
      if (selectedId && savedDateRanges.some((x) => String(x.id) === String(selectedId))) {
        sel.value = String(selectedId);
      } else {
        sel.value = "";
      }
      if (delBtn) delBtn.classList.toggle("hidden", !sel.value);
    } catch {
      // Keep form usable if local list fails to load.
    }
  }

  function openSaveDateRangeBox() {
    const startDate = $("inputStartDate").value.trim();
    const endDate = $("inputEndDate").value.trim();
    if (!isValidIsoDate(startDate) || !isValidIsoDate(endDate)) {
      showError("请先填写有效的开始日期和结束日期（YYYY-MM-DD）。", "日期格式错误");
      return;
    }
    if (endDate < startDate) {
      showError("结束日期不能早于开始日期。", "日期范围无效");
      return;
    }
    clearError();
    $("saveDateRangeBox").classList.remove("hidden");
    $("inputDateRangeName").value = "";
    $("inputDateRangeName").focus();
  }

  async function saveCurrentDateRange() {
    const name = $("inputDateRangeName").value.trim();
    const startDate = $("inputStartDate").value.trim();
    const endDate = $("inputEndDate").value.trim();
    if (!name) {
      showError("请为该日期范围输入名称。", "参数错误");
      $("inputDateRangeName").focus();
      return;
    }
    if (!isValidIsoDate(startDate) || !isValidIsoDate(endDate) || endDate < startDate) {
      showError("请检查开始日期和结束日期是否有效（YYYY-MM-DD）。", "日期范围无效");
      return;
    }
    const resp = await fetch("/api/date-ranges", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, start_date: startDate, end_date: endDate }),
    });
    const data = await resp.json();
    if (!resp.ok || data.error) {
      showError(data.error || "保存日期范围失败。", "保存失败");
      return;
    }
    clearError();
    $("saveDateRangeBox").classList.add("hidden");
    $("inputDateRangeName").value = "";
    await loadDateRanges(data.id);
  }

  async function deleteSelectedDateRange() {
    const sel = $("selectSavedDateRange");
    const id = sel?.value;
    if (!id) return;
    const item = savedDateRanges.find((x) => String(x.id) === String(id));
    const label = item ? item.name : id;
    if (!confirm(`确定要删除已保存的日期范围“${label}”吗？`)) return;
    const resp = await fetch(`/api/date-ranges/${id}`, { method: "DELETE" });
    if (resp.ok) {
      await loadDateRanges();
    } else {
      const data = await resp.json().catch(() => ({}));
      showError(data.error || "删除日期范围失败。", "删除失败");
    }
  }

  // -------------------- Storage Config --------------------

  async function loadStorageConfig() {
    const input = $("inputStorageDir");
    if (!input) return;
    try {
      const resp = await fetch("/api/config/storage", { cache: "no-store" });
      if (!resp.ok) return;
      const cfg = await resp.json();
      currentStorageDir = cfg.data_dir || "";
      input.value = currentStorageDir;
      input.title = `配置文件：${cfg.config_file || ".env"}\n数据库：${cfg.db_path || ""}\n补丁缓存：${cfg.patch_cache_dir || ""}`;
    } catch {
      // Ignore quietly on initial load.
    }
  }

  async function applyStorageDir() {
    const input = $("inputStorageDir");
    const btn = $("btnSaveStorageDir");
    if (!input) return;
    const nextDir = input.value.trim();
    if (!nextDir) {
      showError("请填写有效的数据存储目录路径。", "路径无效");
      input.focus();
      return;
    }
    if (currentStorageDir && nextDir === currentStorageDir) {
      clearError();
      return;
    }
    if (!confirm(`确定将数据存储目录切换为以下路径吗？\n\n${nextDir}\n\n原目录中的数据不会被删除；程序将写入根目录 .env 配置并在新目录下读写补丁缓存、查询记录、坐标注释与保存的日期范围。`)) {
      input.value = currentStorageDir;
      return;
    }
    if (btn) btn.disabled = true;
    try {
      const resp = await fetch("/api/config/storage", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ data_dir: nextDir }),
      });
      const data = await resp.json();
      if (!resp.ok || data.error) {
        showError(data.error || "切换数据存储目录失败。", "配置失败");
        input.value = currentStorageDir;
        return;
      }
      clearError();
      currentStorageDir = data.data_dir || nextDir;
      input.value = currentStorageDir;
      input.title = `配置文件：${data.config_file || ".env"}\n数据库：${data.db_path || ""}\n补丁缓存：${data.patch_cache_dir || ""}`;
      if (btn) {
        const orig = btn.textContent;
        btn.textContent = "已应用";
        setTimeout(() => { btn.textContent = orig; }, 1400);
      }
      await Promise.all([checkHealth(), loadHistory(), loadAnnotations(), loadDateRanges()]);
    } catch (err) {
      showError(`切换数据存储目录失败：${err.message || err}`, "请求失败");
      input.value = currentStorageDir;
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  // -------------------- Init --------------------

  document.addEventListener("DOMContentLoaded", () => {
    $("inputDate").value = defaultYesterdayUtc();
    $("inputStartDate").value = defaultDaysAgoUtc(31);
    $("inputEndDate").value = defaultYesterdayUtc();

    $("tabSingle").addEventListener("click", () => setQueryMode("single"));
    $("tabMultiday").addEventListener("click", () => setQueryMode("multiday"));

    $("queryForm").addEventListener("submit", runQuery);
    $("btnSplitCoords").addEventListener("click", () => applyCoordSplit($("coordPaste").value));
    $("coordPaste").addEventListener("paste", (ev) => {
      const text = (ev.clipboardData || window.clipboardData).getData("text");
      if (parseCoordPair(text)) {
        setTimeout(() => applyCoordSplit(text), 0);
      }
    });
    // Also support pasting "lat, lon" directly into lat or lon input
    ["inputLat", "inputLon"].forEach((id) => {
      $(id).addEventListener("paste", (ev) => {
        const text = (ev.clipboardData || window.clipboardData).getData("text");
        const parsed = parseCoordPair(text);
        if (parsed) {
          ev.preventDefault();
          $("inputLat").value = parsed.lat;
          $("inputLon").value = parsed.lon;
          $("coordPaste").value = `${parsed.lat}, ${parsed.lon}`;
        }
      });
    });

    $("btnExportJson").addEventListener("click", exportCurrentJson);
    $("btnMdExportJson").addEventListener("click", exportCurrentJson);
    $("btnCopyColdest").addEventListener("click", () => {
      copyTextToClipboard($("btnCopyColdest").dataset.coord, $("btnCopyColdest"));
    });
    $("btnCopyWarmest").addEventListener("click", () => {
      copyTextToClipboard($("btnCopyWarmest").dataset.coord, $("btnCopyWarmest"));
    });
    $("btnCopyMdCold").addEventListener("click", () => {
      copyTextToClipboard($("btnCopyMdCold").dataset.coord, $("btnCopyMdCold"));
    });
    $("btnCopyMdWarm").addEventListener("click", () => {
      copyTextToClipboard($("btnCopyMdWarm").dataset.coord, $("btnCopyMdWarm"));
    });
    $("btnRefreshHistory").addEventListener("click", loadHistory);
    $("heatmapFullWidthBtn").addEventListener("click", () => {
      const expanded = document.documentElement.classList.toggle("heatmap-screenshot-mode");
      $("heatmapCard").querySelector(".heatmap-wrap").classList.toggle("screenshot-expanded", expanded);
      $("heatmapFullWidthBtn").textContent = expanded ? "恢复图表内滚动" : "展开完整图";
      $("heatmapFullWidthBtn").setAttribute("aria-pressed", String(expanded));
      if (expanded) {
        requestAnimationFrame(() => $("heatmapCard").scrollIntoView({ behavior: "smooth", block: "start" }));
      }
    });
    $("heatmapBackBtn").addEventListener("click", () => {
      const previous = heatmapViewStack.pop();
      if (!previous) return;
      coordinateMatchFocus = null;
      const q = previous.query || {};
      setQueryMode(previous.query_type === "single" ? "single" : "multiday");
      $("inputLat").value = q.lat ?? "";
      $("inputLon").value = q.lon ?? "";
      $("coordPaste").value = `${q.lat ?? ""}, ${q.lon ?? ""}`;
      $("inputRadius").value = q.window_radius_km ?? 2.5;
      if (previous.query_type === "single") {
        $("inputDate").value = q.date || "";
        $("selectMode").value = q.mode || "auto";
        $("inputZenith").value = q.max_zenith ?? 30;
        setSelectedSatellites(q.satellites || previous.satellites_used || []);
        renderResult(previous);
      } else {
        renderMultidayResult(previous);
      }
    });
    $("singleHeatmapBackBtn").addEventListener("click", () => {
      const previous = heatmapViewStack.pop();
      if (!previous) return;
      coordinateMatchFocus = null;
      const q = previous.query || {};
      setQueryMode(previous.query_type === "single" ? "single" : "multiday");
      $("inputLat").value = q.lat ?? "";
      $("inputLon").value = q.lon ?? "";
      $("coordPaste").value = `${q.lat ?? ""}, ${q.lon ?? ""}`;
      $("inputRadius").value = q.window_radius_km ?? 2.5;
      if (previous.query_type === "single") {
        $("inputDate").value = q.date || "";
        $("selectMode").value = q.mode || "auto";
        $("inputZenith").value = q.max_zenith ?? 30;
        setSelectedSatellites(q.satellites || previous.satellites_used || []);
        renderResult(previous);
      } else renderMultidayResult(previous);
    });
    $("heatmapMatchBtn").addEventListener("click", () => matchCoordinateToPixel("heatmapMatchCoord"));
    $("heatmapExportHtmlBtn").addEventListener("click", exportCoordinateCenteredHeatmapHtml);
    $("singleHeatmapMatchBtn").addEventListener("click", () => matchCoordinateToPixel("singleHeatmapMatchCoord"));
    $("singleHeatmapExportHtmlBtn").addEventListener("click", exportCoordinateCenteredSingleHeatmapHtml);
    $("btnSaveDateRange").addEventListener("click", openSaveDateRangeBox);
    $("btnConfirmSaveDateRange").addEventListener("click", saveCurrentDateRange);
    $("btnCancelSaveDateRange").addEventListener("click", () => {
      $("saveDateRangeBox").classList.add("hidden");
      $("inputDateRangeName").value = "";
    });
    $("inputDateRangeName").addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") {
        ev.preventDefault();
        saveCurrentDateRange();
      } else if (ev.key === "Escape") {
        $("saveDateRangeBox").classList.add("hidden");
      }
    });
    $("selectSavedDateRange").addEventListener("change", () => {
      const id = $("selectSavedDateRange").value;
      $("btnDeleteSavedDateRange").classList.toggle("hidden", !id);
      if (!id) return;
      const item = savedDateRanges.find((x) => String(x.id) === String(id));
      if (item) {
        $("inputStartDate").value = item.start_date;
        $("inputEndDate").value = item.end_date;
      }
    });
    $("btnDeleteSavedDateRange").addEventListener("click", deleteSelectedDateRange);
    $("btnSaveStorageDir").addEventListener("click", applyStorageDir);
    $("inputStorageDir").addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") {
        ev.preventDefault();
        applyStorageDir();
      }
    });
    $("singleHeatmapFullWidthBtn").addEventListener("click", () => {
      const expanded = document.documentElement.classList.toggle("heatmap-screenshot-mode");
      $("singleHeatmapWrap").classList.toggle("screenshot-expanded", expanded);
      $("singleHeatmapFullWidthBtn").textContent = expanded ? "恢复图表内滚动" : "展开完整图";
      $("singleHeatmapFullWidthBtn").setAttribute("aria-pressed", String(expanded));
      if (expanded) requestAnimationFrame(() => $("singleHeatmapCard").scrollIntoView({ behavior: "smooth", block: "start" }));
    });
    $("btnAddAnnotation").addEventListener("click", addHeatmapAnnotation);
    $("annotationCoord").addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") {
        ev.preventDefault();
        addHeatmapAnnotation();
      }
    });
    $("heatmapMatchCoord").addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") {
        ev.preventDefault();
        matchCoordinateToPixel();
      }
    });
    $("singleHeatmapMatchCoord").addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") {
        ev.preventDefault();
        matchCoordinateToPixel("singleHeatmapMatchCoord");
      }
    });
    $("btnClearPatchCache").addEventListener("click", async () => {
      if (!confirm("确定要清理本地小补丁缓存吗？（不影响历史结果；清理后下次多日查询将重新拉取）")) return;
      const r = await fetch("/api/cache/patches", { method: "DELETE" });
      if (r.ok) {
        await checkHealth();
      }
    });
    $("btnClearHistory").addEventListener("click", async () => {
      if (!confirm("确定要清空全部查询历史记录吗？")) return;
      const r = await fetch("/api/history", { method: "DELETE" });
      if (r.ok) {
        await loadHistory();
        await checkHealth();
      }
    });

    document.addEventListener("click", (ev) => {
      if (pinnedHeatmapCell && !ev.target.closest(".hm-cell") && !ev.target.closest(".heatmap-tooltip")) {
        pinnedHeatmapCell = null;
        $("mdHeatmapTooltip").classList.add("hidden");
      }
    });

    $("btnToggleAllSats").addEventListener("click", () => {
      const boxes = Array.from(document.querySelectorAll('input[name="satellite"]'));
      const allChecked = boxes.every((el) => el.checked);
      if (allChecked) {
        setSelectedSatellites(["noaa20"]);
      } else {
        setSelectedSatellites(boxes.map((el) => el.value));
      }
    });
    document.querySelectorAll('input[name="satellite"]').forEach((el) => {
      el.addEventListener("change", updateToggleAllSatsLabel);
    });
    updateToggleAllSatsLabel();

    $("checkKeepFiles").addEventListener("change", () => {
      if ($("checkKeepFiles").checked) {
        $("selectFetchMode").value = "download";
        $("selectFetchMode").disabled = true;
      } else {
        $("selectFetchMode").disabled = false;
        $("selectFetchMode").value = "range";
      }
    });

    checkHealth();
    loadStorageConfig();
    loadHistory();
    loadAnnotations();
    loadDateRanges();
  });
})();
