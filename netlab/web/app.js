"use strict";

const $ = (id) => document.getElementById(id);
const titles = {
  overview: "概览", quick: "即时检测", monitor: "监测",
  profiles: "档案", history: "历史与报告", settings: "设置", guide: "使用指南",
};
const statusNames = {
  complete: "检测完成", partial: "部分完成", failed: "失败", cancelled: "已取消",
  interrupted: "已中断", paused: "主动探针暂停", running: "检测中", cancelling: "正在取消", queued: "等待开始",
  ok: "成功", ready: "就绪", timeout: "超时", not_measured: "未测", unavailable: "不可用",
  budget_limit: "达到预算上限", budget_exhausted: "预算已用完", timeout_partial: "超时（有部分数据）",
  socks_unavailable: "本地代理不可达", socks_handshake_failed: "SOCKS5 握手失败",
  http_connect_failed: "HTTP CONNECT 失败",
  tls_verify_failed: "证书校验失败", invalid_response: "响应无效",
  not_applicable: "不适用", disabled: "未启用", skipped: "已跳过",
  no_reply: "ICMP 未回复", api_error: "ICMP API 失败",
};
const protocols = {hysteria2: "Hysteria 2（HY2）", vless: "VLESS", anytls: "AnyTLS", other: "其他或未知"};
const tunLabels = {on: "开启", off: "关闭", unknown: "未知"};
const proxyLabels = {mixed: "Mixed", socks5: "SOCKS5", http: "HTTP", unknown: "未知"};
const entryMethods = {socks5: "SOCKS5", http_connect: "HTTP CONNECT"};
const sampleNames = {
  exit_trace: "出口观察", https_small: "HTTPS 小请求（16 KiB）",
  https_small_32k: "HTTPS 小请求（32 KiB）", https_download: "限量下载（4 MB）",
  gateway_icmp: "本地网关 ICMP", socks_port: "本地代理端口", entry_icmp: "入口网关 ICMP",
  entry_tcp: "入口 TCP",
};
const groupOrder = ["基本线路", "本地连接", "VPS 设备", "节点与协议参数", "入口探测授权", "VPS 套餐", "备注"];
const vpsFields = ["device_name", "device_region", "device_role", "nominal_down_mbps", "nominal_up_mbps",
  "shared_capacity_mbps", "shared_quota_gb"];
