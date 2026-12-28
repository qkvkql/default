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

  function renderHeatmap(gridShape, cells) {
    const container = $("mdHeatmapGrid");
    const legend = $("heatmapLegend");
    const tooltip = $("mdHeatmapTooltip");
    pinnedHeatmapCell = null;
    selectedHeatmapCell = null;
    tooltip.classList.add("hidden");
    container.innerHTML = "";

    const rows = gridShape?.[0] || 0;
    const cols = gridShape?.[1] || 0;
    if (!rows || !cols || !Array.isArray(cells) || !cells.length) {
      legend.innerHTML = "";
      return;
    }

    const vals = cells.map((c) => c.mean_bt_c).filter((v) => v !== null && v !== undefined && Number.isFinite(Number(v))).map(Number);
    const minVal = vals.length ? Math.min(...vals) : -50;
    const maxVal = vals.length ? Math.max(...vals) : -20;

    legend.innerHTML = `<span>${fmtNum(minVal, 1)}°C</span><span class="hm-legend-bar"></span><span>${fmtNum(maxVal, 1)}°C</span>`;

    const cellMap = new Map();
    cells.forEach((c) => cellMap.set(`${c.row},${c.col}`, c));
    const nativePixelSpacing = Number(currentResult?.grid_spacing_km || 0) <= 0.3751;
    const isDetailView = nativePixelSpacing && rows * cols <= 100 * 100;
    const canZoom = !isDetailView;

    const px = cols > 35 ? 12 : (cols > 23 ? 18 : 26);
    container.style.gridTemplateColumns = `repeat(${cols}, ${px}px)`;

    for (let r = rows - 1; r >= 0; r--) {
      for (let c = 0; c < cols; c++) {
        const div = document.createElement("div");
        div.style.width = `${px}px`;
        div.style.height = `${px}px`;
        const info = cellMap.get(`${r},${c}`);
        if (!info) {
          div.className = "hm-cell hm-outside";
        } else if (info.mean_bt_c === null || info.mean_bt_c === undefined) {
          div.className = "hm-cell hm-nodata";
          div.textContent = "·";
        } else {
          div.className = "hm-cell";
          div.style.background = tempToColor(Number(info.mean_bt_c), minVal, maxVal);
          if (info.is_coldest) {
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
            const role = info.is_coldest
              ? " [平均最低]"
              : (info.is_warmest ? " [平均最高]" : (info.is_center ? " [中心]" : ""));
            tooltip.innerHTML = `<div class="heatmap-tooltip-text">${escapeHtml(
              `${fmtNum(info.mean_bt_c, 2)}°C${role}\n` +
              `(${fmtNum(info.lat, 5)}, ${fmtNum(info.lon, 5)})\n` +
              `距中心 ${fmtNum(info.distance_km, 2)} km · 有效 ${info.valid_days} 天\n` +
              `网格点多日均温 · 间距 ${fmtNum(currentResult?.grid_spacing_km, 3)} km`
            )}</div>${canZoom ? `<button type="button" class="btn-link heatmap-zoom-btn">查看此处细节</button>` : ""}`;
            tooltip.classList.remove("hidden");
            const left = Math.min(ev.clientX + 12, window.innerWidth - tooltip.offsetWidth - 12);
            const top = Math.min(ev.clientY + 12, window.innerHeight - tooltip.offsetHeight - 12);
            tooltip.style.left = `${Math.max(12, left)}px`;
            tooltip.style.top = `${Math.max(12, top)}px`;
            if (pinned) pinnedHeatmapCell = div;
          };
          div.addEventListener("click", (ev) => {
            ev.stopPropagation();
            if (pinnedHeatmapCell === div) {
              pinnedHeatmapCell = null;
              selectedHeatmapCell = null;
              tooltip.classList.add("hidden");
            } else {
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
      }
    }
    updateHeatmapNavigation();
  }

  function updateHeatmapNavigation() {
    const back = $("heatmapBackBtn");
    const crumb = $("heatmapBreadcrumb");
    if (!back || !crumb) return;
    back.classList.toggle("hidden", heatmapViewStack.length === 0);
    const radius = Number(currentResult?.query?.window_radius_km || 0);
    const spacing = Number(currentResult?.grid_spacing_km || 0);
    crumb.textContent = `当前半径 ${fmtNum(radius, 1)} km · 网格间距 ${fmtNum(spacing, 3)} km`;
  }

  function zoomIntoHeatmapCell(info) {
    if (!info || heatmapDrilldownPending) return;
    const q = currentResult?.query || {};
    const currentRadius = Number(q.window_radius_km || 0);
    const spacing = Number(currentResult?.grid_spacing_km || 0.375);
    const edgeSafeRadius = Math.max(0.5, currentRadius - Number(info.distance_km || 0) + spacing);
    const nextRadius = Math.max(0.5, Math.min(currentRadius / 4, edgeSafeRadius));
    if (!(nextRadius < currentRadius)) return;

    $("inputLat").value = info.lat;
    $("inputLon").value = info.lon;
    $("coordPaste").value = `${info.lat}, ${info.lon}`;
    $("inputRadius").value = nextRadius;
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

  function renderMultidayResult(data) {
    currentResult = data;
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
    const windowRadiusKm = Number($("inputRadius").value);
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
    const windowRadiusKm = Number($("inputRadius").value);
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
        showError(payload.error || `HTTP ${resp.status}`, "查询失败");
        $("emptyState").classList.remove("hidden");
        return;
      }
      renderResult(payload);
      await loadHistory();
      await checkHealth();
    } catch (err) {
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
          await fetch(`/api/history/${item.id}`, { method: "DELETE" });
          await loadHistory();
        });
        list.appendChild(el);
      });
    } catch {
      list.innerHTML = `<p class="empty-hint">历史记录加载失败。</p>`;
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
      const q = previous.query || {};
      $("inputLat").value = q.lat ?? "";
      $("inputLon").value = q.lon ?? "";
      $("coordPaste").value = `${q.lat ?? ""}, ${q.lon ?? ""}`;
      $("inputRadius").value = q.window_radius_km ?? 2.5;
      renderMultidayResult(previous);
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
    loadHistory();
  });
})();
