from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from copy import copy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from openpyxl import load_workbook


sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "Overall Configuration"))
from my_stations_metadata import get_my_stations_metadata_path, set_my_stations_metadata_path

HOST = "127.0.0.1"
PORT = 8765
WRITE_LOCK = threading.Lock()
REQUIRED_HEADERS = ("min", "max", "avg")
IDENTITY_HEADERS = ("id", "serial_id", "USAF", "rp5", "WBAN", "cn_name", "level1", "country")


def current_workbook_path(payload):
    path = get_my_stations_metadata_path().resolve()
    if payload.get("workbook_path") != str(path):
        raise ValueError("共享工作簿路径已变化，请重新载入后再编辑。")
    return path


PAGE = r'''<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>气象站数据编辑器</title>
  <style>
    :root { color-scheme: light; font-family: "Segoe UI", "Microsoft YaHei", sans-serif; color: #18212f; background: #f4f6f9; }
    * { box-sizing: border-box; }
    body { margin: 0; }
    header { background: #fff; border-bottom: 1px solid #dbe1e9; padding: 18px 24px; }
    h1 { font-size: 20px; margin: 0 0 5px; }
    .sub { color: #637083; font-size: 13px; }
    .pathbar { display:flex; gap:9px; align-items:center; max-width:1360px; margin:14px auto 0; }
    .pathbar label { color:#526176; font-size:13px; white-space:nowrap; }
    .pathbar input { flex:1; min-width:180px; height:38px; border:1px solid #c9d2df; border-radius:7px; padding:0 10px; font:inherit; }
    main { max-width: 1360px; margin: 20px auto; padding: 0 18px; }
    .toolbar { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; margin-bottom: 12px; }
    input, select, button { font: inherit; }
    .search, select { height: 38px; border: 1px solid #c9d2df; border-radius: 7px; background: #fff; padding: 0 10px; }
    .search { min-width: 250px; }
    button { border: 1px solid #b9c4d2; background: #fff; border-radius: 7px; height: 36px; padding: 0 13px; cursor: pointer; color: #1c2a3a; }
    button:hover { background: #f1f5fa; }
    button.primary { background: #175cd3; color: #fff; border-color: #175cd3; }
    button.primary:hover { background: #124bb2; }
    button:disabled { opacity: .5; cursor: default; }
    .status { color: #5b6676; font-size: 13px; margin-left: auto; }
    .hint { font-size: 12px; color: #667386; margin: 0 0 10px; }
    .validation-notice { margin: 0 0 10px; padding: 9px 12px; border: 1px solid #e8c76a; border-radius: 6px; color: #704d00; background: #fff9e8; font-size: 13px; white-space: pre-wrap; }
    .table-wrap { overflow: auto; max-height: calc(100vh - 205px); background: white; border: 1px solid #dbe1e9; border-radius: 9px; }
    table { width: 100%; border-collapse: separate; border-spacing: 0; min-width: 1306px; table-layout: fixed; }
    th:nth-child(1), td.station-id { width: 65px; }
    th:nth-child(2), td.serial-id { width: 60px; padding-left: 4px; padding-right: 4px; }
    th:nth-child(3), td.province { width: 130px; }
    th:nth-child(4), td.station-name { width: 220px; }
    th:nth-child(5), th:nth-child(6), th:nth-child(7), td.num { width: 138px; }
    th:nth-child(8), td.status-column { width: 75px; }
    th:nth-child(9), td.action { width: 110px; }
    th:nth-child(10), td.country { width: 120px; }
    th:nth-child(11), td.clear-column { width: 110px; }
    th { position: sticky; top: 0; background: #eef2f7; z-index: 2; text-align: center; font-size: 12px; color: #425166; padding: 10px; border-bottom: 1px solid #dbe1e9; }
    td { padding: 6px 8px; border-bottom: 1px solid #edf0f4; font-size: 13px; }
    tbody tr:nth-child(odd) td { background: #fff; }
    tbody tr:nth-child(even) td { background: #f3f7fc; }
    tbody tr:hover td { background: #eaf2ff; }
    td.num { width: 138px; }
    td.action { width: 110px; }
    .station-id { position: relative; overflow: visible; color: #6a7482; width: 65px; font-variant-numeric: tabular-nums; }
    .id-button { border: 0; background: transparent; padding: 3px 4px; height: auto; color: #175cd3; font-variant-numeric: tabular-nums; text-decoration: underline; text-underline-offset: 2px; }
    .id-button:hover { background: #eaf2ff; }
    .id-menu { position: absolute; left: 4px; top: calc(100% - 2px); z-index: 8; min-width: 148px; padding: 5px; background: #fff; border: 1px solid #cbd4df; border-radius: 7px; box-shadow: 0 8px 24px #18212f33; }
    .id-menu[hidden] { display: none; }
    .id-menu button { width: 100%; text-align: left; border: 0; height: 32px; padding: 0 8px; }
    .move-banner { margin: 0 0 12px; padding: 11px 14px; border: 1px solid #f4c56a; border-radius: 7px; background: #fff8e7; color: #714b00; font-weight: 600; }
    tr.move-source td { background: #fff3cf; }
    .station-name { overflow: hidden; white-space: nowrap; }
    .cn-name-text { display: block; font-size: 20px; line-height: 1.2; white-space: nowrap; overflow: hidden; }
    .province { min-width: 130px; text-align: right; }
    .data-input { width: 100%; height: 42px; padding: 0 5px; border: 1px solid #cbd4df; border-radius: 5px; background: transparent; text-align: right; font-size: 20px; font-variant-numeric: tabular-nums; }
    .data-input[data-col="min"], .data-input[data-col="max"] { padding-right: 4ch; }
    .data-input[data-col="avg"] { padding-right: 3ch; }
    .data-input:focus { outline: 2px solid #8ab4f8; border-color: #5c91e5; background: #fff; }
    tr.dirty { outline: 2px solid #d92d20; outline-offset: -2px; }
    .dirty-mark { color: #b42318; font-size: 11px; white-space: nowrap; }
    .row-save { height: 30px; padding: 0 9px; font-size: 12px; }
    .row-clear { height: 30px; padding: 0 8px; font-size: 12px; white-space: nowrap; }
    .row-insert { height: 30px; padding: 0 6px; font-size: 12px; white-space: nowrap; }
    dialog { width: min(900px, calc(100vw - 24px)); max-height: 90vh; border: 1px solid #cbd4df; border-radius: 10px; padding: 0; box-shadow: 0 20px 60px #18212f33; }
    dialog::backdrop { background: #13203377; }
    .dialog-head, .dialog-foot { padding: 14px 18px; background: #f7f9fc; }
    .dialog-head { border-bottom: 1px solid #e0e5ec; }
    .dialog-foot { border-top: 1px solid #e0e5ec; display:flex; justify-content:flex-end; gap:8px; }
    .dialog-body { padding: 16px 18px; overflow:auto; max-height: 62vh; }
    .view-table { width: 100%; min-width: 0; table-layout: auto; border-collapse: collapse; }
    .view-table th { position: static; width: 150px; text-align: left; white-space: nowrap; }
    .view-table th, .view-table td { border-bottom: 1px solid #e5e9ef; user-select: text; }
    .view-table td { cursor: text; white-space: pre-wrap; overflow-wrap: anywhere; }
    .view-table td.coordinate-value { white-space: pre; tab-size: 4; font-family: Consolas, "Courier New", monospace; }
    .fields { display:grid; grid-template-columns: repeat(auto-fit, minmax(210px,1fr)); gap:10px; }
    .field label { display:block; color:#526176; font-size:12px; margin:0 0 4px; }
    .field input { width:100%; height:34px; border:1px solid #cbd4df; border-radius:5px; padding:0 8px; }
    .error { color: #b42318; }
    .empty { padding: 35px; text-align: center; color: #637083; }
    @media (max-width: 720px) { header { padding: 14px; } .pathbar { flex-wrap:wrap; } .pathbar input { order:3; flex-basis:100%; } main { margin: 12px auto; padding: 0 10px; } .status { width: 100%; margin-left: 0; } .table-wrap { max-height: calc(100vh - 250px); } }
  </style>
</head>
<body>
  <header>
    <h1>气象站数据编辑器</h1>
    <div class="sub" id="file-label">正在连接工作簿…</div>
    <div class="pathbar"><label for="workbook-path">工作簿路径</label><input id="workbook-path" type="text" spellcheck="false" placeholder="输入 .xlsx 完整路径"><button id="load-path" class="primary">载入并更新共享路径</button></div>
  </header>
  <main>
    <div id="move-banner" class="move-banner" hidden></div>
    <div class="toolbar">
      <input id="search" class="search" type="search" placeholder="搜索站点 ID、名称或代码">
      <select id="country"><option value="">所有国家</option></select>
      <select id="province"><option value="">所有省份</option></select>
      <button id="reload">重新载入</button>
      <button id="locate-unsaved" disabled>定位未保存</button>
      <button id="save-all" class="primary" disabled>保存所有未保存站点</button>
      <div id="status" class="status"></div>
    </div>
    <p class="hint">从当前 min / max / avg 单元格开始，可按 Excel 的行列方式粘贴多格数据；超出 avg 列的数据会忽略。红框表示尚未保存。</p>
    <div id="numeric-warnings" class="validation-notice" hidden></div>
    <div class="table-wrap"><table>
      <thead><tr><th>ID</th><th>Serial ID</th><th>省份（level1）</th><th>cn_name</th><th>Min</th><th>Max</th><th>Avg</th><th>状态</th><th>保存</th><th>国家（country）</th><th>清除数据</th></tr></thead>
      <tbody id="rows"></tbody>
    </table></div>
  </main>
  <dialog id="insert-dialog">
    <form id="insert-form">
      <div class="dialog-head"><strong id="insert-title">插入新站</strong><div class="sub" id="insert-hint">新站需使用唯一 id；serial_id 由插入位置决定。</div></div>
      <div class="dialog-body"><div id="insert-fields" class="fields"></div></div>
      <div class="dialog-foot"><button type="button" id="insert-cancel">取消</button><button id="insert-submit" class="primary" type="submit">插入站点</button></div>
    </form>
  </dialog>
  <dialog id="view-dialog">
    <div class="dialog-head"><strong id="view-title">查看站点信息</strong><div class="sub">双击单元格文本可选中整项，然后复制。</div></div>
    <div class="dialog-body"><table class="view-table"><tbody id="view-fields"></tbody></table></div>
    <div class="dialog-foot"><button type="button" id="view-close">关闭</button></div>
  </dialog>
<script>
const state = { workbookPath: "", rows: [], headers: [], visibleRows: [], pending: new Map(), busy: new Set(), insertAfter: null, editRow: null, formMode: "insert", unsavedOnly: false, moveSource: null, moveBusy: false };
const $ = id => document.getElementById(id);
const escapeHtml = value => String(value ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;", "'":"&#39;"}[c]));
const norm = value => value == null ? "" : String(value);

function formatTempValue(value, column) {
  const raw = norm(value).trim();
  if (!raw) return "";
  const number = Number(raw);
  if (!Number.isFinite(number)) return norm(value);
  return number.toFixed(column === "avg" ? 2 : 1);
}
function rowValues(row) {
  return [formatTempValue(row.min, "min"), formatTempValue(row.max, "max"), formatTempValue(row.avg, "avg")];
}
function currentValues(rowNo) {
  return ["min", "max", "avg"].map(k => document.querySelector(`[data-row="${rowNo}"][data-col="${k}"]`)?.value ?? "");
}
function updateDirty(rowNo) {
  const row = state.rows.find(x => x.row === rowNo);
  if (!row) return;
  const values = currentValues(rowNo);
  const dirty = values.some((v, i) => v !== rowValues(row)[i]);
  if (dirty) state.pending.set(rowNo, values); else state.pending.delete(rowNo);
  const tr = document.querySelector(`tr[data-row="${rowNo}"]`);
  if (tr) {
    tr.classList.toggle("dirty", dirty);
    const mark = tr.querySelector(".dirty-mark");
    if (mark) mark.textContent = dirty ? "未保存" : "";
    const save = tr.querySelector(".row-save");
    if (save) save.disabled = !dirty || state.busy.has(rowNo);
  }
  $("save-all").disabled = state.pending.size === 0 || state.busy.size > 0;
  if (state.unsavedOnly) {
    if (!state.pending.size) {
      state.unsavedOnly = false;
      clearViewFilters();
    }
    draw();
  } else {
    updateLocateButton();
    const status = $("status");
    status.textContent = `${state.visibleRows.length} / ${state.rows.length} 个站点` + (state.pending.size ? ` · ${state.pending.size} 行未保存` : "");
  }
}
function draw() {
  if (state.unsavedOnly && !state.pending.size) {
    state.unsavedOnly = false;
    clearViewFilters();
  }
  const q = $("search").value.trim().toLocaleLowerCase();
  const country = $("country").value;
  const province = $("province").value;
  const sourceRows = state.unsavedOnly ? state.rows.filter(row => state.pending.has(row.row)) : state.rows;
  const visible = sourceRows.filter(row => {
    if (country && row.country !== country) return false;
    if (province && row.province !== province) return false;
    return !q || [row.id, row.name, row.cn_name, row.country, row.province, row.fields?.level2, row.fields?.USAF, row.fields?.rp5, row.fields?.domes_id, row.fields?.stereotype].some(v => norm(v).toLocaleLowerCase().includes(q));
  });
  state.visibleRows = visible;
  $("rows").innerHTML = visible.map(row => {
    const values = state.pending.get(row.row) || rowValues(row);
    const dirty = state.pending.has(row.row);
    const locked = state.busy.has(row.row);
    const moveMode = state.moveSource !== null;
    const menu = moveMode
      ? `<button type="button" data-move-before="${escapeHtml(row.serial_id)}">将站点移动到此 serial_id 上方</button>`
      : `<button type="button" data-view-row="${row.row}">查看站点信息</button><button type="button" data-edit-row="${row.row}">修改站点信息</button><button type="button" data-move-start="${escapeHtml(row.serial_id)}">移动站点</button><button type="button" data-insert-after="${escapeHtml(row.serial_id)}">在此 serial_id 后插入</button>`;
    const moveSource = moveMode && Number(row.serial_id) === state.moveSource;
    return `<tr data-row="${row.row}" class="${dirty ? "dirty" : ""} ${moveSource ? "move-source" : ""}">
      <td class="station-id"><button class="id-button" data-id-menu="${escapeHtml(row.id)}" aria-expanded="false" ${state.moveBusy?"disabled":""}>${escapeHtml(row.id)}</button><div class="id-menu" hidden>${menu}</div></td><td class="serial-id">${escapeHtml(row.serial_id)}</td><td class="province">${escapeHtml(row.province)}</td><td class="station-name"><span class="cn-name-text" title="${escapeHtml(row.cn_name)}">${escapeHtml(row.cn_name)}</span></td>
      ${["min","max","avg"].map((k,i)=>`<td class="num"><input class="data-input" inputmode="decimal" autocomplete="off" aria-label="${k} ${escapeHtml(row.name)}" data-row="${row.row}" data-col="${k}" value="${escapeHtml(values[i])}" ${locked||moveMode?"disabled":""}></td>`).join("")}
      <td class="status-column"><span class="dirty-mark">${dirty?"未保存":""}</span></td><td class="action"><button class="row-save" data-save="${row.row}" ${(!dirty||locked||moveMode)?"disabled":""}>保存此站</button></td><td class="country">${escapeHtml(row.country)}</td><td class="clear-column"><button class="row-clear" data-clear-row="${row.row}" ${locked||moveMode?"disabled":""}>清除数据</button></td>
    </tr>`;
  }).join("") || `<tr><td colspan="11" class="empty">没有符合条件的站点</td></tr>`;
  requestAnimationFrame(fitChineseNames);
  $("status").textContent = `${visible.length} / ${state.rows.length} 个站点` + (state.pending.size ? ` · ${state.pending.size} 行未保存` : "");
  $("save-all").disabled = state.pending.size === 0 || state.busy.size > 0;
  updateLocateButton();
  updateMoveModeUi();
}
function clearViewFilters() {
  $("search").value = "";
  $("country").value = "";
  $("province").value = "";
}
function updateLocateButton() {
  const button = $("locate-unsaved");
  button.textContent = state.unsavedOnly ? "取消定位（显示全部）" : `定位未保存 (${state.pending.size})`;
  button.disabled = !state.unsavedOnly && state.pending.size === 0;
  button.classList.toggle("primary", state.unsavedOnly);
}
function updateMoveModeUi() {
  const active = state.moveSource !== null;
  const banner = $("move-banner");
  banner.hidden = !active;
  banner.textContent = active
    ? `正在移动 serial_id ${state.moveSource}：点击目标站点的 ID，再选“将站点移动到此 serial_id 上方”。按 Esc 取消。${state.moveBusy ? " 正在保存移动…" : ""}`
    : "";
  ["search", "country", "province", "reload", "save-all", "workbook-path", "load-path"].forEach(id => {
    $(id).disabled = active;
  });
  $("locate-unsaved").disabled = active || (!state.unsavedOnly && state.pending.size === 0);
}
const fitCanvas = document.createElement("canvas");
const fitContext = fitCanvas.getContext("2d");
function fitChineseNames() {
  document.querySelectorAll(".cn-name-text").forEach(element => {
    element.style.fontSize = "";
    const cell = element.closest("td");
    const cellStyle = getComputedStyle(cell);
    const available = cell.clientWidth - parseFloat(cellStyle.paddingLeft) - parseFloat(cellStyle.paddingRight) - 2;
    const textStyle = getComputedStyle(element);
    const baseSize = parseFloat(textStyle.fontSize);
    fitContext.font = textStyle.font;
    const textWidth = fitContext.measureText(element.textContent).width;
    if (textWidth > available && available > 0) {
      element.style.fontSize = `${Math.max(10, baseSize * available / textWidth)}px`;
    }
  });
}
function updateProvinceOptions() {
  const provinces = [...new Set(state.rows.filter(r=>!$("country").value || r.country === $("country").value).map(r => r.province).filter(Boolean))].sort((a,b)=>a.localeCompare(b,"zh-CN"));
  const selected = $("province").value;
  $("province").innerHTML = `<option value="">所有省份</option>` + provinces.map(p=>`<option value="${escapeHtml(p)}">${escapeHtml(p)}</option>`).join("");
  if (provinces.includes(selected)) $("province").value = selected;
}
async function loadData() {
  $("status").textContent = "正在读取…";
  try {
    const r = await fetch("/api/data", {cache:"no-store"});
    const data = await r.json();
    if (data.path) $("workbook-path").value = data.path;
    if (!r.ok) throw new Error(data.error || "读取失败");
    const numericWarnings = data.numeric_warnings || [];
    const warningBox = $("numeric-warnings");
    warningBox.hidden = numericWarnings.length === 0;
    warningBox.textContent = numericWarnings.length
      ? `发现 ${numericWarnings.length} 个非数字值（可在“修改站点信息”中修正）：\n${numericWarnings.join("\n")}`
      : "";
    state.workbookPath = data.path;
    state.rows = data.rows;
    state.headers = data.headers;
    state.pending.clear();
    $("file-label").textContent = `${data.path} · ${data.sheet} · ${data.count} 个站点`;
    const countries = [...new Set(state.rows.map(r => r.country).filter(Boolean))].sort((a,b)=>a.localeCompare(b,"zh-CN"));
    const selectedCountry = $("country").value;
    $("country").innerHTML = `<option value="">所有国家</option>` + countries.map(p=>`<option value="${escapeHtml(p)}">${escapeHtml(p)}</option>`).join("");
    if (countries.includes(selectedCountry)) $("country").value = selectedCountry;
    updateProvinceOptions();
    buildInsertFields();
    $("status").classList.remove("error");
    draw();
  } catch (e) {
    if (e.message.startsWith("serial_id 校验失败：") || e.message.startsWith("id 校验失败：")) alert(e.message);
    $("status").textContent = e.message;
    $("status").classList.add("error");
  }
}
function buildInsertFields() {
  $("insert-fields").innerHTML = state.headers.filter(h=>h!=="serial_id").map(h=>`<div class="field"><label for="new-${escapeHtml(h)}">${escapeHtml(h)}</label><input id="new-${escapeHtml(h)}" name="${escapeHtml(h)}" autocomplete="off"></div>`).join("");
}
function openInsert(afterSerialId) {
  if (state.pending.size) {
    alert("先保存或恢复未保存的 min / max / avg 修改，再插入新站。");
    return;
  }
  state.formMode = "insert";
  state.editRow = null;
  state.insertAfter = Number(afterSerialId);
  const source = state.rows.find(row => Number(row.serial_id) === Number(afterSerialId));
  buildInsertFields();
  const numericIds = state.rows.map(row => Number(row.id)).filter(value => Number.isFinite(value));
  const suggestedId = numericIds.length ? numericIds.reduce((largest, value) => Math.max(largest, value), -Infinity) + 1 : "";
  $("insert-title").textContent = `在 serial_id ${afterSerialId} 后插入新站（新 serial_id：${Number(afterSerialId)+1}）`;
  $("insert-hint").textContent = `新站 id 固定为现有最大数值 id 加 1：${suggestedId || "无法自动生成"}，不可修改；插入和移动只会调整 serial_id。`;
  $("insert-submit").textContent = "插入站点";
  $("insert-form").reset();
  state.headers.filter(name => name !== "id" && name !== "serial_id").forEach(name => {
    const field = document.getElementById(`new-${name}`);
    if (field) field.value = norm(source?.fields?.[name]);
  });
  const idField = $("new-id");
  if (idField) { idField.value = suggestedId; idField.readOnly = true; idField.required = true; }
  $("insert-dialog").showModal();
  $("new-cn_name")?.focus();
}
function openEdit(rowNo) {
  if (state.pending.size) {
    alert("先保存或恢复未保存的 min / max / avg 修改，再修改站点信息。");
    return;
  }
  const source = state.rows.find(row => row.row === Number(rowNo));
  if (!source) { alert("找不到此站点，请重新载入工作簿。"); return; }
  state.formMode = "edit";
  state.editRow = source.row;
  state.insertAfter = null;
  buildInsertFields();
  $("insert-title").textContent = `修改 ID ${source.id} 的站点信息`;
  $("insert-hint").textContent = "所有站点信息已预填；ID 保持不变。修改后点击“保存修改”。";
  $("insert-submit").textContent = "保存修改";
  $("insert-form").reset();
  const idField = $("new-id");
  if (idField) { idField.value = source.id; idField.readOnly = true; }
  state.headers.filter(name => name !== "id" && name !== "serial_id").forEach(name => {
    const field = document.getElementById(`new-${name}`);
    if (field) field.value = norm(source.fields?.[name]);
  });
  $("insert-dialog").showModal();
  $("new-cn_name")?.focus();
}
function openView(rowNo) {
  const source = state.rows.find(row => row.row === Number(rowNo));
  if (!source) { alert("找不到此站点，请重新载入工作簿。"); return; }
  const fields = {...source.fields, id: source.id};
  const pending = state.pending.get(source.row);
  if (pending) ["min", "max", "avg"].forEach((name, index) => { fields[name] = pending[index]; });
  $("view-title").textContent = `查看 ID ${source.id} 的站点信息`;
  $("view-fields").innerHTML = state.headers.filter(name => name !== "longitude").map(name => {
    if (name === "latitude") {
      const coordinates = `${norm(fields.latitude)}\t${norm(fields.longitude)}`;
      return `<tr><th scope="row">latitude / longitude</th><td class="coordinate-value">${escapeHtml(coordinates)}</td></tr>`;
    }
    return `<tr><th scope="row">${escapeHtml(name)}</th><td>${escapeHtml(norm(fields[name]))}</td></tr>`;
  }).join("");
  $("view-dialog").showModal();
}
function startMove(sourceSerialId) {
  if (state.pending.size) {
    alert("移动站点前，请先保存或恢复所有未保存的数据修改。");
    return;
  }
  state.moveSource = Number(sourceSerialId);
  state.moveBusy = false;
  state.unsavedOnly = false;
  clearViewFilters();
  draw();
}
async function moveStationBefore(targetSerialId) {
  targetSerialId = Number(targetSerialId);
  if (targetSerialId === state.moveSource) {
    alert("请选择另一个 serial_id 作为目标位置。");
    return;
  }
  const sourceSerialId = state.moveSource;
  const sourceStation = state.rows.find(row => Number(row.serial_id) === sourceSerialId);
  if (targetSerialId === sourceSerialId + 1) {
    state.moveSource = null;
    state.moveBusy = false;
    draw();
    $("status").textContent = `站点 ID ${sourceStation?.id} 已经位于 serial_id ${targetSerialId} 上方，无需移动`;
    return;
  }
  state.moveBusy = true;
  draw();
  try {
    const response = await fetch("/api/move", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({workbook_path:state.workbookPath, source_serial_id:sourceSerialId, target_serial_id:targetSerialId})});
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "移动失败");
    state.moveSource = null;
    state.moveBusy = false;
    await loadData();
    $("status").textContent = `已将站点 ID ${result.id} 移到目标站点上方，新的 serial_id 为 ${result.serial_id}`;
  } catch (e) {
    state.moveBusy = false;
    draw();
    alert(e.message);
  }
}
async function changeWorkbookPath() {
  let path = $("workbook-path").value.trim();
  if ((path.startsWith('"') && path.endsWith('"')) || (path.startsWith("'") && path.endsWith("'"))) path = path.slice(1, -1).trim();
  if (!path) { alert("请输入 .xlsx 文件的完整路径。"); return; }
  if (state.pending.size && !confirm("切换工作簿会丢弃当前未保存的修改，继续吗？")) return;
  const button = $("load-path");
  button.disabled = true;
  try {
    const response = await fetch("/api/path", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({path})});
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "载入工作簿失败");
    $("workbook-path").value = result.path;
    await loadData();
  } catch (e) { alert(e.message); }
  finally { button.disabled = false; }
}
async function saveRow(rowNo) {
  if (!state.pending.has(rowNo) || state.busy.has(rowNo)) return true;
  const values = state.pending.get(rowNo) || currentValues(rowNo);
  for (const value of values) {
    if (value.trim() !== "" && !Number.isFinite(Number(value))) {
      alert("min、max、avg 只能填写数字或留空。"); return false;
    }
  }
  state.busy.add(rowNo); draw();
  try {
    const response = await fetch("/api/save", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({workbook_path:state.workbookPath, row:rowNo, values, revision:state.rows.find(x=>x.row===rowNo).revision})});
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "保存失败");
    const row = state.rows.find(x=>x.row===rowNo);
    [row.min,row.max,row.avg] = values;
    row.revision = result.revision;
    state.pending.delete(rowNo);
    $("status").textContent = `已保存：${row.name}`;
    $("status").classList.remove("error");
    return true;
  } catch (e) {
    alert(e.message);
    return false;
  } finally {
    state.busy.delete(rowNo); draw();
  }
}

$("rows").addEventListener("input", e => { const el=e.target.closest(".data-input"); if(el) updateDirty(Number(el.dataset.row)); });
$("rows").addEventListener("focusout", e => {
  const el = e.target.closest(".data-input");
  if (!el) return;
  el.value = formatTempValue(el.value, el.dataset.col);
  updateDirty(Number(el.dataset.row));
});
$("rows").addEventListener("paste", e => {
  const input = e.target.closest(".data-input");
  if (!input) return;
  const text = (e.clipboardData || window.clipboardData).getData("text");
  if (!text.includes("\t") && !/[\r\n]/.test(text)) return;
  e.preventDefault();
  const lines = text.replace(/\r\n?/g, "\n").split("\n");
  while (lines.length && lines[lines.length - 1] === "") lines.pop();
  if (!lines.length) return;
  const matrix = lines.map(line => line.split("\t"));
  const startRow = state.visibleRows.findIndex(row => row.row === Number(input.dataset.row));
  const cols = ["min","max","avg"];
  const startCol = cols.indexOf(input.dataset.col);
  if (startRow < 0 || !matrix.length) return;
  if (startRow + matrix.length > state.visibleRows.length) { alert("粘贴行数超过当前站点及其后续可见站点数。请清除筛选或减少粘贴行数。"); return; }
  const targets = [];
  matrix.forEach((cells, offset) => {
    const rowNo = state.visibleRows[startRow + offset].row;
    cells.forEach((value, colOffset) => {
      const col = startCol + colOffset;
      if (col >= cols.length) return;
      if (value.trim() !== "" && !Number.isFinite(Number(value))) return;
      targets.push({rowNo, col, value});
    });
  });
  const invalid = matrix.some((cells, offset) => cells.some((value, colOffset) => startCol + colOffset < cols.length && value.trim() !== "" && !Number.isFinite(Number(value))));
  if (invalid) { alert("粘贴到 min、max、avg 的内容必须是数字或空白单元格；avg 右侧的数据会忽略。"); return; }
  const changedRows = new Set();
  targets.forEach(({rowNo, col, value}) => {
    const target = document.querySelector(`[data-row="${rowNo}"][data-col="${cols[col]}"]`);
    if (target) { target.value = formatTempValue(value, cols[col]); changedRows.add(rowNo); }
  });
  changedRows.forEach(updateDirty);
  const lastTarget = targets[targets.length - 1];
  if (lastTarget) document.querySelector(`[data-row="${lastTarget.rowNo}"][data-col="${cols[lastTarget.col]}"]`)?.focus();
});
$("rows").addEventListener("click", e => {
  const idButton = e.target.closest("[data-id-menu]");
  if (idButton) {
    const menu = idButton.parentElement.querySelector(".id-menu");
    const shouldOpen = menu.hidden;
    document.querySelectorAll(".id-menu:not([hidden])").forEach(other => { other.hidden = true; });
    menu.hidden = !shouldOpen;
    idButton.setAttribute("aria-expanded", String(shouldOpen));
    return;
  }
  if (state.moveSource !== null) {
    const target = e.target.closest("[data-move-before]");
    if (target) {
      const menu = target.closest(".id-menu");
      if (menu) {
        menu.hidden = true;
        menu.parentElement.querySelector(".id-button")?.setAttribute("aria-expanded", "false");
      }
      moveStationBefore(target.dataset.moveBefore);
    }
    return;
  }
  const move = e.target.closest("[data-move-start]");
  if (move) {
    const menu = move.closest(".id-menu");
    if (menu) {
      menu.hidden = true;
      menu.parentElement.querySelector(".id-button")?.setAttribute("aria-expanded", "false");
    }
    startMove(move.dataset.moveStart);
    return;
  }
  const ins = e.target.closest("[data-insert-after]");
  if (ins) {
    const menu = ins.closest(".id-menu");
    if (menu) {
      menu.hidden = true;
      menu.parentElement.querySelector(".id-button")?.setAttribute("aria-expanded", "false");
    }
    openInsert(ins.dataset.insertAfter);
    return;
  }
  const edit = e.target.closest("[data-edit-row]");
  if (edit) {
    const menu = edit.closest(".id-menu");
    if (menu) {
      menu.hidden = true;
      menu.parentElement.querySelector(".id-button")?.setAttribute("aria-expanded", "false");
    }
    openEdit(edit.dataset.editRow);
    return;
  }
  const view = e.target.closest("[data-view-row]");
  if (view) {
    const menu = view.closest(".id-menu");
    if (menu) {
      menu.hidden = true;
      menu.parentElement.querySelector(".id-button")?.setAttribute("aria-expanded", "false");
    }
    openView(view.dataset.viewRow);
    return;
  }
  const clear = e.target.closest("[data-clear-row]");
  if (clear) {
    const rowNo = Number(clear.dataset.clearRow);
    ["min", "max", "avg"].forEach(col => {
      const field = document.querySelector(`[data-row="${rowNo}"][data-col="${col}"]`);
      if (field) field.value = "";
    });
    updateDirty(rowNo);
    return;
  }
  const save = e.target.closest("[data-save]");
  if (save) saveRow(Number(save.dataset.save));
});
document.addEventListener("click", e => {
  if (e.target.closest(".station-id")) return;
  document.querySelectorAll(".id-menu:not([hidden])").forEach(menu => { menu.hidden = true; });
  document.querySelectorAll(".id-button[aria-expanded='true']").forEach(button => button.setAttribute("aria-expanded", "false"));
});
document.addEventListener("keydown", e => {
  if (state.moveSource !== null && e.key === "Escape") {
    state.moveSource = null;
    state.moveBusy = false;
    draw();
  }
});
$("search").addEventListener("input", draw);
$("country").addEventListener("change", () => { $("province").value = ""; updateProvinceOptions(); draw(); });
$("province").addEventListener("change", draw);
$("reload").addEventListener("click", () => { if (state.pending.size && !confirm("重新载入会丢弃尚未保存的修改，继续吗？")) return; loadData(); });
$("locate-unsaved").addEventListener("click", () => {
  state.unsavedOnly = !state.unsavedOnly;
  clearViewFilters();
  draw();
});
$("load-path").addEventListener("click", changeWorkbookPath);
$("workbook-path").addEventListener("keydown", e => { if (e.key === "Enter") changeWorkbookPath(); });
$("save-all").addEventListener("click", async () => { for (const rowNo of [...state.pending.keys()]) { if (!await saveRow(rowNo)) break; } });
$("insert-cancel").addEventListener("click", () => $("insert-dialog").close());
$("view-close").addEventListener("click", () => $("view-dialog").close());
$("insert-fields").addEventListener("paste", e => {
  const latitudeField = e.target.closest('input[name="latitude"]');
  const longitudeField = document.getElementById("new-longitude");
  if (!latitudeField || !longitudeField) return;
  const clipboardText = (e.clipboardData || window.clipboardData).getData("text");
  const firstLine = clipboardText.replace(/\r\n?/g, "\n").split("\n", 1)[0];
  const coordinates = firstLine.split("\t");
  if (coordinates.length < 2) return;
  e.preventDefault();
  latitudeField.value = coordinates[0].trim();
  longitudeField.value = coordinates[1].trim();
});
$("view-fields").addEventListener("dblclick", e => {
  const cell = e.target.closest("td");
  if (!cell) return;
  const range = document.createRange();
  range.selectNodeContents(cell);
  const selection = window.getSelection();
  selection.removeAllRanges();
  selection.addRange(range);
});
$("insert-form").addEventListener("submit", async e => {
  e.preventDefault();
  const values = Object.fromEntries(new FormData(e.currentTarget).entries());
  const button = e.currentTarget.querySelector('[type="submit"]');
  button.disabled = true;
  try {
    const isEditing = state.formMode === "edit";
    const source = isEditing ? state.rows.find(row => row.row === state.editRow) : null;
    const endpoint = isEditing ? "/api/update" : "/api/insert";
    const payload = isEditing
      ? {row:state.editRow, values, revision:source?.revision}
      : {after_serial_id:state.insertAfter, values};
    const response = await fetch(endpoint, {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({...payload, workbook_path:state.workbookPath})});
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || (isEditing ? "修改失败" : "插入失败"));
    $("insert-dialog").close();
    $("search").value = "";
    $("country").value = "";
    $("province").value = "";
    await loadData();
    $("status").textContent = isEditing ? `已修改站点：ID ${result.id}` : `已插入站点：ID ${result.id}，serial_id ${result.serial_id}`;
  } catch (err) { alert(err.message); }
  finally { button.disabled = false; }
});
loadData();
window.addEventListener("resize", fitChineseNames);
</script>
</body>
</html>'''