const nodeFields = ["node_name", "entry", "entry_port", "entry_allowed"];
const vpsScopeFields = [...vpsFields, ...nodeFields];
const requiredProfileFields = new Set(["name", "port", "protocol"]);
const httpsSamples = new Set(["exit_trace", "https_small", "https_small_32k", "https_download"]);
const temporaryFields = new Set(["hy2_up_mbps", "hy2_down_mbps", "hy2_congestion", "transport_tag", "variant_note"]);
const dateStyle = new Intl.DateTimeFormat("zh-CN", {month: "short", day: "numeric", hour: "2-digit", minute: "2-digit"});
const eventDateStyle = new Intl.DateTimeFormat("zh-CN", {month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit"});
const shortDateStyle = new Intl.DateTimeFormat("zh-CN", {month: "numeric", day: "numeric"});
const numberStyle = new Intl.NumberFormat("zh-CN", {maximumFractionDigits: 2});
const recordId = /^[a-f0-9]{32}$/;
let csrf;
let state = {};
let page = "overview";
let historyQuery = {};
let historyKind = "quick";
let historyResults;
let historyEpoch = 0;
let selectedProfileId;
let profileEdit;
let profileQuery = "";
let fieldQuery = "";
let viewedRun;
let quickRun;
let temporaryCondition;
const temporaryConditionKey = "netlab-temporary-condition";
let poller;
let busy = false;
let stopped = false;
let shutdownStatus = "";
const managementTab = crypto.randomUUID();
let polling = false;
let modalReturn;
let monitorPoller;
let monitorRequest = 0;
let monitorSessionId = "";
let monitorEventId = "";
let monitorMinutes = "60";
let monitorAnchor = "live";
let monitorFull = false;
let monitorRange;
let monitorEventZoom;
let monitorRawPages = {};
let monitorRawEpoch = 0;
let monitorChartHost;
let monitorChartController;
let monitorStopping;

function el(tag, options = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(options)) {
    if (value === undefined || value === null || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key === "on") {
      for (const [event, listener] of Object.entries(value)) node.addEventListener(event, listener);
    } else node.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat(Infinity)) {
    if (child !== undefined && child !== null && child !== false) node.append(child);
  }
  return node;
}

function button(label, action, kind = "", options = {}) {
  const node = el("button", {type: "button", class: `button ${kind}`, ...options}, label);
  node.addEventListener("click", async () => {
    if (node.getAttribute("aria-busy")) return;
    node.setAttribute("aria-busy", "true");
    try {
      await action();
    } catch (error) {
      if ($("dialog").open) showDialogError(error);
      else showNotice(error.message, true);
    } finally {
      node.removeAttribute("aria-busy");
    }
  });
  return node;
}

function link(label, href, external = false) {
  return el("a", {class: "button link", href, target: external ? "_blank" : undefined, rel: external ? "noopener" : undefined}, label);
}

function actions(...children) { return el("div", {class: "actions"}, children); }

function badge(status, title = statusNames[status] || status || "未记录") {
  const kind = ["ok", "ready"].includes(status) ? "good"
    : ["failed", "socks_unavailable", "socks_handshake_failed", "http_connect_failed", "tls_verify_failed", "invalid_response", "api_error"].includes(status) ? "danger"
      : ["partial", "running", "cancelling", "timeout", "timeout_partial", "cancelled", "interrupted", "budget_limit"].includes(status) ? "warn" : "";
  return el("span", {class: `tag ${kind}`}, title);
}

function text(value, fallback = "未知") { return value === null || value === undefined || value === "" ? fallback : String(value); }
function num(value, fallback = "未测") { return Number.isFinite(value) ? numberStyle.format(value) : fallback; }
function hasNumber(value) { return typeof value === "number" && Number.isFinite(value); }
function measure(value, unit, fallback = "未测") { return hasNumber(value) ? `${num(value)} ${unit}` : fallback; }
function millis(seconds) { return hasNumber(seconds) ? Math.round(seconds * 1000) : null; }
function pathId(value) { return typeof value === "string" && recordId.test(value) ? value : null; }

function date(value, short = false) {
  const parsed = value && new Date(value);
  return parsed && Number.isFinite(parsed.getTime()) ? (short ? shortDateStyle : dateStyle).format(parsed) : "未记录";
}

function eventDate(value) {
  const parsed = Date.parse(value);
  return hasNumber(parsed) ? eventDateStyle.format(parsed) : "未记录";
}

function field(label, input, hint) {
  const id = input.id;
  if (hint && id) input.setAttribute("aria-describedby", id + "-hint");
  return el("div", {class: "field"}, el("label", {for: id}, label), input,
    hint && el("small", {class: "hint", id: id ? id + "-hint" : undefined}, hint));
}

function select(id, options, value) {
  const input = el("select", {id, name: id});
  const entries = Array.isArray(options) ? options : Object.entries(options);
  for (const [key, label] of entries) input.add(el("option", {value: key}, label));
  input.value = entries.some(([key]) => String(key) === String(value)) ? value : entries[0]?.[0] ?? "";
  return input;
}

function section(title, body, trailing, className = "") {
  return el("section", {class: `card ${className}`},
    el("div", {class: "card-header"}, el("h2", {}, title), trailing), body);
}

function heading(title, subtitle, trailing) {
  return el("div", {class: "page-heading"}, el("div", {}, el("h1", {id: "page-title"}, title),
    subtitle && el("p", {}, subtitle)), trailing);
}

function kv(entries) {
  return el("dl", {class: "kv"}, entries.map(([label, value]) => [
    el("dt", {}, label), el("dd", {}, value instanceof Node ? value : text(value)),
  ]));
}

function meta(entries) {
  return el("dl", {class: "meta"}, entries.map(([label, value]) =>
    el("div", {}, el("dt", {}, label), el("dd", {}, value instanceof Node ? value : text(value)))));
}

function table(headers, rows, numeric = [], className = "") {
  return el("div", {class: "table-scroll"},
    el("table", {class: className},
      el("thead", {}, el("tr", {}, headers.map((entry, index) =>
        el("th", {scope: "col", class: numeric.includes(index) ? "numeric" : ""}, entry)))),
      el("tbody", {}, rows.map((row) => el("tr", {}, row.map((entry, index) =>
        el("td", {class: numeric.includes(index) ? "numeric" : ""}, entry instanceof Node ? entry : text(entry))))))));
}

async function api(path, data, method = data === undefined ? "GET" : "POST", options = {}) {
  const headers = {Accept: "application/json"};
  if (csrf) headers["X-NetLab-CSRF"] = csrf;
  if (method === "POST") headers["Content-Type"] = "application/json";
  const result = await fetch(path, {
    method, headers, credentials: "same-origin", cache: "no-store", redirect: "error",
    body: method === "POST" ? JSON.stringify(data || {}) : undefined, ...options,
  }).catch(() => { throw new Error("无法连接本机服务。请从 Start.cmd 重新打开管理页。"); });
  let dataResult;
  try { dataResult = await result.json(); } catch { dataResult = {}; }
  if (!result.ok) {
    const error = new Error(dataResult.error || (result.status === 401 || result.status === 403
      ? "请从 Start.cmd 打开管理页以建立本机会话。" : `请求失败（${result.status}）。`));
    error.status = result.status;
    throw error;
  }
  return dataResult;
}

function showNotice(message, danger = false) {
  const notice = $("notice");
  notice.className = `notice${danger ? " danger" : ""}`;
  notice.textContent = message || "";
  notice.hidden = !message;
}

function showDialogError(error) {
  $("dialog-error").textContent = error.message;
  $("dialog-error").hidden = false;
}

function modal(title, content, submit, action, danger = false) {
  const dialog = $("dialog");
  if (!dialog.open) modalReturn = document.activeElement;
  $("dialog-title").textContent = title;
  $("dialog-body").replaceChildren(content);
  $("dialog-error").hidden = true;
  $("dialog-actions").replaceChildren(button(submit ? "取消" : "关闭", () => dialog.close()));
  if (submit) $("dialog-actions").append(button(submit, action, danger ? "destructive" : "primary"));
  if (!dialog.open) dialog.showModal();
  $("dialog-close").focus();
  return dialog;
}

function confirmAction(title, explanation, submit, operation, danger = false) {
  const dialog = modal(title, el("p", {}, explanation), submit, async () => {
    const notice = await operation();
    dialog.close();
    if (notice) showNotice(notice);
  }, danger);
  return dialog;
}

function getProfile(id) { return (state.profiles || []).find((profile) => profile.id === id); }
function currentProfile() { return getProfile(state.selected_profile_id) || state.selected_profile || null; }
function jobRunning() { return ["running", "queued", "cancelling"].includes(state.job?.status); }
function protocol(config = {}) { return protocols[config.protocol] || text(config.protocol); }
function proxy(config = {}) { return config.port ? `127.0.0.1:${config.port}` : "未设置"; }
function tun(environment = {}) { return tunLabels[environment.tun] || "未知"; }
function defaultIngress(config = {}) {
  return Object.hasOwn(entryMethods, config.ingress) ? config.ingress : state.preferences?.quick?.ingress || "socks5";
}

function commonCondition() {
  if (state.conditions) return state.conditions.common;
  const profile = currentProfile();
  return profile ? {profile_id: profile.id, revision: profile.revision, settings: profile.settings,
    parameter_id: profile.parameter_id, environment: state.environment || {}, ingress: defaultIngress(profile.settings)} : null;
}

function activeCondition() { return temporaryCondition || commonCondition(); }

function availableCondition(condition = activeCondition()) {
  const profile = getProfile(condition?.profile_id);
  return Boolean(profile?.active && profile.revision === condition.revision);
}

function conditionSource(condition) {
  const sources = {program_default: "程序缺省入口", profile: "线路档案入口", common: "常用入口记忆"};
  return condition === temporaryCondition ? "本标签页的入口选择" : sources[condition?.ingress_source] || "程序缺省入口";
}

function conditionFields(condition) {
  const config = condition?.settings || {};
  const environment = condition?.environment || {};
  return [
    ["线路", text(config.name, "未选择")], ["检测方式", entryMethods[condition?.ingress] || "未选择"],
    ["接入网络", text(environment.network_name)], ["TUN 声明", tun(environment)],
    ["协议", protocol(config)], ["本地代理地址", proxy(config)],
  ];
}

function applyTemporaryCondition(condition) {
  temporaryCondition = condition || undefined;
  try {
    if (condition) sessionStorage.setItem(temporaryConditionKey, JSON.stringify({session: csrf, condition}));
    else sessionStorage.removeItem(temporaryConditionKey);
  } catch {
    showNotice("当前浏览器无法保存临时条件，刷新后请重新确认。", true);
  }
}

function restoreTemporaryCondition() {
  try {
    const stored = JSON.parse(sessionStorage.getItem(temporaryConditionKey));
    const condition = stored?.condition;
    if (stored?.session === csrf && pathId(condition?.profile_id) && pathId(condition.revision) &&
        Object.hasOwn(entryMethods, condition.ingress) && Object.hasOwn(tunLabels, condition.environment?.tun)) {
      temporaryCondition = condition;
    } else if (stored) sessionStorage.removeItem(temporaryConditionKey);
  } catch {
    temporaryCondition = undefined;
  }
}

function conditionPayload(condition = activeCondition()) {
  if (!availableCondition(condition)) throw new Error("线路档案已变化或未选择。请从顶部重新确认检测条件。");
  if (condition === commonCondition() && condition.token) return {condition_token: condition.token};
  return {profile_id: condition.profile_id, expected_revision: condition.revision,
    ingress: condition.ingress, environment: {network_name: condition.environment?.network_name || "", tun: condition.environment?.tun || "unknown"},
    confirmed: true};
}

function actualIngress(record) {
  const method = record?.entry_method || record?.details?.entry_method || record?.conditions?.ingress || record?.ingress || record?.details?.mode;
  return entryMethods[method] || ({explicit_socks: "SOCKS5", explicit_http_connect: "HTTP CONNECT"})[method]
    || text(method, "SOCKS5");
}

function ingressField(input, label = "本次检测方式") {
  return field(label, input, "请按本地代理端口支持的方式选择。Mixed 通常支持两种方式；当前 HTTP CONNECT 只支持无需认证的端口。");
}

function monitorLabel() {
  if (!state.monitor_available) return "监测暂未开放";
  if (monitorStopping) return "监测正在停止";
  if (state.monitor_active || state.monitor?.current?.status === "running") return "监测进行中";
  return "监测未运行";
}

function updateTopbar() {
  const current = activeCondition();
  const scope = temporaryCondition ? "临时对照条件" : "当前常用条件";
  const warning = current && !availableCondition(current);
  const key = JSON.stringify([current, scope, warning, monitorLabel()]);
  const context = $("context");
  if (context.dataset.conditionKey !== key) {
    context.dataset.conditionKey = key;
    context.replaceChildren(
      el("div", {class: "condition-scope"}, badge(warning || temporaryCondition ? "partial" : "ready", scope),
        el("span", {class: "hint"}, warning ? "线路档案已变化，请重新确认"
          : temporaryCondition ? "仅当前标签页，重开 Start.cmd 使用常用条件" : conditionSource(current))),
      meta(conditionFields(current).concat([["监测状态", monitorLabel()]])));
  }
  $("restore-condition").hidden = !temporaryCondition;
  $("quick-start").disabled = busy || stopped || !availableCondition(current) || jobRunning();
  $("switch-line").disabled = stopped || !(state.profiles || []).some((item) => item.active);
  $("sample-label").hidden = !state.synthetic;
}

function render() {
  for (const anchor of document.querySelectorAll("nav a[data-view]")) {
    if (anchor.dataset.view === page) anchor.setAttribute("aria-current", "page");
    else anchor.removeAttribute("aria-current");
  }
  if (stopped) {
    document.querySelector(".topbar").hidden = true;
    document.querySelector("nav").inert = true;
    $("service-status").parentElement.classList.add("is-stopped");
    const descriptions = {
      requested: ["已请求停止本机服务", "等待服务停止接收新任务。"],
      saving: ["正在保存检测记录", "快测和监测会先收尾，记录会保存在当前数据目录。"],
      closing: ["正在关闭本机服务", "记录已保存，正在释放端口和数据目录。"],
      stopped: ["本机服务已停止", "请双击 Start.cmd 打开新的管理页。"],
      unknown: ["暂时无法确认退出状态", "请稍后双击 Start.cmd，程序会核对上一实例和数据目录。"],
      unconfirmed: ["任务仍在收尾", "服务正在保护未完成的本地写入。可在稍后再次请求退出。"],
    };
    const [title, message] = descriptions[shutdownStatus] || descriptions.requested;
    $("service-status").textContent = title;
    const status = el("div", {class: "stack"}, heading(title), el("p", {role: "status"}, message));
    if (shutdownStatus === "unconfirmed") {
      status.append(actions(button("再次请求退出", async () => {
        const data = await api("/api/shutdown", {confirmed: true});
        stopped = false;
        observeShutdown(data.runtime);
      })));
    }
    $("view").replaceChildren(status);
    $("main").focus();
    return;
  }
  document.title = `${titles[page]}（NetLab）`;
  updateTopbar();
  const renderer = {overview, quick, monitor, profiles, history: historyPage, settings, guide}[page];
  $("view").replaceChildren(...renderer().flat(Infinity).filter(Boolean));
  updateRuntime();
}

function navigate(view, params = {}, push = true, focus = true) {
  if (!(view in titles)) view = "overview";
  if (view !== "profiles") profileEdit = undefined;
  if (view !== "history") viewedRun = undefined;
  if (view !== "settings" && displayDraft !== undefined) {
    displayDraft = undefined;
    applyFontScale();
  }
  page = view;
  if (push) {
    const query = new URLSearchParams({view, ...params});
    window.history.pushState(null, "", `?${query}`);
  }
  if (view === "history") {
    const kind = params.kind === "monitor" ? "monitor" : "quick";
    if (kind !== historyKind) {
      historyKind = kind;
      historyQuery = {};
      viewedRun = undefined;
    }
  }
  if (view === "history" && params.run && pathId(params.run)) {
    viewedRun = {id: params.run, loading: true};
    loadRun(params.run, "history");
  } else if (view === "history") {
    loadHistory();
  }
  if (view === "quick" && !quickRun && !jobRunning()) {
    const latest = state.job?.run_id || state.latest_run?.id;
    if (pathId(latest)) loadRun(latest, "quick");
  }
  if (view === "settings" && state.backups === undefined) loadBackups();
  if (view === "monitor" && state.monitor_available) {
    monitorAnchor = params.anchor === "end" ? "end" : "live";
    monitorEventId = pathId(params.event_id) || "";
    monitorSessionId = monitorAnchor === "end" || monitorEventId ? pathId(params.session) || "" : "";
    monitorMinutes = ["1", "5", "15", "60", "240", "1440"].includes(params.minutes) ? params.minutes : "60";
    monitorFull = monitorAnchor === "end" && params.full === "1";
    monitorRange = parseMonitorRange(params);
    monitorEventZoom = parseMonitorRange(params, "zoom_");
    monitorRawPages = {};
    monitorRawEpoch++;
    state.monitorLoading = true;
    loadMonitor();
  }
  render();
  if (focus) {
    window.scrollTo(0, 0);
    $("main").focus({preventScroll: true});
  }
}

function goFromUrl(focus) {
  const query = new URLSearchParams(location.search);
  navigate(query.get("view") || "overview", Object.fromEntries(query), false, focus);
}

async function syncState(renderAfter = true) {
  const data = await api("/api/state");
  const previous = state.latest_run;
  state = {...state, ...data};
  applyFontScale();
  if (state.latest_run && !state.latest_run.summary) {
    if (state.latest_run.id === previous?.id && previous.summary) state.latest_run = {...state.latest_run, ...previous};
    else {
      const loaded = await api(`/api/runs/${state.latest_run.id}`).catch(() => ({}));
      if (loaded.run?.id === state.latest_run.id) {
        const {run, ...details} = loaded;
        state.latest_run = {...run, ...details};
      }
    }
  }
  if (renderAfter) render();
  else updateTopbar();
}

function metric(label, value, unit, description) {
  return el("div", {class: "metric"},
    el("div", {class: "metric-name"}, label),
    el("div", {class: "metric-value numeric"}, num(value), hasNumber(value) && unit && el("small", {}, ` ${unit}`)),
    description && el("div", {class: "metric-detail"}, description));
}

function sampleOf(run, key) {
  return (run?.samples || []).find((sample) => sample.target === key) || {};
}

function summaryOf(run) {
  return run?.summary || {};
}

function sampleFacts(run) {
  const summary = summaryOf(run);
  const download = downloadSample(run);
  const current = sampleOf(run, "gateway_icmp");
  return {
    https_ok: run?.samples?.length ? run.samples.filter((item) =>
      httpsSamples.has(item.target) && item.status === "ok").length : null,
    https_total: run?.samples?.length ? 4 : null,
    download_mbps: download.mbps,
    download_ttfb_ms: millis(download.ttfb_s),
    gateway_ms: current.rtt_ms,
    ...summary.facts,
  };
}

function downloadSample(run) {
  return run?.download?.status ? run.download : sampleOf(run, "https_download");
}

function runMeta(run) {
  return meta([["检测时间", date(run.start_utc)], ["线路", run.settings?.name],
    ["协议", protocol(run.settings)], ["实际检测方式", actualIngress(run)]]);
}

function failureStage(sample) {
  if (sample.status === "ok") return "无";
  return sample.failure_stage_label || sample.stages?.find((stage) => stage.key === sample.failure_stage)?.label
    || sample.failure_stage || "未记录";
}

function downloadMetrics(run, description = "Cloudflare 4 MB 请求") {
  const facts = sampleFacts(run);
  const download = downloadSample(run);
  const status = download.status || facts.download_status;
  const incomplete = Boolean(status && status !== "ok");
  const received = download.actual_bytes ?? facts.download_actual_bytes;
  const partial = incomplete && hasNumber(received) && received > 0;
  const rate = !incomplete ? facts.download_mbps
    : partial ? (download.mbps ?? facts.download_partial_mbps ?? facts.download_mbps) : null;
  const count = hasNumber(facts.https_total) ? `${num(facts.https_total)} 项 HTTPS 中成功` : "HTTPS 成功项数";
  return el("div", {class: "metrics"},
    metric(partial ? "部分下载速率" : "应用下载速率", rate, "Mbps",
      incomplete ? (statusNames[status] || status) : description),
    metric("下载首字节响应", facts.download_ttfb_ms, "ms", "4 MB 下载请求"),
    metric("本地网关响应", facts.gateway_ms, "ms", "单次 ICMP"),
    metric(count, facts.https_ok, "项", "出口观察、两次小请求及下载"));
}

function requestFailures(run) {
  const rows = (run.samples || []).filter((sample) => httpsSamples.has(sample.target) && sample.status !== "ok");
  if (!rows.length) return null;
  return el("div", {class: "evidence-alert stack"}, el("h3", {}, "HTTPS 失败、部分或未测"),
    table(["请求", "结果", "失败阶段", "实收", "部分速率"], rows.map((sample) => [
      sampleNames[sample.target], badge(sample.status), failureStage(sample),
      measure(sample.actual_bytes, "B", "未记录"),
      sample.actual_bytes > 0 ? measure(sample.mbps, "Mbps") : "—",
    ])));
}

function resultCard(run) {
  if (!run) return section("最近一次快测", el("p", {class: "empty"}, "暂无运行记录。选择线路后即可启动快测。"));
  const summary = summaryOf(run);
  const reference = run.reference || run.details?.diagnostic || {};
  const runId = pathId(run.id);
  const median = reference.historical?.median_mbps ?? reference.median;
  const referenceCount = reference.historical?.count ?? reference.sample_count;
  const change = hasNumber(reference.retention_percent) ? reference.retention_percent - 100 : reference.change_pct;
  const downloadInfo = hasNumber(change) ? `历史参考变化 ${change > 0 ? "+" : ""}${num(change)}%`
    : hasNumber(median) ? `历史中位数 ${num(median)} Mbps` : "Cloudflare 4 MB 请求";
  return el("section", {class: "card result"},
    el("div", {class: "card-header"},
      el("div", {}, el("h2", {}, "最近一次快测", badge(run.status)),
        runMeta(run)),
      runId && button("查看结果", () => navigate("history", {run: runId}))),
    downloadMetrics(run, downloadInfo), requestFailures(run),
    el("div", {class: "result-conclusion"},
      el("p", {}, summary.verdict || summary.headline || "可查看本次运行的逐项记录。"),
      el("small", {class: "hint"}, hasNumber(referenceCount) ? `历史参考样本 ${referenceCount} 条` : "单次结果仅覆盖本次测量")));
}

function overview() {
  const recent = state.recent_runs || (state.latest_run ? [state.latest_run] : []);
  const changes = recent.slice(0, 3).map((run) =>
    el("div", {class: "event"}, badge(run.status), el("span", {}, text(run.settings?.name)),
      pathId(run.id) ? button(date(run.start_utc), () => navigate("history", {run: run.id}), "link") : date(run.start_utc)));
  return [
    heading("概览", "查看最近检测、当前线路和监测状态。"),
    section("后台状态", runtimeStatus(), button("停止服务", stopService, "link")),
    resultCard(state.latest_run),
    el("div", {class: "overview-grid"},
      section("常用操作", el("div", {class: "action-list"},
        actionRow("即时检测", "查看进度、结果与请求证据", button("打开检测", () => navigate("quick"), "link")),
        overviewMonitorAction(),
        actionRow("历史与报告", "筛选往次运行与查看报告", button("查看历史", () => navigate("history"), "link")))),
      section("最近快测", changes.length ? changes : el("p", {class: "empty"}, "暂无快测记录。"))),
  ];
}

function overviewMonitorAction() {
  const active = state.monitor_active;
  const node = actionRow("短时和持续监测", monitorLabel(), active
    ? actions(button("查看监测", () => navigate("monitor"), "link"), button("标记此刻网络异常", markMonitor, "link"))
    : state.monitor_available && availableCondition()
      ? actions(button("观察 1 分钟", () => { navigate("monitor"); monitorDialog(60); }, "link"),
        button("观察 5 分钟", () => { navigate("monitor"); monitorDialog(300); }, "link"))
      : button("查看监测", () => navigate("monitor"), "link"));
  node.id = "overview-monitor";
  return node;
}

function actionRow(title, subtitle, action) {
  return el("div", {class: "action-row"},
    el("div", {}, el("h3", {}, title), el("small", {class: "hint"}, subtitle)), action);
}

function conditionEditor(profileId) {
  const editor = $("conditions-editor");
  const current = activeCondition();
  const environment = current?.environment || state.environment || {};
  const profiles = (state.profiles || []).filter((profile) => profile.active);
  const profile = select("condition-profile", Object.fromEntries(profiles.map((item) => [item.id, item.settings.name])),
    profileId || current?.profile_id);
  const preferred = () => {
    if (profile.value === current?.profile_id && (temporaryCondition || current?.ingress_preference)) {
      return current.ingress_preference || current.ingress;
    }
    return state.conditions?.profiles?.[profile.value]?.ingress_preference || "default";
  };
  const programDefault = state.conditions?.default_ingress || state.preferences?.quick?.ingress || "socks5";
  const method = select("condition-ingress",
    {default: `跟随程序缺省（${entryMethods[programDefault]}）`, ...entryMethods}, preferred());
  const network = el("input", {id: "condition-network", maxlength: 100,
    value: environment.network_name || "", list: "condition-known-networks", placeholder: "如家里 Wi-Fi"});
  const networks = el("datalist", {id: "condition-known-networks"}, Object.values(state.networks || {}).map((known) =>
    el("option", {value: known})));
  const tunInput = select("condition-tun", tunLabels, environment.tun || "unknown");
  const preview = el("div", {class: "condition-field-row"});
  const updatePreview = () => {
    const config = getProfile(profile.value)?.settings;
    if (!config) return;
    const declaredMethod = {socks5: "socks5", http: "http_connect"}[config.proxy_mode];
    const choice = method.value === "default" ? programDefault : method.value;
    preview.replaceChildren(meta([["协议", protocol(config)], ["本地代理地址", proxy(config)],
      ["声明本地入口类型", proxyLabels[config.proxy_mode] || "未知"]]),
    declaredMethod && declaredMethod !== choice ? el("p", {class: "hint"},
      `入口类型声明和所选方式不同。请确认该端口支持 ${entryMethods[choice]}，或重新选择检测方式。`) : document.createTextNode(""));
  };
  profile.addEventListener("change", () => { method.value = preferred(); updatePreview(); });
  method.addEventListener("change", updatePreview);
  updatePreview();
  const save = (temporary) => {
    const chosen = getProfile(profile.value);
    if (!chosen?.active || !network.reportValidity()) return;
    const snapshot = {profile_id: chosen.id, revision: chosen.revision, parameter_id: chosen.parameter_id,
      settings: {name: chosen.settings.name, protocol: chosen.settings.protocol, port: chosen.settings.port},
      ingress: method.value === "default" ? programDefault : method.value,
      environment: {network_name: network.value.trim(), tun: tunInput.value}};
    const dialog = modal(temporary ? "确认临时条件" : "确认常用检测条件", el("div", {class: "stack"},
      meta(conditionFields(snapshot)),
      el("p", {}, temporary ? "此条件用于此标签页接下来的快测和监测，刷新仍保留。重开 Start.cmd 使用已保存的常用条件。"
        : "保存后，后续快测和监测将使用这些常用条件。重开 Start.cmd 仍保留。"),
      el("p", {class: "hint"}, "请先在代理客户端手动选好线路和 TUN，并确认本地端口支持检测方式。")),
    temporary ? "确认使用临时条件" : "确认设为常用", async () => {
      if (temporary) applyTemporaryCondition(snapshot);
      else {
        const result = await api("/api/conditions", {
          profile_id: snapshot.profile_id, expected_revision: snapshot.revision, ingress: method.value,
          environment: snapshot.environment, confirmed: true,
        });
        state = {...state, ...result};
        applyTemporaryCondition();
      }
      dialog.close();
      closeConditionEditor(true);
      render();
      showNotice(temporary ? "已使用临时条件。可立即快测、监测或随时恢复常用。" : "常用检测条件已保存。");
    });
  };
  editor.replaceChildren(el("div", {class: "condition-fields"},
    field("线路档案", profile), field("检测方式", method), field("接入网络", network), networks, field("TUN 声明", tunInput)),
    preview, el("p", {class: "hint"}, "接入网络可用自定名称或留空。NetLab 记录线路和 TUN 声明；请在代理客户端手动切换。"),
    actions(button("设为常用", () => save(false), "primary", {disabled: !profiles.length}),
      button("设为临时条件", () => save(true), "", {disabled: !profiles.length})));
}

function closeConditionEditor(focus = false) {
  $("conditions-editor").hidden = true;
  $("switch-line").textContent = "调整检测条件";
  $("switch-line").setAttribute("aria-expanded", "false");
  if (focus) $("switch-line").focus();
}

function openConditionEditor(profileId) {
  if (stopped) return;
  const editor = $("conditions-editor");
  conditionEditor(profileId);
  editor.hidden = false;
  $("switch-line").textContent = "收起检测条件";
  $("switch-line").setAttribute("aria-expanded", "true");
  editor.scrollIntoView({block: "nearest"});
  $("condition-profile").focus({preventScroll: true});
}

async function restoreCommonCondition() {
  await syncState(false);
  const snapshot = commonCondition();
  const dialog = modal("恢复常用检测条件", el("div", {class: "stack"},
    snapshot ? meta(conditionFields(snapshot)) : el("p", {}, "暂未选定常用线路。"),
    el("p", {}, "将结束本标签页中的临时对照。请手动将代理客户端切到所列线路和 TUN 状态。")),
  "确认恢复常用", async () => {
    applyTemporaryCondition();
    dialog.close();
    closeConditionEditor(true);
    render();
    showNotice("已恢复常用检测条件。");
  });
}

async function startQuick(payload, snapshot = activeCondition()) {
  if (busy || jobRunning()) return;
  const options = payload || conditionPayload(snapshot);
  busy = true;
  updateTopbar();
  try {
    const response = await api("/api/jobs/quick", options);
    const job = response.job || response;
    state.job = {...job, conditions: job.conditions || snapshot};
    quickRun = undefined;
    showNotice();
    navigate("quick");
    await pollJob();
  } catch (error) {
    if (error.status === 409 || error.status === 400) await syncState(false).catch(() => {});
    throw error;
  } finally {
    busy = false;
    updateTopbar();
  }
}

function startCurrentQuick() {
  const snapshot = activeCondition();
  if (state.preferences?.quick?.reuse_recent !== false) return startQuick();
  const dialog = modal("确认本次快测", el("div", {class: "stack"}, meta(conditionFields(snapshot)),
    el("p", {}, "请确认代理客户端的实际线路、入口与 TUN 状态。可取消并从顶部调整条件。")),
  "确认并开始快测", async () => {
    await startQuick(conditionPayload(snapshot), snapshot);
    dialog.close();
  });
}

function conditionDifferences(previous, current) {
  const previousFields = conditionFields(previous);
  const currentFields = conditionFields(current);
  const differences = previousFields.map(([label, value], index) => [label, value, currentFields[index][1]])
    .filter(([, oldValue, newValue]) => oldValue !== newValue);
  if (previous.profile_id !== current?.profile_id && previousFields[0][1] === currentFields[0][1]) {
    differences.unshift(["线路身份", "上次线路", "不同线路（同名）"]);
  }
  const currentSettings = current === temporaryCondition && availableCondition(current) ?
    getProfile(current.profile_id).settings : current?.settings;
  const relevantParameters = new Set(["proxy_mode", "transport", "node_name", "entry", "entry_port", "entry_allowed", ...temporaryFields]);
  if (previous.settings && currentSettings) {
    for (const item of fieldSchema()) {
      if (!relevantParameters.has(item.key)) continue;
      const oldValue = fieldValue(item, previous.settings), newValue = fieldValue(item, currentSettings);
      if (oldValue !== newValue) differences.push([item.label, oldValue, newValue]);
    }
  }
  if (previous.parameter_id !== current?.parameter_id || previous.revision !== current?.revision) {
    differences.push(["档案与参数快照", "上次实际使用的版本", current ? "当前版本与上次不同" : "未选择"]);
  }
  return differences;
}

async function repeatQuick(run) {
  const detail = run.repeat ? run : await api(`/api/runs/${run.id}`);
  const repeat = detail.repeat;
  const previous = repeat?.snapshot;
  const current = activeCondition();
  const differences = previous ? conditionDifferences(previous, current) : [];
  const repeatPayload = {repeat_run_id: run.id, confirmed: true};
  if (repeat?.available && previous && !differences.length) {
    await startQuick(repeatPayload, previous);
    return;
  }
  const reasons = {profile_archived: "上次线路档案已归档。请恢复档案后再重测。",
    profile_missing: "上次线路档案已移除。可以按当前条件测试。",
    run_in_progress: "上次运行仍在保存中，请稍后重试。", snapshot_unavailable: "缺少上次实际快照，无法精确重测。"};
  const dialog = modal("比较检测条件", el("div", {class: "stack"},
    differences.length > 0 && el("p", {}, "检测条件有变化。可重测上次快照，或按当前条件开始新测试。"),
    differences.length > 0 && table(["条件", "上次实际", "当前"], differences),
    !repeat?.available && el("p", {class: "hint"}, reasons[repeat?.reason] || "缺少上次实际快照，无法精确重测。"),
    el("p", {}, "请按所选条件确认代理客户端的实际线路、入口和 TUN。历史快照仅用于这次重测。")));
  const footer = $("dialog-actions");
  footer.replaceChildren(button("取消", () => dialog.close()),
    button("按当前条件开始新测试", async () => { await startQuick(conditionPayload(current), current); dialog.close(); },
      "", {disabled: !availableCondition(current)}),
    repeat?.available && previous ? button("按上次条件重测", async () => {
      await startQuick(repeatPayload, previous);
      dialog.close();
    }, "primary") : document.createTextNode(""));
}

async function stopQuick() {
  const response = await api("/api/jobs/cancel", state.job?.id ? {id: state.job.id} : {});
  if (response.cancelled) state.job = {...state.job, status: "cancelling", message: "正在取消并保存已取得的证据。"};
  render();
}

async function pollJob() {
  if (stopped || polling) return;
  polling = true;
  try {
    const previous = state.job;
    const data = await api("/api/job");
    const job = previous?.status === "cancelling" && data.job?.id === previous.id && data.job.status === "running"
      ? {...data.job, status: "cancelling"} : data.job;
    if (job?.id && job.id === previous?.id && previous.conditions && !job.conditions) job.conditions = previous.conditions;
    state.job = job;
    state.runtime = data.runtime || state.runtime;
    updateRuntime();
    const different = JSON.stringify(previous) !== JSON.stringify(job);
    if (job?.run_id && !jobRunning() && pathId(job.run_id) && job.run_id !== quickRun?.id) {
      await syncState(false);
      await loadRun(job.run_id, "quick");
      if (page === "history" && !viewedRun) loadHistory();
      if (page === "overview") render();
    } else if (different) {
      updateTopbar();
      const progress = $("job-progress");
      if (progress && jobRunning() && ["running", "queued", "cancelling"].includes(previous?.status)) {
        updateProgress(progress, job);
      } else if (page === "quick") render();
      if (page === "settings") $("self-check-status")?.replaceWith(selfCheckStatus());
    }
  } catch (error) {
    if (jobRunning()) showNotice(error.message, true);
  } finally {
    polling = false;
  }
}

function updateProgress(node, job) {
  node.querySelector("[data-progress-message]").textContent = job.message || job.stage || "等待测量任务。";
  node.querySelector("[data-progress-status]").replaceChildren(badge(job.status, statusNames[job.status]));
  const sources = {common: "常用条件", temporary: "临时条件", history: "历史快照"};
  node.querySelector("[data-progress-conditions]").replaceChildren(meta(job.conditions ? conditionFields(job.conditions)
    .concat([["本次条件来源", sources[job.conditions.source] || "未记录"]])
    : [["本次检测方式", actualIngress(job)]]));
  node.querySelector("button").disabled = job.status === "cancelling";
}

function quick() {
  const run = quickRun || state.latest_run;
  const pending = state.job;
  const body = [];
  if (jobRunning() && pending?.kind !== "self-check") {
    const progress = el("div", {id: "job-progress", class: "stack"},
      el("div", {"data-progress-status": true}), el("p", {"data-progress-message": true, role: "status"}),
      el("div", {"data-progress-conditions": true}),
      el("progress", {class: "progress", "aria-label": "快测进度"}),
      actions(button("取消快测", stopQuick)));
    updateProgress(progress, pending);
    body.push(section("快测进度", progress));
  } else if (pending?.kind === "quick" && pending.status === "failed" && !pending.run_id) {
    body.push(section("快测未完成", el("p", {role: "alert"}, pending.message || "请检查快测条件后重试。")));
  } else if (run) {
    body.push(runDetails(run));
  } else {
    body.push(section("开始快测", el("p", {class: "empty"}, availableCondition()
      ? "本次检测包含本地代理、HTTPS 小请求和一次 Cloudflare 限量下载。"
      : "请从顶部选择检测条件并确认线路。也可以先新建档案。")));
  }
  return [
    heading("即时检测", "一次快测的应用载荷预算为 10 MB，最长约 45 秒。",
      run && button("再测一次", () => repeatQuick(run), "", {disabled: busy || jobRunning()})),
    body,
  ];
}

async function loadRun(id, view) {
  if (!pathId(id)) return;
  try {
    const data = await api(`/api/runs/${id}`);
    const run = data.run ? {...data.run, ...Object.fromEntries(Object.entries(data).filter(([key]) => key !== "run"))} : data;
    if (view === "quick") quickRun = run;
    else if (viewedRun?.id === id) viewedRun = run;
  } catch (error) {
    if (view === "history" && viewedRun?.id === id) viewedRun = {id, error: error.message};
    else if (view === "quick" && page === "quick") showNotice(error.message, true);
  }
  if (page === view) render();
}

function allowedLink(value, prefix) {
  if (typeof value !== "string" || !value.startsWith(prefix) || value.includes("\\")) return null;
  const parsed = new URL(value, location.origin);
  return parsed.origin === location.origin && parsed.pathname.startsWith(prefix) ? parsed.pathname + parsed.search : null;
}

function stageTable(stages) {
  return stages?.length > 0 && table(
    ["请求阶段", "状态", "耗时", "应答或错误码", "说明"], stages.map((stage) => [
      text(stage.label || stage.key), badge(stage.status), measure(stage.elapsed_ms, "ms"),
      text(stage.code, "—"), probeReason(stage.error),
    ]), [], "probe-stages");
}

function probeTable(samples) {
  if (!samples?.length) return el("p", {class: "empty"}, "暂无已记录的请求。");
  return el("div", {},
    table(["请求", "状态", "实收", "首字节", "总耗时"], samples.map((sample) => [
      sampleNames[sample.target] || text(sample.target),
      badge(sample.status), measure(sample.actual_bytes, "B", "未记录"),
      measure(millis(sample.ttfb_s), "ms"), measure(millis(sample.total_s ?? sample.wall_s), "ms"),
    ]), [2, 3, 4]),
    samples.map((sample) => {
      const domain = typeof sample.target_url === "string" ? sample.target_url.replace(/^https:\/\//, "").split("/")[0] : null;
      return el("details", {}, el("summary", {}, `${sampleNames[sample.target] || text(sample.target)}请求证据`),
        kv([
          ["检测状态", statusNames[sample.status] || text(sample.status)],
          ["检测方法", text(sample.method?.replaceAll(" / ", "，"), "未记录")],
          httpsSamples.has(sample.target) ? ["入口方式", actualIngress(sample)] : ["探针类型", sampleNames[sample.target] || "未记录"],
          ["目标", text(domain, "未记录")], ["目标 IP 版本", text(sample.family)],
          ["HTTP 响应码", text(sample.http, "未记录")], ["ICMP 应答或 API 代码", text(sample.icmp_code, "未记录")],
          ["目标载荷", measure(sample.expected_bytes, "B", "未记录")], ["实收", measure(sample.actual_bytes, "B", "未记录")],
          ["发现失败的阶段", failureStage(sample)], ["网关 RTT", measure(sample.rtt_ms, "ms")],
          ["结果说明", probeReason(sample.error || sample.reason || sample.note, "未记录")],
        ]), stageTable(sample.stages));
    }));
}

function probeReason(value, fallback = "—") {
  const labels = {
    deadline: "超过截止时间", parent_deadline: "超过整次检测时限", user_cancelled: "用户取消",
    response_limit_reached: "达到读取上限", response_incomplete: "响应未收齐", http_response_unexpected: "HTTP 响应不符合预期",
    certificate_verification: "证书校验失败", socks_reply_eof: "代理应答提前结束", socks_method_rejected: "代理拒绝握手方式",
    socks_invalid_version: "代理应答版本无效", socks_invalid_connect_reply: "CONNECT 应答无效",
    socks_connect_rejected: "代理拒绝连接目标", http_connect_authentication_required: "代理要求认证，当前仅支持无认证入口",
    http_connect_rejected: "代理拒绝 HTTP CONNECT", http_connect_reply_eof: "CONNECT 应答提前结束",
    http_connect_invalid_response: "CONNECT 应答格式无效", http_connect_headers_too_large: "CONNECT 应答头超过上限",
    SSLEOFError: "TLS 连接提前结束", UNEXPECTED_EOF_WHILE_READING: "TLS 连接提前结束",
    ConnectionResetError: "连接被重置", ConnectionRefusedError: "连接被拒绝", not_applicable: "当前系统不适用",
  };
  return labels[value] || text(value, fallback);
}

function gatewayEvidence(selection) {
  if (!selection) return null;
  return el("details", {}, el("summary", {}, "网关选择依据"),
    kv([["选中网关", text(selection.address, "未选中")],
      ["选中接口", text(selection.interface?.name, "未选中")],
      ["选择依据", text(selection.reason_label || selection.reason, "未记录")]]),
    selection.candidates?.length > 0 && table(["候选网关", "接口", "依据"], selection.candidates.map((candidate) => [
      text(candidate.address), text(candidate.interface?.name || candidate.interface_name || candidate.name),
      text(candidate.reason_label || candidate.reason, "—"),
    ])));
}

const interfaceLabels = {physical: "物理", virtual: "虚拟", loopback: "回环", unknown: "未知"};

function interfaceEvidence(usage) {
  if (!usage) return null;
  const reason = {not_applicable: "当前系统不支持此接口采样", counters_reset: "计数器重置",
    missing_start: "缺少起始样本", missing_end: "缺少结束样本", reset: "计数器重置",
    interface_changed: "采样期间接口变化"};
  return el("details", {}, el("summary", {}, "各网卡计数与速率"),
    kv([["采样窗", measure(usage.seconds, "秒")], ["窗口状态", statusNames[usage.status] || text(usage.status)]]),
    el("p", {class: "hint"}, "物理和虚拟接口分别统计。计数覆盖本机接口流量，可能包含其他应用和协议开销。"),
    usage.rows?.length ? table(["网卡", "类型", "接收 B", "发送 B", "接收 Mbps", "发送 Mbps", "说明"],
      usage.rows.map((row) => [text(row.name, "未命名"), interfaceLabels[row.scope] || "未知",
        num(row.rx), num(row.tx), num(row.rx_mbps), num(row.tx_mbps), text(reason[row.reason] || row.reason, "—")]),
      [2, 3, 4, 5]) : el("p", {class: "empty"}, "没有已记录的接口计数。"));
}

function runReference(run) {
  const reference = run.reference || run.details?.diagnostic;
  if (!reference) return null;
  const knownModes = {raw: "仅显示原值", declared: "声明条件相近（低置信度）", verified: "条件已核验"};
  const reasons = {
    included: "完整成功且条件一致", user_excluded: "用户标记异常",
    run_incomplete: "运行取消、失败或部分完成", sample_incomplete: "限量下载未收齐",
    conditions_unknown: "比较条件不完整", conditions_differ: "测量或路径条件不同",
  };
  const count = reference.historical?.count;
  const minimum = reference.minimum_samples ?? 5;
  const download = sampleOf(run, "https_download");
  const tips = [];
  if (reference.current_reason && reference.current_reason !== "included") {
    tips.push(`本次未纳入：${reference.current_reason_label || reasons[reference.current_reason] || reference.current_reason}。`);
  } else if (download.status && download.status !== "ok") {
    tips.push("本次下载未完整成功。请先检查失败阶段，再按相同条件复测。");
  }
  if (reference.mode === "raw") tips.push("条件不足。可填写实际接入网络和 TUN，或到历史查看原始记录。");
  if (reference.mode === "declared") tips.push("可用相近历史作对照。相近声明的结果保持低置信度，故障段仍未知。");
  if (hasNumber(count) && count < minimum) tips.push(`至少需要 ${minimum} 个符合条件的历史样本。建议在同一线路、接入网络及 TUN 状态下逐步积累成功结果。`);
  const audit = reference.reference_samples || [];
  return section("历史性能参考", el("div", {class: "stack"},
    kv([["对照条件", knownModes[reference.mode] || "未记录"], ["有效历史样本", num(count, "未记录")],
      ["历史下载中位数", measure(reference.historical?.median_mbps, "Mbps", "样本不足")],
      ["历史保持率", measure(reference.retention_percent, "%", "无可用参考")]]),
    tips.map((tip) => el("p", {class: "hint"}, tip)),
    audit.length > 0 && el("details", {}, el("summary", {}, "历史样本纳入与排除依据"),
      table(["检测时间", "纳入状态", "依据"], audit.map((row) => [
        date(row.start_utc), row.included ? "纳入" : "排除", row.reason_label || reasons[row.reason] || text(row.reason),
      ])))));
}

function runDetails(run) {
  const summary = summaryOf(run);
  const id = pathId(run.id);
  const report = allowedLink(run.report_url, id ? `/api/runs/${id}/report` : "/api/runs/invalid/");
  const config = run.settings || {};
  const environment = run.details?.environment || run.environment || {};
  const details = summary.sections || [];
  const summaryOverlap = new Set(["local", "proxy", "small", "download", "interfaces"]);
  const context = details.find((entry) => entry.id === "context")?.fields || [];
  const contextValue = (label, fallback) => context.find((item) => item.label === label)?.value || fallback;
  const gateway = run.gateway_selection || run.details?.gateway_selection;
  const usage = run.interface_usage || run.details?.interface_usage;
  const reference = runReference(run);

  return el("div", {class: "stack"},
    el("section", {class: "card result"},
      el("div", {class: "card-header"}, el("div", {},
        el("h2", {}, "测量结果", badge(run.status)),
        runMeta(run)),
      actions(report ? link("打开本次报告", report, true) : el("span", {class: "hint"}, "报告不可用"),
        id && page === "history" && button("再测一次", () => repeatQuick(run), "link", {disabled: busy || jobRunning()}),
        id && button("脱敏导出", () => exportRun(id), "link"))),
      downloadMetrics(run), requestFailures(run),
      el("div", {class: "stack"}, el("strong", {}, summary.headline || statusNames[run.status] || "运行结果"),
        summary.verdict && summary.verdict !== summary.headline && el("p", {}, summary.verdict),
        run.error && el("p", {class: "hint"}, run.error),
        el("p", {class: "hint"}, summary.scope || "单次测量仅覆盖实测窗口，线路容量、上传与业务丢包均未测。"))),
    section("具体请求", probeTable(run.samples), el("span", {class: "hint"}, "展开请求查看证据")),
    el("div", {class: "detail-grid"},
      section("本次检测条件", el("div", {class: "stack"}, kv([
        ["声明线路", text(config.name)], ["代理协议", protocol(config)], ["本地代理地址", proxy(config)],
        ["实际检测方式", actualIngress(run)],
        ["本次接入网络", contextValue("接入网络", text(environment.network_name))], ["本次 TUN 声明", tun(environment)],
        ["网络设置来源", text(environment.source, "未记录")], ["整次耗时", contextValue("整次耗时", "未记录")],
      ]), el("p", {class: "hint"}, "这是本次快测保存的条件。TUN 开启可能间接影响路由或代理核心。TUN 转发能力和 UDP 质量未测。"),
      run.revision && el("details", {}, el("summary", {}, "识别信息"), kv([["配置快照 ID", run.revision]])))),
      details.filter((entry) => summaryOverlap.has(entry.id) || (!reference && entry.id === "history")).map((entry) =>
        section(entry.title, el("div", {class: "stack"}, kv(entry.fields.map(({label, value}) => [label, value])),
          entry.id === "local" && gatewayEvidence(gateway),
          entry.id === "proxy" && run.socks_owners?.length > 0 && el("details", {}, el("summary", {}, "本地代理监听信息"),
            kv([["本地代理地址", proxy(config)], ["监听进程 ID", run.socks_owners.join("、")]]),
            el("p", {class: "hint"}, "监听进程只用于核对本机入口，实际节点身份未核验。")),
          entry.id === "interfaces" && interfaceEvidence(usage)))),
      !details.some((entry) => entry.id === "local") && gateway && section("本地连接", gatewayEvidence(gateway)),
      !details.some((entry) => entry.id === "interfaces") && usage && section("本机网络负载", interfaceEvidence(usage)),
      reference));
}

async function exportRun(id) {
  const result = await api(`/api/runs/${id}/export`, {});
  const href = allowedLink(result.download_url, "/api/exports/");
  if (!href) throw new Error("导出已生成，下载地址不可用。");
  modal("脱敏导出", el("div", {class: "stack"}, el("p", {}, "导出文件已在本机生成。"), link(result.name || "下载脱敏导出", href, true)));
}

function fieldSchema() { return Array.isArray(state.fields) ? state.fields : state.fields?.fields || []; }

function findProfile() {
  return getProfile(selectedProfileId) || currentProfile() || (state.profiles || [])[0];
}

function fieldValue(item, config) {
  if (item.applies && !item.applies.includes(config.protocol)) return "不适用";
  const value = config[item.key];
  if (item.key === "entry_allowed") return value ? "已授权" : "未授权";
  if (item.key === "protocol") return protocol(config);
  if (["proxy_mode", "transport"].includes(item.key) && !value) return "未知";
  if (value === "unknown" || value === "?") return "未知";
  if (value === "auto") return "自动";
  return text(value === null || value === undefined || value === "" ? "" :
    profileChoice(item, value) || (item.unit ? `${value} ${item.unit}` : value), "未设置");
}

function profileChoice(item, value) {
  if (item.key === "protocol") return protocols[value];
  const label = item.choices?.[value];
  return typeof label === "string" ? label.replace("QUIC/UDP", "QUIC（基于 UDP）") : label;
}

function fieldRequirement(item, config) {
  if (item.applies && !item.applies.includes(config.protocol)) return "不适用";
  return requiredProfileFields.has(item.key) ? "必填" : "选填";
}

function matchingFields(config, query = fieldQuery) {
  const search = query.trim().toLocaleLowerCase();
  return fieldSchema().filter((item) => [item.label, item.key, item.help, item.unit, item.group,
    fieldValue(item, config)].join(" ").toLocaleLowerCase().includes(search));
}

function groupedFields(config, query) {
  const fields = matchingFields(config, query).filter((item) =>
    profileEdit?.operation !== "temporary" || temporaryFields.has(item.key));
  const groups = [...new Set(fields.map((item) => item.group))];
  groups.sort((left, right) => {
    const order = (value) => groupOrder.includes(value) ? groupOrder.indexOf(value) : groupOrder.length;
    return order(left) - order(right);
  });
  return groups.map((group) => [group, fields.filter((item) => item.group === group)]);
}

function profileCatalog(config) {
  const groups = groupedFields(config);
  if (!groups.length) return el("p", {class: "empty"}, "没有与搜索内容匹配的字段。");
  return el("div", {class: "stack"}, groups.map(([group, fields]) =>
    el("section", {class: "profile-section"},
      el("h3", {}, group), table(["字段", "当前值", "含义"], fields.map((item) => [
        el("div", {}, el("strong", {}, item.label),
          el("p", {class: "hint"}, fieldRequirement(item, config), item.unit ? `（${item.unit}）` : "")),
        fieldValue(item, config), el("span", {class: "hint"}, item.help),
      ]), [], "profile-fields"))));
}

function profileList() {
  const profiles = (state.profiles || []).filter(({settings, active, revision, id}) =>
    [settings.name, settings.device_name, protocol(settings), revision,
      active ? "启用" : "归档", id === currentProfile()?.id ? "当前" : ""]
      .join(" ").toLocaleLowerCase().includes(profileQuery.trim().toLocaleLowerCase()));
  return profiles.length ? profiles.map((profile) => {
    const current = profile.id === currentProfile()?.id;
    const config = profile.settings;
    const status = !profile.active ? "已归档" : current ? "当前档案" : "已启用";
    const item = el("button", {
      type: "button", class: "profile-link", "aria-current": profile.id === findProfile()?.id ? "true" : undefined,
      on: {click: () => {
        selectedProfileId = profile.id;
        profileEdit = undefined;
        fieldQuery = "";
        render();
        $("profile-name")?.focus();
      }},
    }, el("strong", {}, config.name),
    [["协议", protocol(config)], ["VPS", text(config.device_name, "未设置")], ["状态", status]].map(([label, value]) =>
      el("span", {class: "profile-preview-row"}, el("small", {class: "muted"}, label), el("span", {}, value))));
    return item;
  }) : el("p", {class: "empty"}, "没有符合条件的档案。");
}

function profiles() {
  const profile = findProfile();
  const search = el("input", {type: "search", id: "profile-search", placeholder: "名称、协议、VPS 或版本", value: profileQuery});
  const list = el("div", {class: "profile-list"}, profileList());
  search.addEventListener("input", () => { profileQuery = search.value; list.replaceChildren(...[profileList()].flat()); });

  return [
    heading("档案", "档案记录你的声明。请在代理客户端和 VPS 上分别应用实际设置。",
      button("新建档案", () => editProfile("create"), "primary")),
    el("div", {class: "profile-grid"},
      section("线路档案", el("div", {}, field("搜索档案", search), list)),
      profileEdit ? profileEditor() : profile ? profileViewer(profile) :
        section("完整档案预览", el("p", {class: "empty"}, "还没有档案。新建时至少填写线路名称、代理协议和本地端口。"))),
  ];
}

function profileViewer(profile) {
  const config = profile.settings;
  const search = el("input", {type: "search", id: "field-search", placeholder: "例如 IP、端口、带宽", value: fieldQuery});
  const catalog = el("div", {id: "profile-catalog"}, profileCatalog(config));
  search.addEventListener("input", () => { fieldQuery = search.value; catalog.replaceChildren(profileCatalog(config)); });
  const current = profile.id === currentProfile()?.id;
  return el("section", {class: "card stack"},
    el("div", {class: "card-header"},
      el("div", {}, el("h2", {id: "profile-name", tabindex: -1}, config.name),
        meta([["协议", protocol(config)], ["VPS", text(config.device_name, "未设置")],
          ["状态", current ? "当前档案" : profile.active ? "已启用" : "已归档"]])),
      button("编辑档案", () => editProfile("edit", profile), "primary")),
    actions(
      profile.active && !current && button("用于检测", () => openConditionEditor(profile.id)),
      button("复制为变体", () => editProfile("copy", profile)),
      profile.active && button("临时参数快测", () => {
        if (activeCondition()?.profile_id !== profile.id || !availableCondition()) {
          openConditionEditor(profile.id);
          showNotice("请先在顶部确认使用此档案，再修改本次快测的临时参数。");
          return;
        }
        editProfile("temporary", profile);
      }, "", {disabled: jobRunning()}),
      button(profile.favorite ? "取消收藏" : "收藏", async () => {
        await api("/api/profiles/favorite", {profile_id: profile.id});
        await syncState();
      }),
      button(profile.active ? "归档" : "恢复启用", () => archiveProfile(profile)),
      button("删除档案", () => deleteProfile(profile), "destructive")),
    el("p", {class: "hint"}, `本地入口类型是客户端声明。为此线路记忆的检测方式是 ${entryMethods[state.conditions?.profiles?.[profile.id]?.ingress || defaultIngress(config)]}，可从顶部调整。`),
    el("div", {class: "profile-toolbar"}, el("h2", {}, "完整档案预览"), field("搜索字段", search)),
    catalog,
    el("details", {}, el("summary", {}, "档案识别信息"), kv([
      ["档案 ID", text(profile.id)], ["配置快照 ID", text(profile.revision)], ["参数版本 ID", text(profile.parameter_id)],
    ])));
}

function archiveProfile(profile) {
  const heading = profile.active ? "归档档案" : "恢复启用档案";
  return confirmAction(heading, profile.active ? `归档后，「${profile.settings.name}」的历史仍可查看。` :
    `恢复后可再次选择「${profile.settings.name}」运行快测。`, heading, async () => {
    await api("/api/profiles/archive", {profile_id: profile.id, active: !profile.active});
    await syncState();
    return "档案状态已更新。";
  });
}

async function deleteProfile(profile) {
  const preview = await api("/api/profiles/delete-preview", {profile_id: profile.id});
  const scope = select("delete-scope", {entry: "仅移除档案入口，保留历史", permanent: "永久删除专属历史与可确认的报告"}, "entry");
  const backup = el("input", {type: "checkbox", id: "delete-backup", checked: true, disabled: true});
  scope.addEventListener("change", () => { backup.disabled = scope.value !== "permanent"; });
  modal("删除档案",
    el("div", {class: "fields"}, el("p", {}, profile.settings.name),
      kv([["关联运行", text(preview.run_count ?? preview.runs, "未记录")],
        ["可确认独占的报告", text(preview.exclusive_reports ?? preview.file_count, "未记录")],
        ["预计移除报告空间", measure(preview.bytes, "B", "未记录")]]),
      field("删除范围", scope), el("label", {for: backup.id}, backup, "先创建私人备份")),
    "预览删除范围", () => {
      const permanent = scope.value === "permanent";
      confirmAction("再次确认删除", permanent ? `将永久删除「${profile.settings.name}」的专属历史与可确认的报告。`
        : `将移除「${profile.settings.name}」的档案入口，历史仍可查看。`, permanent ? "确认永久删除" : "确认移除", async () => {
        await api("/api/profiles/delete", {
          profile_id: profile.id, confirmation: preview.confirmation || preview.token, permanent,
          backup: permanent && backup.checked,
        });
        selectedProfileId = undefined;
        await syncState();
        return permanent ? "专属历史已删除。" : "档案入口已移除。";
      }, true);
    }, true);
}

function editProfile(operation, profile) {
  const original = profile?.settings || {};
  const values = operation === "create" ? {protocol: "other", proxy_mode: "unknown", port: 10808}
    : operation === "copy" ? {...original, name: `${original.name} 副本`} : {...original};
  profileEdit = {operation, profile, original, values, vpsSource: "", vpsDrafts: {}};
  fieldQuery = "";
  render();
  $("edit-field-search")?.focus();
}

function fieldControl(item, values) {
  const property = item.key;
  const id = `edit-${property}`;
  const value = values[property];
  let input;
  if (item.choices && !(item.applies && !item.applies.includes(values.protocol))) {
    let keys = Object.keys(item.choices);
    if (property === "transport" && Array.isArray(state.transports?.[values.protocol])) {
      keys = state.transports[values.protocol].filter((key) => key in item.choices);
    }
    const options = Object.fromEntries(keys.map((key) => [key, profileChoice(item, key)]));
    input = select(id, options, String(value ?? Object.keys(options)[0]));
    input.addEventListener("change", () => {
      if (property === "entry_allowed") values[property] = input.value === "true" || input.value === "1";
      else values[property] = input.value;
      if (property === "protocol") {
        values.transport = state.transports?.[input.value]?.[0];
        values.entry_allowed = false;
        $("profile-edit-controls").replaceChildren(...[editControls(values)].flat());
        $(id)?.focus();
      }
    });
  } else {
    const numeric = ["port", "entry_port"].includes(property) || item.unit && !property.startsWith("hy2_");
    input = el("input", {id, value: value ?? "", type: numeric ? "number" : "text",
      required: ["name", "port"].includes(property), maxlength: numeric ? undefined : 120,
      min: numeric ? (property.includes("port") ? 1 : 0) : undefined,
      max: property.includes("port") ? 65535 : undefined, step: numeric ? (property.includes("port") ? 1 : "any") : undefined});
    input.addEventListener("input", () => {
      const next = input.value.trim();
      values[property] = next === "" ? null : numeric ? input.valueAsNumber : next;
      if (["entry", "entry_port"].includes(property)) {
        values.entry_allowed = false;
        const allowed = $("edit-entry_allowed");
        if (allowed) allowed.value = "false";
      }
    });
  }
  if (item.applies && !item.applies.includes(values.protocol)) {
    return el("div", {class: "field-edit"}, el("div", {}, el("strong", {}, item.label),
      el("p", {class: "hint"}, item.help)), el("span", {class: "hint"}, "不适用"));
  }
  input.setAttribute("aria-describedby", id + "-desc");
  return el("div", {class: "field-edit"}, el("div", {},
    el("label", {for: id}, item.label, item.unit ? `（${item.unit}）` : ""),
    el("p", {class: "hint", id: id + "-desc"}, `${fieldRequirement(item, values)}。 `, item.help)), input);
}

function editControls(values) {
  const groups = groupedFields(values);
  return groups.length ? groups.map(([group, fields]) => el("fieldset", {},
    el("legend", {}, group), fields.map((item) => fieldControl(item, values)))) :
    el("p", {class: "empty"}, "没有与搜索内容匹配的字段。");
}

function cancelEdit() {
  profileEdit = undefined;
  fieldQuery = "";
  render();
  $("profile-name")?.focus();
}

function vpsDefaults(original, choice) {
  if (!choice) return original;
  return {...getProfile(choice)?.settings, node_name: null, entry: "", entry_port: null, entry_allowed: false};
}

function vpsControls(profile, controls) {
  const {operation, values, original, vpsDrafts} = profileEdit;
  const same = el("input", {type: "radio", name: "copy-vps", id: "copy-vps-same", checked: !profileEdit.vpsSource});
  const other = el("input", {type: "radio", name: "copy-vps", id: "copy-vps-other", checked: Boolean(profileEdit.vpsSource)});
  const vpsOptions = {new: "新建 VPS"};
  const seen = new Set([profile?.device_id]);
  for (const item of state.profiles || []) {
    if (item.id === profile?.id || !item.settings.device_name || item.device_id && seen.has(item.device_id)) continue;
    seen.add(item.device_id);
    vpsOptions[item.id] = `使用已有 VPS：${item.settings.device_name}`;
  }
  const vpsChoice = select("vps-source", vpsOptions, profileEdit.vpsSource || "new");
  const sourceField = field("选择另一台 VPS", vpsChoice);
  sourceField.hidden = !profileEdit.vpsSource;
  const scopeNote = el("p", {class: "hint"},
    "新建 VPS 时，请重新填写服务器资料与套餐，并按实际节点补充入口；授权默认为未授权。");
  scopeNote.hidden = sourceField.hidden;
  const change = (choice) => {
    const previous = profileEdit.vpsSource;
    if (previous === choice) return;
    vpsDrafts[previous] = Object.fromEntries(vpsScopeFields.map((key) => [key, values[key]]));
    profileEdit.vpsSource = choice;
    const snapshot = vpsDrafts[choice] || vpsDefaults(original, choice);
    for (const key of vpsScopeFields) values[key] = snapshot[key] ?? (key === "entry_allowed" ? false : null);
    if (values.protocol !== original.protocol) values.entry_allowed = false;
    controls.replaceChildren(...[editControls(values)].flat());
  };
  const setMode = () => {
    sourceField.hidden = scopeNote.hidden = same.checked;
    change(same.checked ? "" : vpsChoice.value);
  };
  same.addEventListener("change", setMode);
  other.addEventListener("change", setMode);
  vpsChoice.addEventListener("change", setMode);
  return el("fieldset", {class: "stack vps-choice"}, el("legend", {}, operation === "copy" ? "变体使用的 VPS" : "档案使用的 VPS"),
    el("label", {class: "radio-option", for: same.id}, same,
      el("span", {}, el("strong", {}, "仍然使用当前 VPS"), el("small", {class: "hint"}, "适用于同一服务器修改协议或参数"))),
    el("label", {class: "radio-option", for: other.id}, other,
      el("span", {}, el("strong", {}, "用于另一台 VPS"), el("small", {class: "hint"}, "重新填写服务器信息，或选择已有 VPS"))),
    sourceField, scopeNote);
}

function profileEditor() {
  const {operation, profile, values} = profileEdit;
  const mode = {edit: "编辑档案", create: "新建档案", copy: "复制为变体", temporary: "临时参数快测"}[operation];
  const search = el("input", {type: "search", id: "edit-field-search", value: fieldQuery, placeholder: "例如 IP、端口、带宽"});
  const controls = el("div", {class: "stack", id: "profile-edit-controls"}, editControls(values));
  search.addEventListener("input", () => { fieldQuery = search.value; controls.replaceChildren(...[editControls(values)].flat()); });
  const form = el("form", {class: "stack", on: {submit: (event) => {
    event.preventDefault();
    try { previewProfile(); } catch (error) { showNotice(error.message, true); }
  }}}, el("p", {class: "hint"}, "保存只写入 NetLab 档案，由你在客户端和 VPS 上应用实际参数。"),
  ["copy", "edit"].includes(operation) && vpsControls(profile, controls), field("搜索字段", search), controls,
  actions(el("button", {class: "button primary", type: "submit"}, "预览差异"), button("取消编辑", cancelEdit)));
  return section(mode, form, operation === "temporary" ? el("span", {class: "tag"}, "只用于本次快测") : undefined);
}

function previewProfile() {
  const {operation, profile, original, values, vpsSource} = profileEdit;
  if (!values.name || !Number.isInteger(values.port) || values.port < 1 || values.port > 65535) {
    throw new Error("请输入档案名称及 1–65535 之间的本地代理端口。");
  }
  const changes = fieldSchema().filter((item) =>
    (operation !== "temporary" || temporaryFields.has(item.key)) &&
    fieldValue(item, original) !== fieldValue(item, values));
  if (["edit", "temporary"].includes(operation) && !changes.length && !vpsSource) {
    if (operation === "edit") {
      modal("预览差异", el("p", {}, "没有字段变化，无需保存。"));
      return;
    }
  }
  const needsEntryConfirm = values.entry_allowed &&
    (operation === "copy" || vpsSource || !original.entry_allowed ||
      values.entry !== original.entry || values.entry_port !== original.entry_port || values.protocol !== original.protocol);
  const showScope = operation === "copy" || Boolean(vpsSource);
  const scope = fieldSchema().filter((item) => vpsScopeFields.includes(item.key));
  const otherChanges = changes.filter((item) => !showScope || !vpsScopeFields.includes(item.key));
  const initial = vpsDefaults(original, vpsSource);
  const effect = (item) => {
    if (item.key === "entry_allowed") return values.entry_allowed ? (needsEntryConfirm ? "需要重新确认" : "保留") : "未授权";
    const newValue = fieldValue(item, values);
    if (vpsSource && ["", null, undefined].includes(values[item.key])) return "已清空，可按需填写";
    if (vpsSource && fieldValue(item, initial) === newValue) return "使用所选 VPS 的资料";
    return fieldValue(item, original) === newValue ? "保留" : "已修改";
  };
  const confirmEntry = el("input", {type: "checkbox", id: "confirm-entry", required: true});
  const condition = activeCondition();
  const body = el("div", {class: "stack"},
    showScope && el("h3", {}, "VPS 字段与授权"),
    showScope && el("p", {}, vpsSource === "new" ? "新 VPS 使用独立身份。旧设备和套餐资料已清空，旧档案与历史仍可查看。"
      : vpsSource ? "会使用所选 VPS 的设备与套餐资料。请按新节点核对入口和探测授权。"
        : "保留当前 VPS 身份。旧档案和历史快照仍可查看。"),
    showScope && table(["字段", "原值", "保存后", "处理"], scope.map((item) =>
      [item.label, fieldValue(item, original), fieldValue(item, values), effect(item)])),
    otherChanges.length ? table(["字段", "原值", "保存后"], otherChanges.map((item) =>
      [item.label, fieldValue(item, original), fieldValue(item, values)])) : !showScope && el("p", {}, "沿用原档案参数。"),
    operation === "temporary" && el("p", {}, "请先在代理客户端应用相同参数，再开始本次快测。"),
    operation === "temporary" && condition && meta(conditionFields(condition)),
    needsEntryConfirm && el("label", {for: confirmEntry.id}, confirmEntry, "我确认有权探测此入口 IP 和端口。"));
  const dialog = modal("预览差异", body, operation === "temporary" ? "确认并临时快测" : "保存档案", async () => {
    if (needsEntryConfirm && !confirmEntry.reportValidity()) return;
    const candidates = operation === "create" ? fieldSchema() : operation === "temporary" ? changes
      : fieldSchema().filter((item) => values[item.key] !== (vpsScopeFields.includes(item.key) ? initial[item.key] : original[item.key]));
    const settings = Object.fromEntries(candidates.filter((item) => Object.hasOwn(values, item.key) && values[item.key] !== undefined)
      .map(({key}) => [key, values[key]]));
    if (operation === "temporary") {
      if (activeCondition() !== condition || !availableCondition(condition)) throw new Error("检测条件已变化。请重新预览临时参数。");
      await startQuick({profile_id: profile.id, expected_revision: profile.revision, settings,
        ingress: condition.ingress, environment: {network_name: condition.environment?.network_name || "", tun: condition.environment?.tun || "unknown"},
        confirmed: true}, condition);
      dialog.close();
      return;
    }
    const response = await api("/api/profiles/save", {
      operation, profile_id: profile?.id, expected_revision: profile?.revision, settings,
      vps_source: vpsSource || undefined, confirm_entry: needsEntryConfirm ? confirmEntry.checked : undefined,
    });
    if (response.profile?.id) selectedProfileId = response.profile.id;
    profileEdit = undefined;
    fieldQuery = "";
    await syncState();
    dialog.close();
    showNotice("档案已保存。");
  });
}

async function loadHistory(offset = 0) {
  const request = ++historyEpoch;
  const search = new URLSearchParams(Object.entries({...historyQuery, offset,
    kind: historyKind === "monitor" ? "monitor" : ""}).filter(([, value]) => value));
  if (!offset) historyResults = undefined;
  try {
    const data = await api(`/api/history?${search}`);
    if (request !== historyEpoch) return;
    historyResults = {...data, offset};
  } catch (error) {
    if (request !== historyEpoch) return;
    historyResults = {error: error.message};
  }
  if (page === "history" && !viewedRun) render();
}

function trend(label, unit, records, getter) {
  const samples = records.map((run) => ({value: getter(run), time: run.start_utc, name: run.settings?.name}));
  const values = samples.map(({value}) => value).filter(hasNumber);
  if (!values.length) return el("figure", {class: "trend"}, el("figcaption", {}, label), el("p", {class: "empty"}, "所选运行暂无此指标。"));
  const canvas = el("canvas", {role: "img", "aria-label": `${label}（${unit}），${values.length} 条观测，数值见下方运行记录。`});
  window.requestAnimationFrame(() => {
    if (!canvas.isConnected) return;
    const context = canvas.getContext("2d");
    if (!context) return;
    const ratio = window.devicePixelRatio || 1;
    const width = canvas.clientWidth;
    const height = canvas.clientHeight;
    canvas.width = width * ratio;
    canvas.height = height * ratio;
    context.scale(ratio, ratio);
    const x = (index) => 40 + index * (width - 52) / Math.max(1, samples.length - 1);
    const guide = Math.max(1, Math.max(...values));
    const y = (value) => height - 12 - value / guide * (height - 25);
    context.font = getComputedStyle(canvas).getPropertyValue("--text-secondary") + " system-ui";
    context.textBaseline = "middle";
    for (const value of [0, guide / 2, guide]) {
      context.fillStyle = "#4e666d";
      context.fillText(num(value), 0, y(value));
      context.strokeStyle = "#d9e3e5";
      context.beginPath();
      context.moveTo(40, y(value));
      context.lineTo(width - 5, y(value));
      context.stroke();
    }
    context.fillStyle = "#0c625c";
    for (const [index, {value}] of samples.entries()) {
      if (hasNumber(value)) {
        context.beginPath();
        context.arc(x(index), y(value), 4, 0, 2 * Math.PI);
        context.fill();
      }
    }
  });
  return el("figure", {class: "trend"}, el("figcaption", {}, `${label}（${unit}）`), canvas,
    el("div", {class: "trend-axis"}, el("span", {}, date(samples[0].time, true)),
      el("span", {}, date(samples.at(-1).time, true))));
}

function historyFilters() {
  const choices = Object.fromEntries((state.profiles || []).map((profile) => [profile.id, profile.settings.name]));
  const status = Object.fromEntries(["complete", "partial", "failed", "cancelled", "interrupted"].map((key) => [key, statusNames[key]]));
  const networks = state.networks || {};
  const revisions = state.revisions || {};
  const revision = el("input", {id: "filter-revision", name: "revision", list: "history-revisions", value: historyQuery.revision || "", placeholder: "配置快照 ID"});
  const from = el("input", {id: "filter-from", name: "from", type: "date", value: historyQuery.from || ""});
  const to = el("input", {id: "filter-to", name: "to", type: "date", value: historyQuery.to || ""});
  const input = (id, name, options) => {
    const node = select(id, {"": "全部", ...options}, historyQuery[name] || "");
    node.name = name;
    return node;
  };
  const filters = el("form", {class: "stack", on: {submit: (event) => {
    event.preventDefault();
    historyQuery = Object.fromEntries(new FormData(filters));
    loadHistory();
    render();
  }}}, el("div", {class: "fields inline"},
    field("开始日期", from), field("结束日期", to), field("线路", input("filter-profile", "profile", choices)),
    historyKind === "quick" && [
      field("协议", input("filter-protocol", "protocol", protocols)), field("运行状态", input("filter-status", "status", status)),
      field("实际检测方式", input("filter-ingress", "ingress", entryMethods)),
      field("接入网络", input("filter-network", "network", networks)), field("参数版本", revision), field("TUN 声明", input("filter-tun", "environment", tunLabels)),
      el("datalist", {id: "history-revisions"}, Object.entries(revisions).map(([key, label]) => el("option", {value: key}, label))),
    ]),
  actions(el("button", {class: "button primary", type: "submit"}, "应用筛选"),
    button("清除筛选", () => { historyQuery = {}; loadHistory(); render(); })));
  return filters;
}

function historyKinds() {
  return actions(
    button("快测历史", () => navigate("history"), "", {"aria-pressed": String(historyKind === "quick")}),
    button("监测历史", () => navigate("history", {kind: "monitor"}), "", {"aria-pressed": String(historyKind === "monitor")}));
}

function historyMonitorRows() {
  const sessions = historyResults?.sessions || [];
  if (historyResults?.error) return el("p", {role: "alert"}, historyResults.error);
  if (!historyResults) return el("p", {class: "empty", role: "status"}, "正在读取监测会话…");
  if (!sessions.length) return el("p", {class: "empty"}, "没有符合筛选条件的监测会话。");
  return table(["开始时间", "结束时间", "线路", "检测方式", "会话状态", "完整会话报告", "操作"],
    sessions.map((session) => [
      eventDate(session.started_utc), session.ended_utc ? eventDate(session.ended_utc) : "进行中",
      text(session.settings?.name), actualIngress(session), monitorStatus(session.status),
      monitorReportActions(session, undefined, {compact: true}),
      pathId(session.id) && button("查看会话", () => navigate("monitor", {anchor: "end", session: session.id}), "link"),
    ]));
}

function historyNavigation(count) {
  const offset = historyResults?.offset || 0;
  return (offset > 0 || historyResults?.more) && actions(
    button("上一页", () => loadHistory(Math.max(0, offset - (historyResults.limit || 30))), "", {disabled: !offset}),
    button("下一页", () => loadHistory(offset + (historyResults.limit || count)), "", {disabled: !historyResults.more}));
}

function historyPage() {
  if (viewedRun) {
    return [
      heading("运行详情", undefined, button("返回历史列表", () => { viewedRun = undefined; navigate("history"); })),
      viewedRun.error ? section("无法读取运行", el("p", {role: "alert"}, viewedRun.error))
        : viewedRun.loading ? section("测量结果", el("p", {class: "empty"}, "正在读取运行详情…")) : runDetails(viewedRun),
    ];
  }
  if (historyKind === "monitor") return [
    heading("历史与报告", "按线路和日期查看已结束的监测会话。", historyKinds()),
    section("筛选监测会话", historyFilters()),
    section("监测会话", el("div", {class: "stack"}, historyMonitorRows(), historyNavigation(historyResults?.sessions?.length || 0))),
  ];
  const runs = historyResults?.runs || [];
  const display = historyResults?.error ? el("p", {role: "alert"}, historyResults.error)
    : !historyResults ? el("p", {class: "empty", role: "status"}, "正在读取历史…")
      : !runs.length ? el("p", {class: "empty"}, "没有符合筛选条件的运行记录。")
        : table(["本地时间", "线路", "协议", "检测方式", "接入网络", "TUN 声明", "检测状态", "完整下载 Mbps", "首字节 ms", "操作"], runs.map((run) => {
          const environment = run.details?.environment || run.environment || {};
          return [date(run.start_utc), text(run.settings?.name), protocol(run.settings), actualIngress(run), text(environment.network_name),
            tun(environment), badge(run.status), num(historyRate(run)), num(sampleFacts(run).download_ttfb_ms),
            pathId(run.id) ? button("查看详情", () => navigate("history", {run: run.id}), "link") : "不可用"];
        }), [7, 8]);

  const ordered = [...runs].reverse();
  return [
    heading("历史与报告", "筛选和对比本地快测，查看单次测量与离线报告。", historyKinds()),
    section("筛选运行", historyFilters()),
    runs.length > 0 && section("所选运行的观测值", el("div", {class: "stack"},
      el("p", {class: "hint"}, "每个点代表一次快测，可在运行详情查看条件与历史参考。"),
      el("div", {class: "trend-grid"}, trend("完整下载速率", "Mbps", ordered, historyRate),
        trend("下载首字节响应", "ms", ordered, (run) => sampleFacts(run).download_ttfb_ms)))),
    section("运行记录", el("div", {class: "stack"}, display, historyNavigation(runs.length))),
  ];
}

function historyRate(run) {
  const download = downloadSample(run);
  return download.status && download.status !== "ok" ? null : sampleFacts(run).download_mbps;
}

async function loadBackups() {
  try {
    const data = await api("/api/backups");
    state.backups = data.backups || [];
    state.backup_error = undefined;
  } catch (error) {
    state.backup_error = error.message;
  }
  if (page === "settings") $("backup-controls")?.replaceWith(backupControls());
}

function restoreDialog() {
  if (!state.backups?.length) {
    showNotice("请先创建私人备份。");
    return;
  }
  const choices = Object.fromEntries(state.backups.map((item) => [item.name, item.name]));
  const name = select("restore-backup", choices, Object.keys(choices)[0]);
  const folder = el("input", {id: "restore-folder", required: true, maxlength: 60, placeholder: "例如 NetLab-restore"});
  const dialog = modal("恢复到独立目录", el("div", {class: "fields"},
    field("本地备份", name), field("新目录名称", folder, "使用一个尚不存在的文件夹名称。")),
  "确认恢复", async () => {
    if (!folder.reportValidity()) return;
    const data = await api("/api/backups/restore", {name: name.value, folder: folder.value.trim(), confirmed: true});
    dialog.close();
    showNotice(`备份已恢复到独立目录 ${text(data.folder || data.name, folder.value)}。`);
  });
}

const displaySizes = [[90, "小（90%）"], [100, "标准（100%）"], [112.5, "大（112.5%）"], [125, "特大（125%）"]];
const exitChoices = {0: "关闭", 15: "15 分钟", 30: "30 分钟", 60: "60 分钟"};
let displayDraft;
let activityPoller;

function applyFontScale(value = displayDraft ?? state.preferences?.display?.font_scale ?? 100) {
  document.documentElement.dataset.fontScale = displaySizes.some(([size]) => size === Number(value)) ? value : 100;
}

function applyPreferences(result) {
  state.preferences = result.preferences || state.preferences;
  applyFontScale();
  updateTopbar();
}

function preferenceActions(label, resetLabel, group, read, apply, fieldName) {
  const submit = el("button", {class: "button primary", type: "submit"}, label);
  return {
    buttons: actions(submit, button(resetLabel, async () => {
      const result = await api("/api/preferences/reset", {group, field: fieldName});
      applyPreferences(result);
      if (group === "quick") await syncState(false);
      apply?.(state.preferences?.[group] || {});
      showNotice("已恢复默认设置。");
    })),
    onSubmit: async (event) => {
      event.preventDefault();
      if (submit.disabled) return;
      submit.disabled = true;
      try {
        const result = await api("/api/preferences", {group, values: read()});
        applyPreferences(result);
        if (group === "quick") await syncState(false);
        apply?.(state.preferences?.[group] || {});
        showNotice("设置已保存。");
      } catch (error) {
        showNotice(error.message, true);
      } finally {
        submit.disabled = false;
      }
    },
  };
}

function displaySettings() {
  const size = select("display-text-size", displaySizes, String(displayDraft ?? state.preferences?.display?.font_scale ?? 100));
  size.addEventListener("change", () => { displayDraft = Number(size.value); applyFontScale(); });
  const actions = preferenceActions("保存显示设置", "恢复标准字号", "display", () => ({font_scale: Number(size.value)}),
    (saved) => {
      displayDraft = undefined;
      size.value = String(saved.font_scale ?? 100);
      applyFontScale();
    }, "font_scale");
  return el("form", {class: "stack", on: {submit: actions.onSubmit}},
    field("全局字号", size, "切换即在当前页面预览。保存后，下次开启 NetLab 仍使用此字号，可与浏览器缩放一起使用。"),
    actions.buttons);
}

function quickSettings() {
  const saved = state.preferences?.quick || {};
  const method = select("default-entry-method", entryMethods, saved.ingress || "socks5");
  const reuse = el("input", {type: "checkbox", id: "reuse-recent-profile", checked: saved.reuse_recent !== false});
  const controls = preferenceActions("保存检测默认值", "恢复检测默认值", "quick",
    () => ({ingress: method.value, reuse_recent: reuse.checked}), (value) => {
      method.value = value.ingress || "socks5";
      reuse.checked = value.reuse_recent !== false;
    });
  return el("form", {class: "stack", on: {submit: controls.onSubmit}},
    ingressField(method, "默认入口方式"),
    el("label", {for: reuse.id}, reuse, "立即快测沿用最近选中的线路"),
    el("p", {class: "hint"}, "保存后，设为跟随程序缺省的线路从下一次任务使用新入口。已单独指定入口的线路仍按各自选择。关闭复用后，「立即快测」会先显示条件供确认。"),
    controls.buttons);
}

function monitorSettings() {
  let controls = monitorConfiguration("monitor-default", state.preferences?.monitor || {}, undefined, true);
  const body = el("div", {}, controls.content);
  const preferences = preferenceActions("保存监测默认值", "恢复监测默认值", "monitor",
    () => controls.read(), (saved) => {
      controls = monitorConfiguration("monitor-default", saved, undefined, true);
      body.replaceChildren(controls.content);
    });
  return el("form", {class: "stack", on: {submit: preferences.onSubmit}},
    el("p", {class: "hint"}, "保存后从下一次监测生效。启动时可以临时调整，观察 1 分钟和 5 分钟会选用对应时长。"), body, preferences.buttons);
}

function diagnosticSettings() {
  const thresholds = state.thresholds || {};
  const severe = el("input", {id: "threshold-severe", type: "number", required: true, step: "any", value: thresholds.severe ?? 50});
  const degraded = el("input", {id: "threshold-degraded", type: "number", required: true, step: "any", value: thresholds.degraded ?? 80});
  return el("form", {class: "stack", on: {submit: async (event) => {
    event.preventDefault();
    const values = {severe: severe.valueAsNumber, degraded: degraded.valueAsNumber};
    try {
      await api("/api/settings/thresholds", values);
      state.thresholds = values;
      showNotice("诊断参考阈值已保存。");
    } catch (error) { showNotice(error.message, true); }
  }}}, thresholdExplanation(),
  field("严重退化参考值（%）", severe, "默认 50%。"), field("退化参考值（%）", degraded, "默认 80%。"),
  actions(el("button", {class: "button primary", type: "submit"}, "保存参考阈值"),
    button("恢复参考阈值", async () => {
      await api("/api/settings/thresholds", {reset: true});
      severe.value = 50;
      degraded.value = 80;
      state.thresholds = {severe: 50, degraded: 80};
      showNotice("已恢复默认参考阈值。");
    })));
}

function elapsedText(value) {
  if (!hasNumber(value)) return "未记录";
  const seconds = Math.floor(value);
  const hours = Math.floor(seconds / 3600), minutes = Math.floor(seconds % 3600 / 60);
  return [hours && `${hours} 小时`, minutes && `${minutes} 分钟`, `${seconds % 60} 秒`].filter(Boolean).join(" ");
}

function updateRuntime() {
  const runtime = state.runtime || {};
  const labels = {standby: "后台待命", quick: "快测运行", monitor: "监测运行", working: "正在处理", stopping: "正在停止服务"};
  const status = runtime.status || (jobRunning() ? state.job?.kind === "quick" ? "quick" : "working"
    : state.monitor_active ? "monitor" : "standby");
  const task = {quick: "即时检测", monitor: "监测采样", working: "本地操作", stopping: "结束任务并保存记录"};
  const idle = runtime.idle || {};
  const idleText = {disabled: "已关闭", page_open: "管理页面可见，保持待命", busy: "任务结束后开始计时",
    counting: `约 ${elapsedText(idle.remaining_s)}后退出`, unknown: "等待确认管理页面状态"};
  for (const node of document.querySelectorAll("[data-runtime]")) {
    node.replaceChildren(meta([["服务状态", labels[status] || "未记录"], ["运行时长", elapsedText(runtime.uptime_s)],
      ["当前任务", task[status] || "无"], ["离开管理页面后自动退出", idleText[idle.status] || "等待确认"]]));
  }
}

function runtimeStatus() {
  return el("div", {"data-runtime": true});
}

async function observeShutdown(runtime) {
  if (stopped) return;
  stopped = true;
  for (const timer of [poller, monitorPoller, activityPoller]) clearInterval(timer);
  showNotice();
  const deadline = performance.now() + ((runtime?.shutdown?.timeout_s || 55) + 3) * 1000;
  let stage = runtime?.shutdown?.stage || "requested";
  while (performance.now() < deadline) {
    if (stage !== shutdownStatus) {
      shutdownStatus = stage;
      render();
    }
    await new Promise((resolve) => setTimeout(resolve, 300));
    try {
      const status = await api("/api/shutdown", undefined, "GET", {signal: AbortSignal.timeout(1800)});
      stage = status.runtime?.shutdown?.stage || stage;
      if (stage === "unconfirmed") {
        shutdownStatus = stage;
        render();
        return;
      }
    } catch (error) {
      if (stage === "closing" && !error.status) {
        shutdownStatus = "stopped";
        render();
        return;
      }
      if (error.status && error.status !== 409) break;
    }
  }
  shutdownStatus = "unknown";
  render();
}

function stopService() {
  return confirmAction("停止本机服务",
    "停止服务会结束当前监测和快测，并保存已取得的记录。浏览器在服务停止后无法操作。再次使用时请双击 Start.cmd。此操作不影响 v2rayN 或 VPS。",
    "确认停止", async () => {
      const data = await api("/api/shutdown", {confirmed: true});
      observeShutdown(data.runtime);
    }, true);
}

function runtimeSettings() {
  const minutes = select("idle-auto-exit", exitChoices, String(state.preferences?.runtime?.idle_minutes ?? 0));
  const controls = preferenceActions("保存退出设置", "恢复退出默认值", "runtime",
    () => ({idle_minutes: Number(minutes.value)}), (saved) => {
      minutes.value = String(saved.idle_minutes ?? 0);
      sendActivity();
    });
  return el("div", {class: "stack"}, runtimeStatus(),
    el("p", {class: "hint"}, "关闭标签页后，监测继续到设定时限或手动停止。双击 Start.cmd 可重新打开管理页。"),
    actions(button("停止服务", stopService, "destructive")),
    el("form", {class: "stack", on: {submit: controls.onSubmit}},
      field("离开管理页面后自动退出", minutes, "保存后即生效。切到其他标签、最小化窗口或关掉页面后，等任务结束才开始计时。管理页面保持可见时，服务继续待命。"),
      controls.buttons));
}

function backupControls() {
  return el("div", {class: "stack", id: "backup-controls"},
    el("h3", {}, "私人备份与恢复"),
    el("p", {class: "hint"}, "私人备份包含档案和报告。恢复写入独立目录，便于检查。"),
    el("p", {}, state.backup_error || (state.backups ? `本地备份 ${state.backups.length} 份` : "正在读取备份")),
    actions(button("创建私人备份", async () => {
      const data = await api("/api/backups/create", {});
      await loadBackups();
      showNotice(`已创建私人备份 ${text(data.name, "")}。`);
    }), button("恢复备份", restoreDialog, "", {disabled: !state.backups?.length}),
    state.storage?.can_open && button("打开备份目录", () => api("/api/data/open", {area: "backups"}))));
}

async function previewCleanup() {
  const days = state.preferences?.data?.retention_days ?? 14;
  const preview = await api("/api/monitor/cleanup-preview", {days});
  const body = el("div", {class: "stack"},
    kv([["样本保留期", `${preview.days ?? days} 天`], ["清理早于", date(preview.before)], ["符合范围的原始样本", preview.count]]),
    el("p", {}, "清理仅影响已结束会话的原始网卡和 HTTPS 样本。先创建私人备份，再清理。会话摘要和事件仍可查看。"));
  if (!preview.count) { modal("预览监测样本清理", body); return; }
  const dialog = modal("预览监测样本清理", body, "备份并确认清理", async () => {
    const result = await api("/api/monitor/cleanup", {confirmation: preview.confirmation, confirmed: true, backup: true});
    dialog.close();
    await loadBackups();
    showNotice(`已清理 ${num(result.removed, "0")} 条原始样本，并保留清理前的私人备份。`);
  }, true);
}

function selfCheckStatus() {
  const job = state.job?.kind === "self-check" ? state.job : null;
  return el("div", {class: "stack", id: "self-check-status"},
    job && el("p", {role: "status"}, badge(job.status), " ", text(job.message || job.stage, "")),
    actions(button("运行自检", async () => {
      const data = await api("/api/jobs/self-check", {});
      state.job = data.job;
      $("self-check-status")?.replaceWith(selfCheckStatus());
      updateRuntime();
    }, "", {disabled: jobRunning()})));
}

function dataSize(bytes) {
  if (!hasNumber(bytes)) return "未记录";
  const units = [[2 ** 30, "GiB"], [2 ** 20, "MiB"], [2 ** 10, "KiB"]];
  const [factor, unit] = units.find(([threshold]) => bytes >= threshold) || [1, "B"];
  return `${num(bytes / factor, factor === 1 ? 0 : 2)} ${unit}`;
}

async function showDataUsage() {
  const {database, groups, total_bytes, incomplete} = await api("/api/data/usage");
  const rows = [
    ["合计（不含程序和依赖）", total_bytes], ["SQLite 主文件", database.main_bytes],
    ["SQLite 写入日志（WAL）", database.wal_bytes], ["SQLite 共享内存文件（SHM）", database.shm_bytes],
    ["SQLite 回滚日志", database.journal_bytes], ["报告", groups.reports], ["备份", groups.backups],
    ["日志", groups.logs], ["脱敏导出", groups.exports], ["数据库预计可回收空间", database.reclaimable_bytes],
  ];
  modal("本地数据占用", el("div", {class: "stack"},
    kv(rows.map(([label, bytes]) => [label, dataSize(bytes)])),
    el("p", {class: "hint"}, `SQLite 每页 ${num(database.page_size, 0)} B，当前有 ${num(database.free_pages, 0)} 个空闲页。可回收空间为估算。`),
    incomplete && el("p", {role: "status"}, "部分目录暂时无法读取，显示的是已统计的数据。"),
    el("details", {}, el("summary", {}, "查看精确字节"),
      kv(rows.map(([label, bytes]) => [label, `${num(bytes, 0)} B`])))));
}

function dataSettings() {
  const storage = state.storage || {};
  const keep = select("monitor-retention-days", {7: "7 天", 14: "14 天", 30: "30 天"},
    String(state.preferences?.data?.retention_days ?? 14));
  const controls = preferenceActions("保存保留设置", "恢复保留默认值", "data",
    () => ({retention_days: Number(keep.value)}), (saved) => { keep.value = String(saved.retention_days ?? 14); });
  return el("div", {class: "stack"},
    kv([["数据根目录", text(storage.path || storage.root, "请查看 NetLab 便携目录")],
      ["SQLite 主文件", dataSize(storage.database_bytes)]]),
    el("p", {class: "hint"}, "快测只保存测速结果和请求证据，下载内容在读取后丢弃。"),
    actions(button("查看空间明细", showDataUsage),
      storage.can_open && button("打开数据目录", () => api("/api/data/open", {area: "root"}))),
    backupControls(),
    state.monitor_available && el("details", {}, el("summary", {}, "样本保留与手动清理"),
      el("div", {class: "stack"}, el("form", {class: "stack", on: {submit: controls.onSubmit}},
        field("监测原始样本保留期", keep, "仅用于下次手动清理的范围预览。默认保留 14 天，NetLab 不会自动清理。"),
        controls.buttons), actions(button("清理旧监测样本", previewCleanup, "destructive")))),
    el("details", {}, el("summary", {}, "自检与数据库维护"),
      el("p", {class: "hint"}, "自检查看本机接口与系统采集能力，日志留在本机。"), selfCheckStatus(),
      actions(button("整理数据库", () => confirmAction("整理数据库",
        "整理把 SQLite 文件中的闲置空间还给磁盘，保留有效历史和备份。请先结束采集与本地任务。NetLab 会检查磁盘空间和数据库完整性。",
        "确认整理", async () => {
          const result = await api("/api/settings/compact", {confirmed: true});
          await syncState();
          return `已整理数据库。整理前 ${dataSize(result.before_bytes)}，整理后 ${dataSize(result.after_bytes)}，释放 ${dataSize(result.bytes)}。`;
        })))));
}

function settings() {
  return [
    heading("设置", "字号可立即预览。检测与监测默认值用于下一次任务。各项保存后即可使用。"),
    el("div", {class: "settings-grid"},
      section("显示与界面", displaySettings()),
      section("检测默认值", quickSettings()),
      section("监测默认值", monitorSettings()),
      section("诊断参考", diagnosticSettings()),
      section("运行与退出", runtimeSettings()),
      section("数据与维护", dataSettings())),
  ];
}

function thresholdExplanation() {
  return el("div", {class: "stack"},
    el("p", {}, "历史保持率＝本次完整下载速率 ÷ 可比历史中位数。条件已核验且至少有 5 个符合条件的历史样本时，使用这两个阈值作为参考。"),
    el("p", {class: "hint"}, "例如历史中位数是 6 Mbps，50% 对应 3 Mbps，80% 对应 4.8 Mbps。声明条件相近时置信度低，单凭保持率无法判定故障。"));
}

function guide() {
  const action = (label, view) => button(label, () => navigate(view), "link");
  return [
    heading("使用指南", "在 NetLab 本地查看快测、监测和管理档案的步骤。"),
    el("div", {class: "guide-grid"},
      section("一键快测", el("div", {class: "stack"},
        el("p", {}, "先在代理客户端选定线路和 TUN，再从顶部「调整检测条件」记录相应档案、SOCKS5 或 HTTP CONNECT 以及接入网络。点「立即快测」使用顶部显示的条件。"),
        el("p", {}, "快测最多约 45 秒，应用载荷预算 10 MB。结果中展开请求证据可看失败阶段、实收和耗时，也可以打开本次离线报告。"),
        el("p", {}, "日常线路点「设为常用」。例如切到手机热点对比时，可设为临时条件，连续快测后再点「恢复常用」。同一标签页刷新仍保留临时条件，重开 Start.cmd 使用常用条件。"),
        el("p", {class: "hint"}, "「再测一次」沿用上次实际快照。顶部条件改变后，可先查看差异，再选择按上次或当前条件测试。"),
        action("查看即时检测", "quick"))),
      section("晚高峰持续监测", el("div", {class: "stack"},
        el("p", {}, "想观察晚高峰时，开始「持续监测」后照常用网。用 1 分钟或 5 分钟观察先确认网卡和探针采样可用。"),
        el("p", {}, "开始前可设置时长、网卡采样间隔、HTTPS 探针间隔和预算。间隔越短，主动请求越密。预算用完后停止主动探针，网卡观测可继续。预算为 0 仅观测网卡。"),
        el("p", {}, "感到网络异常时，可在监测中标记此刻，回看前后两分钟。若已在会话里预留额度，可手动请求短时加密采样，或预先启用连续失败时自动加密。"),
        el("p", {class: "hint"}, "图表并排展示网卡流量和 HTTPS 响应。网卡涵盖多个应用。两条曲线同时变化只能作为线索。"),
        action("查看监测", "monitor"))),
      section("停止监测与重开管理页", el("div", {class: "stack"},
        el("p", {}, "关闭浏览器标签页后，监测继续到设定时限或手动停止。双击 ", el("code", {}, "Start.cmd"), " 可重新打开本机管理页并查看现有任务。"),
        el("p", {}, "在监测页点「停止监测」会保存本次会话，本机管理页可继续使用。在设置点「停止服务」会结束当前任务并关闭服务。之后需再次运行 ", el("code", {}, "Start.cmd"), "。"),
        el("p", {class: "hint"}, "停止 NetLab 服务不影响 v2rayN 或 VPS。"))),
      section("历史参考与提醒", el("div", {class: "stack"}, thresholdExplanation(),
        el("p", {}, "到运行详情看有效历史样本和排除依据。出现部分或失败时，先查看具体请求再复测。监测的连续失败提醒默认 3 次，未测和暂停不计为失败。"),
        action("查看历史与报告", "history"))),
      section("档案和参数变体", el("div", {class: "stack"},
        el("p", {}, "打开「完整档案预览」，搜索 IP、端口或带宽。保存前查看字段差异；选「取消编辑」可放弃改动。"),
        el("p", {}, "改变同一台服务器的协议或参数时，复制变体并保留当前 VPS。测试另一台 VPS 时可新建身份或选择已有 VPS，再检查节点、入口和授权。NetLab 只记录声明。"),
        action("查看档案", "profiles"))),
      section("备份、恢复和数据位置", el("div", {class: "stack"},
        el("p", {}, "NetLab 文件夹内的 ", el("code", {}, "data"), " 保存档案与数据库，", el("code", {}, "reports"),
          " 保存离线报告，", el("code", {}, "backups"), " 和 ", el("code", {}, "exports"), " 分别保存私人备份与脱敏导出。"),
        el("p", {}, "设置中可创建私人备份。恢复会写入独立目录以便核对。分享运行结果时，从运行详情选择「脱敏导出」。"),
        action("前往设置", "settings"))),
      section("读懂结果状态", el("div", {class: "stack"}, kv([
        ["未核验", "已记录线路或节点声明，实际身份仍待核实。"],
        ["未知", "暂时无法确认相关设置或观测值，如目标 IP 版本。"],
        ["未测", "本次没有完成该项测量，原因可在证据中查看。"],
        ["部分", "请求收到了部分数据，表中会分别显示实收与部分速率。"],
      ]), el("p", {class: "hint"}, "SOCKS5 和 HTTP CONNECT 各自反映所选入口的应用路径。TUN 开启可能间接改变路由或代理核心状态。")))),
  ];
}

function parseMonitorRange(params, prefix = "") {
  const start = params[prefix + "start_utc"], end = params[prefix + "end_utc"];
  return typeof start === "string" && typeof end === "string" && Date.parse(end) > Date.parse(start) ?
    {start_utc: start, end_utc: end} : undefined;
}

function monitorQuery() {
  const params = new URLSearchParams({anchor: monitorAnchor, minutes: monitorMinutes});
  if (monitorSessionId) params.set("session", monitorSessionId);
  const custom = monitorEventId ? monitorEventZoom : monitorRange;
  if (custom) {
    params.set("start_utc", custom.start_utc);
    params.set("end_utc", custom.end_utc);
  } else if (monitorEventId) params.set("event_id", monitorEventId);
  else if (monitorFull) params.set("full", "1");
  return params;
}

function goMonitor(overrides = {}) {
  const params = {
    anchor: monitorAnchor, minutes: monitorMinutes, session: monitorSessionId || undefined,
    full: monitorFull ? "1" : undefined, event_id: monitorEventId || undefined, ...monitorRange,
    zoom_start_utc: monitorEventZoom?.start_utc, zoom_end_utc: monitorEventZoom?.end_utc, ...overrides,
  };
  navigate("monitor", Object.fromEntries(Object.entries(params).filter(([, value]) => value)), true, false);
}

function monitorModes() {
  return actions(
    button("实时监测", () => goMonitor({anchor: "live", session: "", event_id: "", full: "", start_utc: "", end_utc: "",
      zoom_start_utc: "", zoom_end_utc: ""}), "", {"aria-pressed": String(monitorAnchor === "live")}),
    button("历史回看", () => goMonitor({anchor: "end", session: state.monitor?.selected?.ended_utc ? state.monitor.selected.id : "",
      full: "", event_id: "", start_utc: "", end_utc: "", zoom_start_utc: "", zoom_end_utc: ""}), "",
    {"aria-pressed": String(monitorAnchor === "end")}));
}

async function loadMonitor({refresh = false} = {}) {
  if (!state.monitor_available || stopped) return;
  const request = ++monitorRequest;
  if (refresh && page === "monitor" && monitorAnchor === "end" && state.monitor?.selected?.report_state !== "pending") return;
  const params = monitorQuery();
  try {
    const data = await api(`/api/monitor?${params}`);
    if (request !== monitorRequest) return;
    const changed = JSON.stringify(state.monitor) !== JSON.stringify(data);
    const wasActive = state.monitor_active;
    state.monitor = data;
    state.monitorLoading = false;
    state.monitorError = undefined;
    state.monitor_active = data.current?.status === "running";
    if (data.current?.id !== monitorStopping) monitorStopping = undefined;
    updateTopbar();
    updateRuntime();
    if (state.monitor_active !== wasActive && page === "overview") $("overview-monitor")?.replaceWith(overviewMonitorAction());
    if (page === "monitor" && (!refresh || changed)) {
      const active = document.activeElement;
      const editing = active?.matches("#monitor-session, #monitor-range, #monitor-event");
      if (refresh && editing) return;
      const expanded = refresh ? [...$("view").querySelectorAll("details[open]")].map((item) => item.id) : [];
      const focusedDisclosure = refresh && active?.matches("summary") ? active.parentElement.id : "";
      const focusedButton = refresh && $("view").contains(active) && active?.matches("button, a")
        ? active.textContent.trim() : "";
      render();
      for (const id of expanded) if ($(id)) $(id).open = true;
      if (focusedDisclosure) $(focusedDisclosure)?.querySelector("summary")?.focus({preventScroll: true});
      if (focusedButton) {
        const matching = [...$("view").querySelectorAll("button, a")].find((node) => node.textContent.trim() === focusedButton);
        matching?.focus({preventScroll: true});
      }
    }
  } catch (error) {
    if (page === "monitor" && request === monitorRequest && !refresh) {
      state.monitorLoading = false;
      state.monitorError = error.message;
      render();
    }
  }
}

function monitor() {
  return [
    heading("监测", monitorAnchor === "end" ? "以所选会话的结束时间回看，可以打开完整会话或选段报告。"
      : "按当前时间查看轻量 HTTPS 探针、网卡和本地网关。", monitorModes()),
    !state.monitor_available ?
      section("监测暂未开放", el("p", {class: "empty"},
        "当前服务仅提供即时检测。"),
      button("前往即时检测", () => navigate("quick"), "link")) : monitorAvailable(),
  ];
}

function monitorConfiguration(prefix, saved, fixedSeconds, useAutomaticBudget) {
  const defaults = state.monitor?.defaults || {};
  const limit = defaults.bytes_per_probe || 16385;
  const boostInterval = defaults.boost_interval || 5;
  const boostWindow = defaults.boost_window || 60;
  const cooldown = defaults.boost_cooldown || 120;
  const maxReserve = defaults.max_reserve || Math.ceil(boostWindow / boostInterval) * limit;
  const input = (name, value, min, max, properties = {}) =>
    el("input", {type: "number", id: prefix + "-" + name, required: true, min, max, value, ...properties});
  const duration = input("duration", (fixedSeconds || saved.duration || defaults.duration || 300) / 60,
    1, (defaults.max_duration || 86400) / 60, {readonly: Boolean(fixedSeconds), step: "any"});
  const interval = input("interval", saved.interval || defaults.interval || 30, 30, 300);
  const passive = input("passive", saved.passive_interval || defaults.passive_interval || 3, 2, 5);
  const failures = input("failures", saved.max_failures || defaults.max_failures || 3, 2, 10);
  const reserve = input("reserve", saved.reserve ?? 0, 0, maxReserve);
  const span = () => Math.round(duration.valueAsNumber * 60);
  const estimate = () => Math.ceil(span() / interval.valueAsNumber) * limit;
  const ceiling = () => estimate() + reserve.valueAsNumber;
  const initialBudget = Math.max(reserve.valueAsNumber, Math.min(saved.budget ?? ceiling(), ceiling()));
  const budget = input("budget", initialBudget, reserve.valueAsNumber, ceiling());
  const automatic = el("input", {type: "checkbox", id: prefix + "-auto-budget", checked: saved.budget == null});
  const boost = el("input", {type: "checkbox", id: prefix + "-boost", checked: saved.boost});
  const planned = el("div", {role: "status"});
  const boostWarning = el("p", {class: "notice", hidden: true}, "自动加密已开启。异常预留为 0 时只记录异常事件，无法加密采样。");
  let followEstimate = saved.budget == null;
  let priorBudget = initialBudget;
  const update = () => {
    const base = estimate(), extra = reserve.valueAsNumber;
    const total = base + extra;
    const valid = hasNumber(total) && total >= 0;
    const automaticBudget = useAutomaticBudget && automatic.checked;
    budget.disabled = automaticBudget;
    if (valid) {
      budget.min = extra;
      budget.max = total;
      if (automaticBudget || !useAutomaticBudget && followEstimate) budget.value = total;
    }
    const confirmed = automaticBudget ? total : budget.valueAsNumber;
    planned.replaceChildren(valid ? meta([
      ["常规估算", measure(base, "B")], ["异常预留", measure(extra, "B")],
      ["会话总预算", measure(confirmed, "B")], ["可用于常规探针", measure(Math.max(0, confirmed - extra), "B")],
    ]) : el("p", {class: "hint"}, "请填写时长、采样间隔和预留以查看估算。"));
    boostWarning.hidden = !(boost.checked && extra === 0);
  };
  budget.addEventListener("input", () => { followEstimate = false; update(); });
  for (const control of [duration, interval, reserve]) control.addEventListener("input", update);
  boost.addEventListener("change", update);
  automatic.addEventListener("change", () => {
    if (automatic.checked) priorBudget = budget.valueAsNumber;
    else if (hasNumber(priorBudget)) budget.value = priorBudget;
    update();
  });
  update();
  return {
    inputs: [duration, interval, passive, failures, reserve, budget],
    read: () => ({duration: span(), interval: interval.valueAsNumber, passive_interval: passive.valueAsNumber,
      max_failures: failures.valueAsNumber, budget: budget.disabled ? null : budget.valueAsNumber,
      boost: boost.checked, reserve: reserve.valueAsNumber}),
    content: el("div", {class: "stack"},
      el("div", {class: "fields inline"}, field("时长（分钟）", duration), field("HTTPS 间隔（秒）", interval),
        field("网卡采样间隔（秒）", passive), field("连续失败提醒次数", failures, "未测和暂停不计入失败。"),
        field("异常采样预留（B）", reserve, "额度包含在会话总预算中。"),
        field("应用载荷总预算（B）", budget, "总预算和预留均为 0 时仅观测网卡。")),
      useAutomaticBudget && el("label", {for: automatic.id}, automatic, "按时长和间隔自动估算总预算"),
      el("label", {for: boost.id}, boost, "连续失败时自动开始短时加密采样"),
      actions(button("预留一次加密窗口", () => { reserve.value = maxReserve; update(); }, "link")),
      boostWarning,
      el("p", {class: "hint"}, `常规探针每次以 16 KiB 为目标。短时加密采样每 ${boostInterval} 秒一次，最长 ${boostWindow} 秒，冷却 ${cooldown} 秒。未预留、预算不足或正在冷却时会记录跳过原因。主动预算用完后继续采集网卡。`),
      planned),
  };
}

function monitorDialog(seconds) {
  const snapshot = activeCondition();
  if (!availableCondition(snapshot)) { openConditionEditor(); return; }
  const conditions = conditionPayload(snapshot);
  const controls = monitorConfiguration("monitor", state.preferences?.monitor || {}, seconds, false);
  const dialog = modal(seconds ? `观察 ${seconds / 60} 分钟` : "持续监测", el("div", {class: "stack"},
    meta(conditionFields(snapshot).concat([["条件范围", snapshot === temporaryCondition ? "临时对照条件" : "当前常用条件"],
      ["主动探针目标", "Cloudflare HTTPS"]])),
    controls.content,
    el("p", {class: "hint"}, "请确认代理客户端与上方线路和 TUN 一致。若需调整检测条件，可取消并回到顶部修改。关掉标签页后，监测继续到设定时限或手动停止。")),
  "确认启动", async () => {
    if (!controls.inputs.every((control) => control.reportValidity())) return;
    try {
      await api("/api/monitor/start", {...controls.read(), ...conditions, confirmed: true});
    } catch (error) {
      if (error.status === 409 || error.status === 400) await syncState(false).catch(() => {});
      throw error;
    }
    monitorSessionId = "";
    monitorEventId = "";
    monitorMinutes = "60";
    monitorAnchor = "live";
    monitorFull = false;
    monitorRange = monitorEventZoom = undefined;
    monitorRawPages = {};
    monitorRawEpoch++;
    window.history.replaceState(null, "", "?view=monitor");
    dialog.close();
    await loadMonitor();
    showNotice("监测已启动。");
  });
}

function markMonitor() {
  const boost = el("input", {type: "checkbox", id: "manual-monitor-boost"});
  const dialog = modal("标记此刻网络异常", el("div", {class: "stack"},
    el("p", {}, "记下现在的时间，稍后可以查看前后两分钟的网卡、网关和 HTTPS 响应。"),
    el("label", {for: boost.id}, boost, "同时请求短时加密采样"),
    el("p", {class: "hint"}, "标记本身不发请求。加密采样只用会话预留并受冷却限制，不会启动 4 MB 快测。")),
  "保存异常标记", async () => {
    await api("/api/monitor/mark", {boost: boost.checked});
    dialog.close();
    await loadMonitor();
    showNotice(boost.checked ? "已保存异常标记。可在监测事件中查看加密采样结果。" : "已保存异常标记。");
  });
}

function monitorFilters(data) {
  const available = new Map((data.sessions || []).filter((session) => pathId(session.id) && session.ended_utc)
    .map((session) => [session.id, `${eventDate(session.ended_utc)}（${text(session.settings?.name)}）`]));
  if (monitorSessionId && data.selected && !available.has(monitorSessionId)) {
    available.set(monitorSessionId, `${eventDate(data.selected.started_utc)}（${text(data.selected.settings?.name)}）`);
  }
  const anchored = monitorAnchor === "end";
  const sessionInput = select("monitor-session", [["", "最近结束的会话"], ...available], monitorSessionId);
  const prefix = anchored ? "结束前" : "近";
  const ranges = [["1", `${prefix} 1 分钟`], ["5", `${prefix} 5 分钟`], ["15", `${prefix} 15 分钟`],
    ["60", `${prefix} 1 小时`], ["240", `${prefix} 4 小时`], ["1440", `${prefix} 24 小时`]];
  if (anchored) ranges.push(["full", "完整会话"]);
  if (monitorRange) ranges.push(["custom", "自选范围"]);
  const range = select("monitor-range", ranges, monitorFull ? "full" : monitorRange ? "custom" : monitorMinutes);
  const eventEntries = (data.event_index || []).filter((event) => pathId(event.event_id))
    .map((event) => [event.event_id, `${eventDate(event.utc)}（${monitorEvent(event.kind)}）`]);
  const eventInput = select("monitor-event", [["", "按上方时间范围浏览"], ...eventEntries], monitorEventId);
  const leaveEvent = () => goMonitor({event_id: "", session: anchored ? monitorSessionId : "",
    zoom_start_utc: "", zoom_end_utc: ""});
  sessionInput.addEventListener("change", () => goMonitor({session: sessionInput.value, event_id: "",
    start_utc: "", end_utc: "", zoom_start_utc: "", zoom_end_utc: ""}));
  range.addEventListener("change", () => goMonitor({minutes: ["full", "custom"].includes(range.value) ? monitorMinutes : range.value,
    full: range.value === "full" ? "1" : "", event_id: "", session: anchored ? monitorSessionId : "",
    start_utc: "", end_utc: "", zoom_start_utc: "", zoom_end_utc: ""}));
  eventInput.addEventListener("change", () => {
    if (eventInput.value) goMonitor({session: data.selected?.id, event_id: eventInput.value, zoom_start_utc: "", zoom_end_utc: ""});
    else leaveEvent();
  });
  return el("div", {class: "fields"}, el("div", {class: "fields inline"},
    anchored && field("监测会话", sessionInput), field("时间范围", range)),
    eventEntries.length > 0 && field("回看异常前后", eventInput, "选择一次事件，查看前后各两分钟。"),
    monitorEventId && actions(button("退出事件回看", leaveEvent)));
}

function monitorStatus(status) {
  const map = {running: "监测中", stopping: "正在停止", stopped: "已停止", complete: "监测完成",
    completed: "监测完成", context_changed: "路径变化，已结束", interrupted: "已中断", failed: "运行失败", budget: "主动预算用完"};
  return badge(status, map[status] || statusNames[status] || text(status));
}

function monitorAvailable() {
  const data = state.monitor;
  if (state.monitorError && !state.monitorLoading) return section("无法读取监测", el("p", {role: "alert"}, state.monitorError));
  if (!data || state.monitorLoading) return section("监测状态", el("p", {class: "empty", role: "status"}, "正在读取监测状态…"));
  const current = data.current;
  const active = ["running", "stopping"].includes(current?.status);
  const selected = data.selected || current;
  const statistics = data.summary || {};
  const startDisabled = !availableCondition() || active || stopped;
  const headerActions = active ?
    actions(button("标记此刻网络异常", markMonitor, "primary", {disabled: current.status !== "running" || Boolean(monitorStopping)}),
      button(monitorStopping ? "正在停止" : "停止监测", () => confirmAction("停止本次监测",
      "确认后，NetLab 将结束采样并保存已取得的记录。你仍可浏览历史或继续快测。", "确认停止", async () => {
      const result = await api("/api/monitor/stop", {confirmed: true});
      if (result.stopping || result.stopped) monitorStopping = current.id;
      await loadMonitor();
      return "已请求停止监测。";
    }, true), "destructive", {disabled: current.status === "stopping" || Boolean(monitorStopping)})) :
    actions(button("观察 1 分钟", () => monitorDialog(60), "primary", {disabled: startDisabled}),
      button("观察 5 分钟", () => monitorDialog(300), "", {disabled: startDisabled}),
      button("持续监测", () => monitorDialog(), "", {disabled: startDisabled}));

  return [
    el("div", {class: "monitor-controls"},
      section("监测状态", el("div", {class: "stack"},
        current ? meta([["状态", monitorStatus(monitorStopping ? "stopping" : current.status)],
          ["线路", current.settings?.name], ["实际检测方式", actualIngress(current)],
          ["本次接入网络", current.environment?.network_name], ["本次 TUN 声明", tun(current.environment)]]) :
          el("p", {class: "hint"}, availableCondition() ? "当前没有监测任务。" : "请从顶部确认检测条件后启动监测。"),
        headerActions), button("查看顶部检测条件", () => openConditionEditor(), "link")),
      section(monitorAnchor === "end" ? "历史回看范围" : "实时查看范围", monitorFilters(data))),
    selected ? monitorDetails(data, selected, statistics) : section("所选时间窗质量",
      el("p", {class: "empty"}, monitorAnchor === "end" ? "暂无已结束的监测会话。" : "当前没有监测任务，所选时间窗没有样本。")),
  ];
}

function monitorReportActions(session, data, {compact = false} = {}) {
  const id = pathId(session?.id);
  if (!id) return null;
  const prefix = `/api/monitor/${id}/report`;
  const full = allowedLink(session.report_url || data?.report_url, prefix);
  const selection = allowedLink(session.window_report_url || data?.window_report_url, prefix);
  const download = allowedLink(session.window_download_url || data?.window_download_url, prefix);
  const reportState = session.report_state?.status || session.report_state;
  const create = async () => {
    const result = await api(prefix, {});
    if (compact) await loadHistory(historyResults?.offset || 0);
    else await loadMonitor();
    const ready = result.report_state === "ready";
    showNotice(ready ? "完整会话报告已生成。" : "报告暂未写入。采样记录已保存，可重试生成。", !ready);
  };
  const label = reportState === "failed" ? "重试生成完整会话报告" : "生成完整会话报告";
  return actions(session.status === "running" ? null : full ? link("打开完整会话报告", full, true)
    : reportState === "pending" || reportState === "generating" ? el("span", {class: "hint"}, "完整报告正在生成")
      : button(label, create, "link"),
    !compact && selection && link("打开选段报告", selection, true),
    !compact && download && link("下载选段报告", download));
}

function monitorQualityEvidence(stats, options = {}) {
  const elapsed = (metric) => measure(metric, "ms");
  const latestTtfb = stats.latest_ttfb_ms ?? stats.ttfb_latest_ms;
  const latestTotal = stats.latest_total_ms ?? stats.total_latest_ms;
  return el("div", {class: "stack"},
    meta([["最近探针", eventDate(stats.last_probe_utc)], ["有效请求", num(stats.active_attempts, "未记录")],
      ["请求失败", num(stats.active_failed, "未记录")], ["最长连续失败", num(stats.longest_failure_streak, "未记录")],
      ["有效网卡窗口", num(stats.valid_windows, "未记录")], ["网卡缺测窗口", num(stats.passive_gaps, "未记录")],
      ["HTTPS 缺测", num(stats.active_missing, "未记录")], ["HTTPS 暂停", num(stats.active_paused, "未记录")]]),
    options.compact ? null : table(["响应指标", "最近", "最短", "中位数", "最慢", "P95"], [
      ["首字节", elapsed(latestTtfb), elapsed(stats.best_ttfb_ms ?? stats.ttfb_min_ms), elapsed(stats.ttfb_median_ms),
        elapsed(stats.slowest_ttfb_ms ?? stats.ttfb_max_ms), elapsed(stats.ttfb_p95_ms)],
      ["请求总耗时", elapsed(latestTotal), elapsed(stats.best_total_ms ?? stats.total_min_ms), elapsed(stats.total_median_ms),
        elapsed(stats.slowest_total_ms ?? stats.total_max_ms), elapsed(stats.total_p95_ms)],
    ]),
    options.compact ? null : el("p", {class: "hint"}, "P95 表示约 95% 的有效观测不高于这个数值。样本不足时显示未测。"),
    meta([["最近网关 RTT", elapsed(stats.rtt_latest_ms)], ["网卡最近接收", measure(stats.rx_latest_mbps, "Mbps")],
      ["网卡最近发送", measure(stats.tx_latest_mbps, "Mbps")], ["网卡接收峰值", measure(stats.rx_peak_mbps, "Mbps")],
      ["网卡发送峰值", measure(stats.tx_peak_mbps, "Mbps")]]));
}

function monitorReference(reference, stats, stoppedProbes) {
  const recorded = reference?.count ?? reference?.sample_count;
  const available = hasNumber(recorded) && recorded > 0 && hasNumber(reference?.ttfb_median_ms ?? reference?.median_ms);
  const reasons = {no_history: "尚无可比历史", insufficient_samples: "相同条件的历史样本不足",
    conditions_unknown: "接入条件不完整，尚无可比历史", conditions_differ: "历史条件不同",
    not_available: "尚无可比历史"};
  const label = stoppedProbes ? "只记录网卡流量，已停止主动测试"
    : !stats.active_attempts ? "所选时段暂无有效 HTTPS 请求"
      : stats.active_failed > 0 ? "本时间窗观察到 HTTPS 请求失败"
        : available ? "可达，本时间窗未见 HTTPS 请求失败" : "可达，暂未观察到探针失败，尚无可比历史";
  return el("div", {class: "stack"}, el("p", {}, badge(stoppedProbes || stats.active_failed > 0 ? "partial" : "unavailable", label)),
    available && meta([["可比历史样本", num(recorded)], ["历史首字节中位数", measure(reference.ttfb_median_ms ?? reference.median_ms, "ms")]]),
    el("p", {class: "hint"}, text(reference?.reason_label || reasons[reference?.reason] || reference?.reason ||
      (available ? "参考相同线路配置、入口、接入网络、TUN、目标及相近时段。" : "参考样本不足时仅显示观测。"),
    "尚无可比历史")),
    el("p", {class: "hint"}, "HTTPS 请求失败率只反映固定探针，业务丢包与线路容量未测。"));
}

function monitorCohorts(stats) {
  const cohorts = stats.cohorts;
  const groups = [
    ["低流量时", cohorts?.low, "接收或发送的较大值 ≤ 0.1 Mbps"],
    ["较高流量时", cohorts?.high, "接收或发送的较大值 ≥ 1 Mbps"],
    ["未分组", cohorts?.ungrouped, "流量介于两组之间，或缺少可匹配的网卡窗口"],
  ];
  const needed = cohorts?.minimum_samples || 3;
  return el("details", {id: "monitor-comparison"}, el("summary", {}, "低流量时与较高流量时的网页响应"),
    cohorts ? table(["观察分组", "依据", "成功请求", "首字节中位数", "还需成功样本"], groups.map(([label, group, basis], index) => {
      const count = group?.count ?? group?.successes ?? (hasNumber(group) ? group : undefined);
      return [label, basis, num(count, "未记录"),
        measure(group?.ttfb_median_ms ?? group?.median_ms, "ms"), index < 2 && hasNumber(count) ? num(Math.max(0, needed - count)) : "—"];
    })) : el("p", {class: "hint"}, "当前没有可比较的分组统计。"),
    el("p", {class: "hint"}, "分组使用请求时最近的物理网卡窗口。这是本机流量与响应的同时观察。"));
}

function monitorRecent(data) {
  const rows = [["5", "5 分钟"], ["15", "15 分钟"]].map(([duration, label]) => {
    const stats = data.recent?.[duration] || {};
    return [`${monitorAnchor === "end" ? "结束前" : "最近"} ${label}`, num(stats.active_attempts, "未记录"),
      num(stats.active_failed, "未记录"), measure(stats.ttfb_median_ms, "ms"),
      measure(stats.total_median_ms, "ms"), num(stats.valid_windows, "未记录")];
  });
  return el("details", {id: "monitor-recent"}, el("summary", {}, "5 分钟和 15 分钟质量"),
    table(["范围", "有效请求", "失败", "首字节中位数", "总耗时中位数", "有效网卡窗口"], rows));
}

function monitorDetails(data, selected, stats) {
  const points = data.points || [];
  const events = data.events || [];
  const scope = data.window || {};
  const quality = data.window_summary || {};
  const stoppedProbes = selected.id === data.current?.id && data.activity === "passive_only";
  const used = selected.used ?? stats.used;
  const title = monitorEventId ? "异常前后时间窗" : "所选时间窗质量";
  return el("div", {class: "stack"},
    section(title, el("div", {class: "stack"},
      meta([["开始时间", eventDate(scope.start_utc)], ["结束时间", eventDate(scope.end_utc)],
        ["范围", monitorEventId ? "事件附近" : monitorAnchor === "end" ? "以会话结束为准" : "以当前时间为准"]]),
      scope.cleaned && el("p", {class: "empty"}, "这段原始样本已清理。整次会话统计和已保存事件仍可查看。"),
      !scope.cleaned && !points.length && el("p", {class: "empty"}, "所选时间窗没有样本。"),
      scope.aggregated && el("p", {class: "hint"},
        `统计使用所选范围的 ${num(scope.raw_count)} 个原始点。图表汇总间隔为 ${measure(scope.bucket_seconds, "秒")}，可展开下方样本复核。`),
      monitorReference(data.reference, quality, stoppedProbes), monitorQualityEvidence(quality),
      monitorCohorts(quality)), monitorReportActions(selected, data)),
    section("网卡与响应时间轴", monitorChartPanel(data)),
    section("逐项样本", el("div", {class: "stack"}, monitorRawSamples(data, "passive"), monitorRawSamples(data, "active"))),
    section("监测事件", events.length ? table(["本地时间", "事件", "失败阶段", "记录", "操作"], events.slice().reverse().map((event) => [
      eventDate(event.utc), monitorEvent(event.kind), text(event.failure_stage_label, "—"), text(event.detail, "未记录"),
      pathId(event.event_id) && event.event_id !== monitorEventId && (data.event_index || []).some((item) => item.event_id === event.event_id)
        ? button("回看前后", () => goMonitor({session: selected.id, event_id: event.event_id,
          zoom_start_utc: "", zoom_end_utc: ""}), "link") : "—",
    ])) : el("p", {class: "empty"}, "所选时段暂无记录。")),
    section("整次会话统计", el("div", {class: "stack"},
      meta([["开始时间", eventDate(selected.started_utc)], ["结束时间", selected.ended_utc ? eventDate(selected.ended_utc) : "进行中"],
        ["本次线路", selected.settings?.name], ["协议", protocol(selected.settings)], ["实际检测方式", actualIngress(selected)],
        ["本次接入网络", selected.environment?.network_name], ["本次 TUN 声明", tun(selected.environment)],
        ["状态", monitorStatus(selected.status)]]),
      el("div", {class: "metrics"},
        metric("网卡累计接收", (stats.rx_bytes ?? NaN) / 1000000, "MB", "物理接口有效窗口"),
        metric("网卡累计发送", (stats.tx_bytes ?? NaN) / 1000000, "MB", "物理接口有效窗口"),
        metric("会话 HTTPS 探针成功", stats.active_ok, "次", `尝试 ${num(stats.active_attempts, "未记录")} 次`),
        metric("HTTPS 失败率", stats.active_failure_pct, "%", "范围为整次会话")),
      monitorQualityEvidence(stats, {compact: true}), monitorRecent(data),
      selected.report_path && el("p", {class: "hint"}, "便携目录中的完整报告：", text(selected.report_path)),
      el("details", {id: "monitor-budget-detail"}, el("summary", {}, "采样间隔与预算"),
        kv([["预计常规探针应用载荷", measure(selected.base_estimate, "B")], ["常规 HTTPS 间隔", measure(selected.interval, "秒")],
          ["单次目标载荷", "16 KiB"], ["网卡采样间隔", measure(selected.passive_interval, "秒")],
          ["会话预算", measure(selected.budget, "B")], ["实际探针载荷", measure(used, "B")],
          ["常规探针实收", measure(stats.base_used, "B")], ["异常采样实收", measure(stats.boost_used, "B")],
          ["异常预留", measure(selected.reserve, "B")], ["自动加密", selected.boost === true ? "开启" : "关闭"],
          ["无法确认用量的预扣", measure(stats.unobserved_reserved_bytes, "B", "未记录")]]),
        selected.boost && selected.reserve === 0 && el("p", {class: "hint"}, "未预留异常预算，本次无法进行加密采样。")))));
}

function monitorChartPanel(data) {
  if (!monitorChartHost) monitorChartHost = el("div", {class: "monitor-chart-host"});
  window.requestAnimationFrame(() => {
    if (!monitorChartHost.isConnected || state.monitor !== data) return;
    if (monitorChartController) monitorChartController.update(data);
    else if (window.NetLabMonitorCharts) monitorChartController = window.NetLabMonitorCharts.mount(monitorChartHost, data, {
      onRange: (range) => {
        if (monitorEventId) goMonitor({zoom_start_utc: range?.start_utc || "", zoom_end_utc: range?.end_utc || ""});
        else goMonitor({start_utc: range?.start_utc || "", end_utc: range?.end_utc || ""});
      },
    });
    else monitorChartHost.replaceChildren(el("p", {class: "empty"}, "图表暂不可用，可展开逐项样本查看数值。"));
  });
  return monitorChartHost;
}

function monitorRawSamples(data, kind) {
  const saved = monitorRawPages[kind];
  const details = el("details", {id: kind === "passive" ? "passive-samples" : "active-samples", class: "monitor-raw"},
    el("summary", {}, kind === "passive" ? "网卡样本" : "主动样本"));
  const body = el("div", {class: "stack"});
  const fill = (pageData) => {
    if (!pageData) {
      body.replaceChildren(el("p", {class: "hint"}, "展开后读取此时间窗的原始样本。"));
      return;
    }
    if (pageData.error) { body.replaceChildren(el("p", {role: "alert"}, pageData.error)); return; }
    if (pageData.loading) { body.replaceChildren(el("p", {role: "status"}, "正在读取原始样本…")); return; }
    const points = pageData.points || [];
    body.replaceChildren(
      meta([["样本开始", eventDate(pageData.window?.start_utc)], ["样本结束", eventDate(pageData.window?.end_utc)],
        ["该范围原始样本数", num(pageData.total, "未记录")]]),
      monitorSamples(points),
      actions(button("上一页样本", () => read(Math.max(0, pageData.offset - (pageData.limit || points.length)), pageData.window),
        "", {disabled: !pageData.offset}),
        button("下一页样本", () => read(pageData.offset + (pageData.limit || points.length), pageData.window),
          "", {disabled: !pageData.more}),
        button("刷新此样本表", () => read(0, data.window), "link")));
  };
  const read = async (offset, range) => {
    const epoch = monitorRawEpoch;
    const params = monitorQuery();
    if (pathId(data.selected?.id)) params.set("session", data.selected.id);
    if (range?.start_utc && range?.end_utc && range.end_utc > range.start_utc) {
      params.set("start_utc", range.start_utc); params.set("end_utc", range.end_utc);
      params.delete("event_id"); params.delete("full");
    }
    params.set("kind", kind);
    params.set("offset", offset);
    monitorRawPages[kind] = {loading: true};
    fill(monitorRawPages[kind]);
    let result;
    try { result = await api(`/api/monitor/samples?${params}`); }
    catch (error) { result = {error: error.message}; }
    if (epoch !== monitorRawEpoch) return;
    monitorRawPages[kind] = result;
    if (details.isConnected) fill(result);
    else if (page === "monitor") render();
  };
  fill(saved);
  details.addEventListener("toggle", () => {
    if (details.open && !monitorRawPages[kind] && details.isConnected) read(0, data.window);
  });
  details.append(body);
  return details;
}

function monitorEvent(kind) {
  const labels = {start: "开始", started: "开始", stop: "停止", stopped: "停止", interrupted: "中断",
    end: "结束", context_changed: "线路或环境改变", quick_pause: "快测暂停主动探针",
    manual_mark: "手动标记异常", failure: "连续失败", probe_failure: "单次探针失败", recovery: "探针恢复", recovered: "探针恢复",
    boost_start: "开始短时加密采样", boost_end: "结束短时加密采样", boost_skipped: "跳过短时加密采样",
    slow: "连续响应偏慢", slow_response: "连续响应偏慢", slow_recovery: "响应恢复到参考范围",
    pause: "探针暂停", resumed: "采样恢复", environment: "环境变化", gap: "采样缺失",
    budget: "达到主动预算", cooldown: "异常冷却"};
  return labels[kind] || text(kind, "未知");
}

function monitorSamples(points) {
  const sample = [...points].sort((left, right) => Date.parse(right.utc) - Date.parse(left.utc));
  if (!sample.length) return el("p", {class: "empty"}, "所选时段暂无样本。");
  if (sample[0].kind === "active") {
    return el("div", {class: "stack"},
      table(["本地时间", "入口", "采样", "HTTPS 状态", "失败阶段", "HTTPS 首字节", "HTTPS 总耗时", "网关结果", "网关 RTT", "应用载荷", "说明"], sample.map((point) =>
        [eventDate(point.utc), actualIngress(point), point.cadence === "boost" ? "加密" : "常规",
          badge(point.status), text(point.failure_stage_label, "—"), measure(point.ttfb_ms, "ms"),
          measure(point.total_ms, "ms"), text(point.gateway_result_label || statusNames[point.gateway_status], "未记录"),
          measure(point.rtt_ms, "ms"), measure(point.actual_bytes, "B"), probeReason(point.reason)]), [5, 6, 8, 9]),
      sample.filter((point) => point.gateway_selection || point.stages?.length).map((point) =>
        el("details", {id: `gateway-${point.utc}`}, el("summary", {}, `${eventDate(point.utc)} 的探针证据`),
          kv([["网关结果", text(point.gateway_result_label || statusNames[point.gateway_status], "未记录")],
            ["应答或错误码", text(point.gateway_code, "未记录")]]),
          stageTable(point.stages), gatewayEvidence(point.gateway_selection))));
  }
  return el("div", {class: "stack"}, table(["本地时间", "状态", "报表接口", "接收", "发送", "说明"], sample.map((point) =>
    [date(point.utc), badge(point.status), text(point.interface_name, "未记录"),
      measure(point.rx_mbps, "Mbps"), measure(point.tx_mbps, "Mbps"), text(point.reason, "—")]), [3, 4]),
  sample.filter((point) => point.interfaces?.length).map((point) => el("details", {},
    el("summary", {}, `${date(point.utc)} 的接口计数`),
    table(["网卡", "类型", "接收 B", "发送 B", "原因"], point.interfaces.map((row) =>
      [text(row.name), interfaceLabels[row.scope] || text(row.scope),
        num(row.rx), num(row.tx), text(row.reason, "—")]), [2, 3]))));
}

async function sendActivity(visible = document.visibilityState === "visible", keepalive = false) {
  if (stopped || !csrf) return;
  try {
    const data = await api("/api/activity", {tab_id: managementTab, visible}, "POST", {keepalive});
    if (stopped) return;
    if (data.runtime) state.runtime = data.runtime;
    if (state.runtime?.status === "stopping") {
      observeShutdown(state.runtime);
      return;
    }
    $("service-status").textContent = "本机服务已连接";
    updateRuntime();
  } catch (error) {
    if (!visible || stopped || error.status === 404) return;
    if (error.status === 409) {
      const data = await api("/api/shutdown").catch(() => null);
      if (data?.runtime?.status === "stopping") observeShutdown(data.runtime);
      return;
    }
    $("service-status").textContent = "本机服务未连接";
    showNotice(error.message, true);
  }
}

async function connect() {
  const fragment = new URLSearchParams(location.hash.slice(1));
  const key = fragment.get("key");
  if (fragment.has("key")) window.history.replaceState(null, "", location.pathname + location.search);
  try {
    csrf = sessionStorage.getItem("netlab-csrf") || undefined;
    const session = key ? await api("/api/session", {key}) : await api("/api/session");
    if (!session.csrf) throw new Error("无法建立本机会话。请从 Start.cmd 重新打开管理页。");
    csrf = session.csrf;
    sessionStorage.setItem("netlab-csrf", csrf);
    restoreTemporaryCondition();
    await syncState(false);
    $("service-status").textContent = "本机服务已连接";
    goFromUrl(false);
    await sendActivity();
    activityPoller = window.setInterval(() => { if (document.visibilityState === "visible") sendActivity(); }, 15000);
    poller = window.setInterval(() => {
      if (document.visibilityState === "visible") pollJob();
    }, 1000);
    if (state.monitor_available) {
      if (page !== "monitor") loadMonitor({refresh: true});
      monitorPoller = window.setInterval(() => {
        if (document.visibilityState === "visible" && (page === "monitor" || state.monitor_active)) loadMonitor({refresh: true});
      }, 4000);
    }
  } catch (error) {
    $("service-status").textContent = "本机服务未连接";
    $("view").replaceChildren(heading("连接 NetLab"), section("需要本机会话", el("p", {role: "alert"}, error.message)));
  }
}

for (const anchor of document.querySelectorAll("[data-view]")) {
  anchor.addEventListener("click", (event) => {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    if (!csrf || stopped) return;
    showNotice();
    navigate(anchor.dataset.view);
  });
}
window.addEventListener("popstate", () => { if (csrf && !stopped) goFromUrl(true); });
document.addEventListener("visibilitychange", () => {
  if (!csrf || stopped) return;
  const visible = document.visibilityState === "visible";
  sendActivity(visible, !visible);
  if (!visible) return;
  pollJob();
  if (state.monitor_available) loadMonitor({refresh: true});
});
window.addEventListener("pagehide", () => sendActivity(false, true));
$("switch-line").addEventListener("click", () => {
  if ($("conditions-editor").hidden) openConditionEditor();
  else closeConditionEditor();
});
$("restore-condition").addEventListener("click", () => restoreCommonCondition().catch((error) => showNotice(error.message, true)));
$("quick-start").addEventListener("click", () => Promise.resolve(startCurrentQuick()).catch((error) => showNotice(error.message, true)));
$("dialog-close").addEventListener("click", () => $("dialog").close());
$("dialog").addEventListener("close", () => {
  if ($("dialog").open) return;
  $("dialog-body").replaceChildren();
  $("dialog-actions").replaceChildren();
  $("dialog-error").hidden = true;
  if (stopped) $("main").focus();
  else if (modalReturn?.isConnected) modalReturn.focus();
  modalReturn = undefined;
});
connect();