def json_value(value):
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def revision_for(row_values, headers):
    positions = {name: i for i, name in enumerate(headers)}
    selected = []
    for name in (*IDENTITY_HEADERS, *REQUIRED_HEADERS):
        index = positions.get(name)
        selected.append(row_values[index] if index is not None and index < len(row_values) else None)
    raw = json.dumps(selected, ensure_ascii=False, default=str, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def workbook_sheet(workbook):
    for sheet in workbook.worksheets:
        for row_idx in range(1, min(sheet.max_row, 20) + 1):
            headers = [str(cell.value).strip() if cell.value is not None else "" for cell in sheet[row_idx]]
            if all(header in headers for header in REQUIRED_HEADERS):
                return sheet, row_idx, headers
    raise ValueError("找不到同时包含 min、max、avg 列的工作表。")


def validate_serial_ids(sheet, header_row, headers):
    if "id" not in headers:
        raise ValueError("serial_id 校验失败：找不到 id 列。")
    if "serial_id" not in headers:
        raise ValueError("serial_id 校验失败：找不到 serial_id 列。")
    if header_row != 1:
        raise ValueError(f"serial_id 校验失败：表头在第 {header_row} 行；serial_id 列必须在第 2 行从 1 开始。")

    serial_index = headers.index("serial_id")
    id_index = headers.index("id")
    expected_serial = 1
    last_serial_row = 1
    seen_ids = set()
    for row_no, row_values in enumerate(sheet.iter_rows(min_row=2, values_only=True), start=2):
        value = row_values[serial_index] if serial_index < len(row_values) else None
        is_numeric = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
        if row_no == 2:
            if not is_numeric or value != 1:
                raise ValueError(f"serial_id 校验失败：第 2 行应为 1，当前值为 {value!r}。")
        if not is_numeric:
            break
        if value != expected_serial:
            raise ValueError(f"serial_id 校验失败：第 {row_no} 行应为 {expected_serial}，当前值为 {value!r}。")

        id_value = row_values[id_index] if id_index < len(row_values) else None
        key = json_value(id_value).strip()
        if not key:
            raise ValueError(f"id 校验失败：第 {row_no} 行 id 为空。")
        if key in seen_ids:
            raise ValueError(f"id 校验失败：第 {row_no} 行 id {key!r} 重复。")
        seen_ids.add(key)

        expected_serial += 1
        last_serial_row = row_no
    if last_serial_row == 1:
        raise ValueError("serial_id 校验失败：第 2 行的值应为 1，当前值为空。")
    return last_serial_row


def validate_numeric_columns(sheet, header_row, headers, last_row):
    numeric_columns = {
        name: headers.index(name)
        for name in ("latitude", "longitude", "elev", "timezone")
        if name in headers
    }
    if not numeric_columns:
        return []

    warnings = []
    for row_no, values in enumerate(sheet.iter_rows(min_row=header_row + 1, max_row=last_row, values_only=True), start=header_row + 1):
        for name, index in numeric_columns.items():
            value = values[index] if index < len(values) else None
            if value is None or (isinstance(value, str) and not value.strip()):
                continue
            try:
                if isinstance(value, bool) or not math.isfinite(float(value)):
                    raise ValueError
            except (TypeError, ValueError, OverflowError):
                warnings.append(f"第 {row_no} 行 {name} = {value!r}")
    return warnings


def row_to_station(row_no, values, headers):
    positions = {name: i for i, name in enumerate(headers)}

    def get(name):
        idx = positions.get(name)
        return values[idx] if idx is not None and idx < len(values) else None

    identity = [get(name) for name in ("id", "USAF", "rp5", "WBAN", "domes_id", "cn_name")]
    if not any(value not in (None, "") for value in identity):
        return None
    if any(str(value).strip().upper() == "END" for value in identity if value is not None):
        return None
    if str(get("min") or "").strip().upper() == "END":
        return None
    return {
        "row": row_no,
        "id": json_value(get("id")),
        "serial_id": json_value(get("serial_id")),
        "name": json_value(get("cn_name") or get("rp5") or get("USAF") or get("id")),
        "province": json_value(get("level1")),
        "country": json_value(get("country")),
        "cn_name": json_value(get("cn_name")),
        "codes": [json_value(get(name)) for name in ("USAF", "rp5", "WBAN", "domes_id") if get(name) not in (None, "")],
        "min": json_value(get("min")),
        "max": json_value(get("max")),
        "avg": json_value(get("avg")),
        "fields": {name: json_value(values[index]) for index, name in enumerate(headers)},
        "revision": revision_for(values, headers),
    }


def read_stations(path):
    if not path.exists():
        raise FileNotFoundError(f"找不到工作簿：{path}")
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        sheet, header_row, headers = workbook_sheet(workbook)
        last_serial_row = validate_serial_ids(sheet, header_row, headers)
        numeric_warnings = validate_numeric_columns(sheet, header_row, headers, last_serial_row)
        rows = []
        for row_no, values in enumerate(sheet.iter_rows(min_row=header_row + 1, max_row=last_serial_row, values_only=True), start=header_row + 1):
            item = row_to_station(row_no, values, headers)
            if item:
                rows.append(item)
        return sheet.title, rows, headers, header_row, numeric_warnings
    finally:
        workbook.close()


def set_workbook_path(raw_path):
    path_text = str(raw_path).strip()
    if (path_text.startswith('"') and path_text.endswith('"')) or (path_text.startswith("'") and path_text.endswith("'")):
        path_text = path_text[1:-1].strip()
    candidate = Path(path_text).expanduser()
    if candidate.suffix.lower() != ".xlsx":
        raise ValueError("请选择 .xlsx 文件。")
    try:
        candidate = candidate.resolve(strict=True)
    except OSError as exc:
        raise FileNotFoundError(f"找不到文件：{candidate}") from exc
    if not candidate.is_file():
        raise ValueError("所选路径不是文件。")
    # Validate the workbook and its required data columns before changing the active file.
    read_stations(candidate)
    set_my_stations_metadata_path(candidate)
    return candidate


def save_workbook(workbook, path):
    temp_name = None
    try:
        with tempfile.NamedTemporaryFile(prefix=f".{path.stem}_", suffix=path.suffix, dir=path.parent, delete=False) as tmp:
            temp_name = tmp.name
        workbook.save(temp_name)
        os.replace(temp_name, path)
        temp_name = None
    finally:
        if temp_name and os.path.exists(temp_name):
            os.unlink(temp_name)


def save_station(path, row_no, values, expected_revision):
    if len(values) != 3:
        raise ValueError("需要提供 min、max、avg 三个值。")
    for value in values:
        if value is not None and str(value).strip() != "":
            number = float(value)
            if not (number == number and abs(number) != float("inf")):
                raise ValueError("温度值必须是有效数字。")

    workbook = load_workbook(path, data_only=False)
    try:
        sheet, header_row, headers = workbook_sheet(workbook)
        if row_no <= header_row or row_no > sheet.max_row:
            raise ValueError("站点行已不存在。请重新载入工作簿。")
        old = [sheet.cell(row=row_no, column=col).value for col in range(1, len(headers) + 1)]
        current_revision = revision_for(old, headers)
        if current_revision != expected_revision:
            raise ValueError("此站点在工作簿中已被其他操作修改。请重新载入后再编辑。")
        positions = {name: i + 1 for i, name in enumerate(headers)}
        for name, value in zip(REQUIRED_HEADERS, values):
            cell = sheet.cell(row=row_no, column=positions[name])
            cell.value = None if value is None or str(value).strip() == "" else float(value)

        save_workbook(workbook, path)
        row_now = [sheet.cell(row=row_no, column=col).value for col in range(1, len(headers) + 1)]
        return revision_for(row_now, headers)
    finally:
        workbook.close()


def update_station(path, row_no, new_values, expected_revision):
    workbook = load_workbook(path, data_only=False)
    try:
        sheet, header_row, headers = workbook_sheet(workbook)
        if row_no <= header_row or row_no > sheet.max_row:
            raise ValueError("站点行已不存在。请重新载入工作簿。")
        positions = {name: i + 1 for i, name in enumerate(headers)}
        if "id" not in positions:
            raise ValueError("找不到 id 列。")

        old = [sheet.cell(row=row_no, column=col).value for col in range(1, len(headers) + 1)]
        if revision_for(old, headers) != expected_revision:
            raise ValueError("此站点在工作簿中已被其他操作修改。请重新载入后再编辑。")

        for name in REQUIRED_HEADERS:
            raw = str(new_values.get(name, "")).strip()
            if raw:
                try:
                    number = float(raw)
                except ValueError as exc:
                    raise ValueError("min、max、avg 只能填写数字或留空。") from exc
                if not math.isfinite(number):
                    raise ValueError("温度值必须是有效数字。")

        usaf_column = positions.get("USAF")
        candidate_usaf = str(new_values.get("USAF", "")).strip()
        if usaf_column and candidate_usaf:
            id_column = positions["id"]
            marker_column = positions.get("min")
            for check_row in range(header_row + 1, sheet.max_row + 1):
                if check_row == row_no:
                    continue
                marker = sheet.cell(row=check_row, column=marker_column).value if marker_column else None
                current_id = sheet.cell(row=check_row, column=id_column).value
                current_usaf = sheet.cell(row=check_row, column=usaf_column).value
                if (str(marker or "").strip().upper() != "END"
                        and current_id not in (None, "")
                        and str(current_usaf or "").strip() == candidate_usaf):
                    raise ValueError(f"USAF {candidate_usaf} 已存在，请检查重复站点代码。")

        numeric_fields = {"min", "max", "avg", "latitude", "longitude", "elev", "timezone", "region_id"}
        for name, column in positions.items():
            if name in ("id", "serial_id"):
                continue
            raw = str(new_values.get(name, "")).strip()
            if not raw:
                value = None
            elif name in numeric_fields:
                try:
                    value = float(raw)
                except ValueError:
                    value = raw
            else:
                value = raw
            sheet.cell(row=row_no, column=column).value = value

        save_workbook(workbook, path)
        row_now = [sheet.cell(row=row_no, column=col).value for col in range(1, len(headers) + 1)]
        return row_now[positions["id"] - 1], revision_for(row_now, headers)
    finally:
        workbook.close()


def insert_station(path, after_serial_id, new_values):
    workbook = load_workbook(path, data_only=False)
    try:
        sheet, header_row, headers = workbook_sheet(workbook)
        last_serial_row = validate_serial_ids(sheet, header_row, headers)
        positions = {name: i + 1 for i, name in enumerate(headers)}
        if "id" not in positions or "serial_id" not in positions:
            raise ValueError("需要 id 和 serial_id 两列。")
        id_column = positions["id"]
        serial_column = positions["serial_id"]
        after_row = None
        for row_no in range(header_row + 1, last_serial_row + 1):
            value = sheet.cell(row=row_no, column=serial_column).value
            if isinstance(value, (int, float)) and value == after_serial_id:
                after_row = row_no
                break
        if after_row is None:
            raise ValueError(f"找不到 serial_id {after_serial_id}。请重新载入工作簿。")

        existing_ids = {
            json_value(sheet.cell(row=row_no, column=id_column).value).strip()
            for row_no in range(header_row + 1, last_serial_row + 1)
        }
        numeric_ids = []
        for row_no in range(header_row + 1, last_serial_row + 1):
            value = sheet.cell(row=row_no, column=id_column).value
            try:
                number = float(value)
                if not isinstance(value, bool) and math.isfinite(number):
                    numeric_ids.append(number)
            except (TypeError, ValueError, OverflowError):
                continue
        if not numeric_ids:
            raise ValueError("现有 id 中没有数值，无法自动生成新 id。")
        suggested_id = max(numeric_ids) + 1
        new_station_id = int(suggested_id) if suggested_id.is_integer() else suggested_id
        id_key = json_value(new_station_id).strip()
        if id_key in existing_ids:
            raise ValueError(f"自动生成的 id {id_key} 已存在，无法插入新站。")

        usaf_column = positions.get("USAF")
        candidate_usaf = str(new_values.get("USAF", "")).strip()
        if usaf_column and candidate_usaf:
            for row_no in range(header_row + 1, last_serial_row + 1):
                current_id = sheet.cell(row=row_no, column=id_column).value
                current_usaf = sheet.cell(row=row_no, column=usaf_column).value
                if (current_id not in (None, "")
                        and str(current_usaf or "").strip() == candidate_usaf):
                    raise ValueError(f"USAF {candidate_usaf} 已存在，请检查重复站点代码。")

        if not any(str(new_values.get(name, "")).strip() for name in ("cn_name", "USAF", "rp5", "WBAN", "domes_id")):
            raise ValueError("请至少填写站点名称或一个站点代码。")

        insert_row = after_row + 1
        source_row = after_row
        sheet.insert_rows(insert_row, 1)
        for col in range(1, sheet.max_column + 1):
            source = sheet.cell(row=source_row, column=col)
            target = sheet.cell(row=insert_row, column=col)
            if source.has_style:
                target._style = copy(source._style)
            if source.number_format:
                target.number_format = source.number_format
            if source.alignment:
                target.alignment = copy(source.alignment)
            if source.protection:
                target.protection = copy(source.protection)
        if source_row in sheet.row_dimensions:
            sheet.row_dimensions[insert_row].height = sheet.row_dimensions[source_row].height

        new_serial_id = int(after_serial_id) + 1
        for row_no in range(insert_row + 1, last_serial_row + 2):
            cell = sheet.cell(row=row_no, column=serial_column)
            if isinstance(cell.value, (int, float)):
                cell.value += 1
        sheet.cell(row=insert_row, column=serial_column).value = new_serial_id
        sheet.cell(row=insert_row, column=id_column).value = new_station_id

        numeric_fields = {"min", "max", "avg", "latitude", "longitude", "elev", "timezone", "region_id"}
        for name, column in positions.items():
            if name in ("id", "serial_id"):
                continue
            raw = str(new_values.get(name, "")).strip()
            if not raw:
                value = None
            elif name in numeric_fields:
                try:
                    value = float(raw)
                except ValueError:
                    value = raw
            else:
                value = raw
            sheet.cell(row=insert_row, column=column).value = value

        save_workbook(workbook, path)
        return new_station_id, new_serial_id
    finally:
        workbook.close()


def move_station(path, source_serial_id, target_serial_id):
    workbook = load_workbook(path, data_only=False)
    try:
        sheet, header_row, headers = workbook_sheet(workbook)
        last_row = validate_serial_ids(sheet, header_row, headers)
        station_count = last_row - header_row
        if source_serial_id < 1 or source_serial_id > station_count:
            raise ValueError(f"找不到要移动的 serial_id {source_serial_id}。")
        if target_serial_id < 1 or target_serial_id > station_count:
            raise ValueError(f"找不到目标 serial_id {target_serial_id}。")
        if source_serial_id == target_serial_id:
            raise ValueError("目标 serial_id 不能与要移动的站点相同。")

        id_column = headers.index("id") + 1
        serial_column = headers.index("serial_id") + 1
        row_records = []
        for row_no in range(header_row + 1, last_row + 1):
            cells = []
            for col in range(1, sheet.max_column + 1):
                cell = sheet.cell(row=row_no, column=col)
                cells.append({
                    "value": cell.value,
                    "style": copy(cell._style) if cell.has_style else None,
                    "comment": copy(cell.comment) if cell.comment else None,
                    "hyperlink": copy(cell.hyperlink) if cell.hyperlink else None,
                })
            dimension = sheet.row_dimensions[row_no]
            row_records.append({
                "cells": cells,
                "height": dimension.height,
                "hidden": dimension.hidden,
                "outlineLevel": dimension.outlineLevel,
                "collapsed": dimension.collapsed,
            })

        source_index = source_serial_id - 1
        source_station_id = row_records[source_index]["cells"][id_column - 1]["value"]
        if source_serial_id + 1 == target_serial_id:
            return source_station_id, source_serial_id
        record = row_records.pop(source_index)
        target_index = target_serial_id - 1 if source_serial_id > target_serial_id else target_serial_id - 2
        row_records.insert(target_index, record)

        for index, row_record in enumerate(row_records):
            row_no = header_row + 1 + index
            for col, cell_record in enumerate(row_record["cells"], start=1):
                cell = sheet.cell(row=row_no, column=col)
                cell.value = cell_record["value"]
                cell._style = copy(cell_record["style"]) if cell_record["style"] is not None else None
                cell.comment = copy(cell_record["comment"]) if cell_record["comment"] else None
                cell.hyperlink = copy(cell_record["hyperlink"]) if cell_record["hyperlink"] else None
            sheet.cell(row=row_no, column=serial_column).value = index + 1
            dimension = sheet.row_dimensions[row_no]
            dimension.height = row_record["height"]
            dimension.hidden = row_record["hidden"]
            dimension.outlineLevel = row_record["outlineLevel"]
            dimension.collapsed = row_record["collapsed"]

        save_workbook(workbook, path)
        return source_station_id, target_index + 1
    finally:
        workbook.close()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print(f"[{self.log_date_time_string()}] {fmt % args}")

    def send_json(self, status, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        route = urlparse(self.path).path
        if route == "/":
            body = PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if route == "/api/data":
            try:
                with WRITE_LOCK:
                    path = get_my_stations_metadata_path().resolve()
                    sheet, rows, headers, _, numeric_warnings = read_stations(path)
                self.send_json(200, {"path": str(path), "sheet": sheet, "rows": rows, "headers": headers, "count": len(rows), "numeric_warnings": numeric_warnings})
            except Exception as exc:
                self.send_json(500, {"path": str(locals().get("path", "")), "error": str(exc)})
            return
        self.send_json(404, {"error": "Not found"})

    def do_POST(self):
        route = urlparse(self.path).path
        if route not in ("/api/save", "/api/insert", "/api/update", "/api/move", "/api/path"):
            self.send_json(404, {"error": "Not found"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length))
            if route == "/api/path":
                with WRITE_LOCK:
                    path = set_workbook_path(payload.get("path", ""))
                self.send_json(200, {"ok": True, "path": str(path)})
                return
            if route == "/api/insert":
                after_serial_id = int(payload["after_serial_id"])
                with WRITE_LOCK:
                    new_station_id, new_serial_id = insert_station(current_workbook_path(payload), after_serial_id, payload.get("values", {}))
                self.send_json(200, {"ok": True, "id": new_station_id, "serial_id": new_serial_id})
                return
            if route == "/api/move":
                source_serial_id = int(payload["source_serial_id"])
                target_serial_id = int(payload["target_serial_id"])
                with WRITE_LOCK:
                    station_id, new_serial_id = move_station(current_workbook_path(payload), source_serial_id, target_serial_id)
                self.send_json(200, {"ok": True, "id": station_id, "serial_id": new_serial_id})
                return
            if route == "/api/update":
                row_no = int(payload["row"])
                with WRITE_LOCK:
                    station_id, new_revision = update_station(
                        current_workbook_path(payload),
                        row_no,
                        payload.get("values", {}),
                        str(payload.get("revision", "")),
                    )
                self.send_json(200, {"ok": True, "id": station_id, "revision": new_revision})
                return
            row_no = int(payload["row"])
            values = payload["values"]
            revision = str(payload["revision"])
            with WRITE_LOCK:
                new_revision = save_station(current_workbook_path(payload), row_no, values, revision)
            self.send_json(200, {"ok": True, "revision": new_revision})
        except PermissionError:
            self.send_json(423, {"error": "无法写入工作簿。请关闭 Excel 中打开的该文件后重试，并确认文件夹可写。"})
        except Exception as exc:
            self.send_json(400, {"error": str(exc)})


def find_firefox_executable():
    candidates = []
    path_match = shutil.which("firefox.exe") or shutil.which("firefox")
    if path_match:
        candidates.append(Path(path_match))
    for env_name in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        base = os.environ.get(env_name)
        if base:
            candidates.append(Path(base) / "Mozilla Firefox" / "firefox.exe")
            candidates.append(Path(base) / "Programs" / "Mozilla Firefox" / "firefox.exe")

    try:
        import winreg

        app_path_key = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\firefox.exe"
        access_flags = [winreg.KEY_READ]
        access_flags.extend(
            winreg.KEY_READ | flag
            for flag in (getattr(winreg, "KEY_WOW64_64KEY", 0), getattr(winreg, "KEY_WOW64_32KEY", 0))
            if flag
        )
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            for access in access_flags:
                try:
                    with winreg.OpenKey(hive, app_path_key, 0, access) as key:
                        registered_path = winreg.QueryValueEx(key, None)[0]
                        if registered_path:
                            candidates.append(Path(str(registered_path).strip('"')))
                except OSError:
                    continue
    except ImportError:
        pass

    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


def open_firefox(url):
    firefox = find_firefox_executable()
    if not firefox:
        print("Firefox was not found. Install Firefox, then open this URL manually:", url)
        return
    try:
        subprocess.Popen([firefox, url], close_fds=True)
        print("Opened the editor in Firefox.")
    except OSError as exc:
        print(f"Could not start Firefox: {exc}")
        print("Open this URL in Firefox:", url)


def existing_editor_url():
    url = f"http://{HOST}:{PORT}"
    try:
        with urllib.request.urlopen(url, timeout=1.5) as response:
            page_start = response.read(4096).decode("utf-8", errors="replace")
        if "<title>气象站数据编辑器</title>" in page_start:
            return url
    except (OSError, ValueError, urllib.error.URLError):
        pass
    return None


def main():
    existing_url = existing_editor_url()
    if existing_url:
        print(f"气象站数据编辑器已在运行：{existing_url}")
        print("正在打开现有编辑器；如需停止它，请关闭之前启动的服务窗口。")
        threading.Timer(0.1, lambda: open_firefox(existing_url)).start()
        return

    server = None
    last_error = None
    for candidate_port in range(PORT, PORT + 21):
        try:
            server = ThreadingHTTPServer((HOST, candidate_port), Handler)
            break
        except OSError as exc:
            last_error = exc
    if server is None:
        raise OSError(f"无法在本机端口 {PORT}–{PORT + 20} 启动编辑器：{last_error}")

    server.daemon_threads = True
    actual_port = server.server_address[1]
    url = f"http://{HOST}:{actual_port}"
    print(f"气象站数据编辑器已启动：{url}")
    if actual_port != PORT:
        print(f"默认端口 {PORT} 不可用，已改用端口 {actual_port}。")
    print(f"当前工作簿：{get_my_stations_metadata_path()}")
    print("保持此窗口打开即可使用；按 Ctrl+C 停止服务。")
    threading.Timer(0.8, lambda: open_firefox(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n正在关闭…")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
