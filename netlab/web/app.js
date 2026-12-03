"use strict";

const $ = (id) => document.getElementById(id);
const titles = {
  overview: "概览", quick: "即时检测", monitor: "监测",
  profiles: "档案", history: "历史与报告", settings: "设置",
};
const statusNames = {
  complete: "检测完成", partial: "部分完成", failed: "失败", cancelled: "已取消",
  interrupted: "已中断", paused: "主动探针暂停", running: "检测中", cancelling: "正在取消", queued: "等待开始",
  ok: "成功", ready: "就绪", timeout: "超时", not_measured: "未测", unavailable: "不可用",
  budget_limit: "达到预算上限", budget_exhausted: "预算已用完", timeout_partial: "超时（有部分数据）",
  socks_unavailable: "本地代理不可达", socks_handshake_failed: "SOCKS5 握手失败",
  tls_verify_failed: "证书校验失败", invalid_response: "响应无效",
};
const protocols = {hysteria2: "Hysteria 2（HY2）", vless: "VLESS", anytls: "AnyTLS", other: "其他／未知"};
const tunLabels = {on: "开启", off: "关闭", unknown: "未知"};
const proxyLabels = {mixed: "Mixed", socks5: "SOCKS5", http: "HTTP", unknown: "未知"};
const sampleNames = {
  exit_trace: "出口观察", https_small: "HTTPS 小请求 · 16 KiB",
  https_small_32k: "HTTPS 小请求 · 32 KiB", https_download: "限量下载 · 4 MB",
  gateway_icmp: "本地网关 ICMP", socks_port: "本地代理端口", entry_icmp: "入口网关 ICMP",
  entry_tcp: "入口 TCP",
};
const groupOrder = ["基本线路", "本地连接", "VPS 设备", "节点与协议参数", "入口探测授权", "VPS 套餐", "备注"];
const temporaryFields = new Set(["hy2_up_mbps", "hy2_down_mbps", "hy2_congestion", "transport_tag", "variant_note"]);
const dateStyle = new Intl.DateTimeFormat("zh-CN", {month: "short", day: "numeric", hour: "2-digit", minute: "2-digit"});
const shortDateStyle = new Intl.DateTimeFormat("zh-CN", {month: "numeric", day: "numeric"});
const numberStyle = new Intl.NumberFormat("zh-CN", {maximumFractionDigits: 2});
const recordId = /^[a-f0-9]{32}$/;
let csrf;
let state = {};
let page = "overview";
let historyQuery = {};
let historyResults;
let historyEpoch = 0;
let selectedProfileId;
let profileEdit;
let profileQuery = "";
let fieldQuery = "";
let viewedRun;
let quickRun;
let poller;
let busy = false;
let stopped = false;
let polling = false;
let modalReturn;
let monitorPoller;
let monitorRequest = 0;
let monitorSessionId = "";
let monitorMinutes = "60";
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
  const kind = ["complete", "ok", "ready"].includes(status) ? "good"
    : ["failed", "socks_unavailable", "socks_handshake_failed", "tls_verify_failed"].includes(status) ? "danger"
      : ["partial", "running", "cancelling", "timeout", "cancelled", "interrupted"].includes(status) ? "warn" : "";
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

function field(label, input, hint) {
  const id = input.id;
  if (hint && id) input.setAttribute("aria-describedby", id + "-hint");
  return el("div", {class: "field"}, el("label", {for: id}, label), input,
    hint && el("small", {class: "hint", id: id ? id + "-hint" : undefined}, hint));
}

function select(id, options, value) {
  const input = el("select", {id, name: id});
  for (const [key, label] of Object.entries(options)) input.add(el("option", {value: key}, label));
  input.value = value in options ? value : Object.keys(options)[0];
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

function table(headers, rows, numeric = [], className = "") {
  return el("div", {class: "table-scroll"},
    el("table", {class: className},
      el("thead", {}, el("tr", {}, headers.map((entry, index) =>
        el("th", {scope: "col", class: numeric.includes(index) ? "numeric" : ""}, entry)))),
      el("tbody", {}, rows.map((row) => el("tr", {}, row.map((entry, index) =>
        el("td", {class: numeric.includes(index) ? "numeric" : ""}, entry instanceof Node ? entry : text(entry))))))));
}

async function api(path, data, method = data === undefined ? "GET" : "POST") {
  const headers = {Accept: "application/json"};
  if (csrf) headers["X-NetLab-CSRF"] = csrf;
  if (method === "POST") headers["Content-Type"] = "application/json";
  const result = await fetch(path, {
    method, headers, credentials: "same-origin", cache: "no-store", redirect: "error",
    body: method === "POST" ? JSON.stringify(data || {}) : undefined,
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
function monitorLabel() {
  if (!state.monitor_available) return "监测暂未开放";
  if (monitorStopping) return "监测正在停止";
  if (state.monitor_active || state.monitor?.current?.status === "running") return "监测进行中";
  return "监测未运行";
}

function updateTopbar() {
  const current = currentProfile();
  const config = current?.settings || {};
  const environment = state.environment || {};
  $("context").replaceChildren(...[
    el("span", {class: "context-label"}, "当前线路"),
    el("span", {class: "line-name"}, text(config.name, "未选择")),
    current && el("span", {class: "context-part"}, protocol(config)),
    current && el("span", {class: "context-part mono"}, proxy(config)),
    el("span", {class: "context-part"}, `TUN ${tun(environment)} / ${text(environment.network_name)}`),
    el("span", {class: "context-part"}, monitorLabel()),
  ].filter(Boolean));
  $("quick-start").disabled = busy || stopped || !current || jobRunning();
  $("switch-line").disabled = stopped || !(state.profiles || []).some((item) => item.active);
  $("sample-label").hidden = !state.synthetic;
}

function render() {
  for (const anchor of document.querySelectorAll("nav a[data-view]")) {
    if (anchor.dataset.view === page) anchor.setAttribute("aria-current", "page");
    else anchor.removeAttribute("aria-current");
  }
  document.title = `${titles[page]} · NetLab`;
  updateTopbar();
  const renderer = {overview, quick, monitor, profiles, history: historyPage, settings}[page];
  $("view").replaceChildren(...renderer().flat(Infinity).filter(Boolean));
}

function navigate(view, params = {}, push = true, focus = true) {
  if (!(view in titles)) view = "overview";
  if (view !== "profiles") profileEdit = undefined;
  if (view !== "history") viewedRun = undefined;
  page = view;
  if (push) {
    const query = new URLSearchParams({view, ...params});
    window.history.pushState(null, "", `?${query}`);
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
  if (view === "monitor" && state.monitor_available) loadMonitor();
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
    el("div", {class: "metric-detail"}, description || " "));
}

function sampleOf(run, key) {
  return (run?.samples || []).find((sample) => sample.target === key) || {};
}

function summaryOf(run) {
  return run?.summary || {};
}

function sampleFacts(run) {
  const summary = summaryOf(run);
  const download = run?.download || sampleOf(run, "https_download");
  const current = sampleOf(run, "gateway_icmp");
  return {
    https_ok: run?.samples?.length ? run.samples.filter((item) =>
      ["exit_trace", "https_small", "https_small_32k", "https_download"].includes(item.target) && item.status === "ok").length : null,
    https_total: run?.samples?.length ? 4 : null,
    download_mbps: download.mbps,
    download_ttfb_ms: millis(download.ttfb_s),
    gateway_ms: current.rtt_ms,
    ...summary.facts,
  };
}

function resultCard(run) {
  if (!run) return section("最近一次快测", el("p", {class: "empty"}, "暂无运行记录。选择线路后即可启动快测。"));
  const facts = sampleFacts(run);
  const summary = summaryOf(run);
  const config = run.settings || {};
  const reference = run.reference || run.details?.diagnostic || {};
  const runId = pathId(run.id);
  const median = reference.historical?.median_mbps ?? reference.median;
  const referenceCount = reference.historical?.count ?? reference.sample_count;
  const change = hasNumber(reference.retention_percent) ? reference.retention_percent - 100 : reference.change_pct;
  const downloadInfo = hasNumber(change) ? `历史参考变化 ${change > 0 ? "+" : ""}${num(change)}%`
    : hasNumber(median) ? `历史中位数 ${num(median)} Mbps` : "Cloudflare · 4 MB 目标";
  return el("section", {class: "card result"},
    el("div", {class: "card-header"},
      el("div", {}, el("h2", {}, "最近一次快测", badge(run.status)),
        el("div", {class: "result-meta"}, date(run.start_utc), "·", text(config.name), "·", protocol(config))),
      runId && button("查看结果", () => navigate("history", {run: runId}))),
    el("div", {class: "metrics"},
      metric("应用下载速率", facts.download_mbps, "Mbps", downloadInfo),
      metric("下载首字节响应", facts.download_ttfb_ms, "ms", "4 MB 下载请求"),
      metric("本地网关响应", facts.gateway_ms, "ms", "单次 ICMP"),
      metric("HTTPS 成功", facts.https_ok, hasNumber(facts.https_total) ? `/ ${facts.https_total}` : "", "出口、两次小请求、下载")),
    el("div", {class: "result-conclusion"},
      el("p", {}, summary.verdict || summary.headline || "可查看本次运行的逐项记录。"),
      el("small", {class: "hint"}, hasNumber(referenceCount) ? `历史参考样本 ${referenceCount} 条` : "单次结果仅覆盖本次测量")));
}

function overview() {
  const profile = currentProfile();
  const config = profile?.settings || {};
  const environment = state.environment || {};
  const recent = state.recent_runs || (state.latest_run ? [state.latest_run] : []);
  const changes = recent.slice(0, 3).map((run) =>
    el("div", {class: "event"}, badge(run.status), el("span", {}, text(run.settings?.name), " · 快测"),
      pathId(run.id) ? button(date(run.start_utc), () => navigate("history", {run: run.id}), "link") : date(run.start_utc)));
  return [
    heading("概览", "查看最近检测、当前线路和监测状态。"),
    resultCard(state.latest_run),
    el("div", {class: "overview-grid"},
      section("当前检测路径", kv([
        ["线路声明", text(config.name, "未选择")], ["协议／本地入口", profile ? `${protocol(config)} · ${proxy(config)}` : "未设置"],
        ["实际检测方式", "显式 SOCKS5"], ["接入网络／TUN", `${text(environment.network_name)} · ${tun(environment)}`],
      ]), button("调整环境", () => environmentDialog(false), "link")),
      section("常用操作", el("div", {class: "action-list"},
        actionRow("即时检测", "查看进度、结果与请求证据", button("打开检测", () => navigate("quick"), "link")),
        actionRow("短时和持续监测", monitorLabel(), state.monitor_available && !state.monitor_active && profile
          ? actions(button("观察 1 分钟", () => { navigate("monitor"); monitorDialog(60); }, "link"),
            button("观察 5 分钟", () => { navigate("monitor"); monitorDialog(300); }, "link"))
          : button("查看监测", () => navigate("monitor"), "link")),
        actionRow("历史与报告", "筛选往次运行与查看报告", button("查看历史", () => navigate("history"), "link"))))),
    section("最近事件", changes.length ? changes : el("p", {class: "empty"}, "暂无本地运行事件。")),
  ];
}

function actionRow(title, subtitle, action) {
  return el("div", {class: "action-row"},
    el("div", {}, el("h3", {}, title), el("small", {class: "hint"}, subtitle)), action);
}

function switchDialog(startAfter = false) {
  const choices = Object.fromEntries((state.profiles || []).filter((item) => item.active).map((item) =>
    [item.id, `${item.settings.name} · ${protocol(item.settings)}`]));
  if (!Object.keys(choices).length) {
    showNotice("请先创建或启用档案。");
    return;
  }
  const input = select("chosen-line", choices, currentProfile()?.id);
  const dialog = modal("切换线路",
    el("div", {class: "fields"}, field("启用的档案", input),
      el("p", {}, "先在代理客户端选择对应线路，再确认当前档案。")),
    startAfter ? "已切换，开始快测" : "已切换，使用此档案", async () => {
      await api("/api/profiles/select", {profile_id: input.value, confirmed: true});
      await syncState();
      dialog.close();
      if (startAfter) await startQuick();
      else showNotice("当前线路已更新。");
    });
}

function environmentDialog(once) {
  const current = state.environment || {};
  const network = el("input", {id: "network-name", maxlength: 100, value: current.network_name || ""});
  const list = el("datalist", {id: "known-networks"}, Object.values(state.networks || {}).map((known) =>
    el("option", {value: known})));
  network.setAttribute("list", "known-networks");
  const tunInput = select("choose-tun", tunLabels, current.tun);
  const dialog = modal(once ? "覆写本次环境" : "接入网络与 TUN", el("div", {class: "fields"},
    field("接入网络", network, "留空表示未知，仍可快测。"), list,
    field("TUN 声明", tunInput)), once ? "使用此环境并快测" : "设为当前环境", async () => {
    const environment = {network_name: network.value.trim(), tun: tunInput.value};
    if (once) {
      await startQuick({environment});
      dialog.close();
    } else {
      await api("/api/environment", {environment});
      await syncState();
      dialog.close();
      showNotice("当前环境已保存。");
    }
  });
}

async function startQuick(options = {}) {
  if (busy || jobRunning()) return;
  if (!currentProfile() && !options.profile_id) { switchDialog(true); return; }
  busy = true;
  updateTopbar();
  try {
    const response = await api("/api/jobs/quick", options);
    state.job = response.job || response;
    quickRun = undefined;
    showNotice();
    navigate("quick");
    await pollJob();
  } finally {
    busy = false;
    updateTopbar();
  }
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
    state.job = job;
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
      } else if (page === "quick" || page === "settings" && job?.kind === "self-check") render();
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
  node.querySelector("button").disabled = job.status === "cancelling";
}

function quick() {
  const profile = currentProfile();
  const run = quickRun || state.latest_run;
  const pending = state.job;
  const body = [];
  if (jobRunning() && pending?.kind !== "self-check") {
    const progress = el("div", {id: "job-progress", class: "stack"},
      el("div", {"data-progress-status": true}), el("p", {"data-progress-message": true, role: "status"}),
      el("progress", {class: "progress", "aria-label": "快测进度"}),
      actions(button("取消快测", stopQuick)));
    updateProgress(progress, pending);
    body.push(section("快测进度", progress));
  } else if (pending?.kind === "quick" && pending.status === "failed" && !pending.run_id) {
    body.push(section("快测未完成", el("p", {role: "alert"}, pending.message || "请检查快测条件后重试。")));
  } else if (run) {
    body.push(runDetails(run));
  } else {
    body.push(section("开始快测", el("p", {class: "empty"}, profile
      ? "本次检测包含本地代理、HTTPS 小请求和一次 Cloudflare 限量下载。"
      : "选择或新建档案后即可开始。")));
  }
  return [
    heading("即时检测", "一次快测的应用载荷预算为 10 MB，最长约 45 秒。",
      actions(button(run ? "再测一次" : "开始快测", () => startQuick(), "primary", {disabled: !profile || jobRunning()}))),
    section("快测条件", kv([
      ["当前档案", text(profile?.settings.name, "未选择")],
      ["本地入口与方法", `${proxy(profile?.settings)} · 显式 SOCKS5`],
      ["接入网络／TUN", `${text(state.environment?.network_name)} · ${tun(state.environment)}`],
    ]), actions(button("切换线路再测", () => switchDialog(true), "link"),
      button("覆写本次环境", () => environmentDialog(true), "link", {disabled: !profile || jobRunning()}))),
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
      return el("details", {}, el("summary", {}, `${sampleNames[sample.target] || text(sample.target)} · 具体证据`),
        kv([
          ["检测状态", statusNames[sample.status] || text(sample.status)],
          ["检测方法", text(sample.method, "未记录")], ["目标", text(domain, "未记录")],
          ["HTTP 响应码", text(sample.http, "未记录")], ["目标载荷", measure(sample.expected_bytes, "B", "未记录")],
          ["地址族", text(sample.family)], ["网关 RTT", measure(sample.rtt_ms, "ms")],
          ["结果说明", text(sample.error || sample.reason || sample.note, "未记录")],
        ]));
    }));
}

function runDetails(run) {
  const summary = summaryOf(run);
  const id = pathId(run.id);
  const report = allowedLink(run.report_url, id ? `/api/runs/${id}/report` : "/api/runs/invalid/");
  const config = run.settings || {};
  const environment = run.details?.environment || run.environment || {};
  const details = summary.sections || [];
  const facts = sampleFacts(run);
  const summaryOverlap = new Set(["context", "local", "proxy", "small", "download", "interfaces", "history"]);

  return el("div", {class: "stack"},
    el("section", {class: "card result"},
      el("div", {class: "card-header"}, el("div", {},
        el("h2", {}, "测量结果", badge(run.status)),
        el("div", {class: "result-meta"}, date(run.start_utc), "·", text(config.name), "·", protocol(config))),
      actions(report ? link("打开本次报告", report, true) : el("span", {class: "hint"}, "报告不可用"),
        id && button("脱敏导出", () => exportRun(id), "link"))),
      el("div", {class: "metrics"},
        metric("应用下载速率", facts.download_mbps, "Mbps", "Cloudflare · 4 MB 目标"),
        metric("下载首字节响应", facts.download_ttfb_ms, "ms", "4 MB 下载请求"),
        metric("本地网关响应", facts.gateway_ms, "ms", "单次 ICMP"),
        metric("HTTPS 成功", facts.https_ok, hasNumber(facts.https_total) ? `/ ${facts.https_total}` : "", "四项固定 HTTPS 请求")),
      el("div", {class: "stack"}, el("strong", {}, summary.headline || statusNames[run.status] || "运行结果"),
        summary.verdict && summary.verdict !== summary.headline && el("p", {}, summary.verdict),
        run.error && el("p", {class: "hint"}, run.error),
        el("p", {class: "hint"}, summary.scope || "单次测量仅覆盖实测窗口，线路容量、上传与业务丢包均未测。"))),
    details.length ? el("div", {class: "detail-grid"}, details.filter((entry) => summaryOverlap.has(entry.id)).map((entry) =>
      section(entry.title, kv(entry.fields.map(({label, value}) => [label, value]))))) :
      section("本次路径", kv([
        ["线路与入口", `${text(config.name)} · ${proxy(config)}`], ["实际方式", "显式 SOCKS5"],
        ["接入网络／TUN", `${text(environment.network_name)} · ${tun(environment)}`],
      ])),
    section("具体请求", probeTable(run.samples), el("span", {class: "hint"}, "展开请求查看证据")));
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
  if (value === "unknown" || value === "?" || value === undefined && item.key.startsWith("hy2_")) return "未知";
  if (value === "auto") return "自动";
  return text(value === null || value === undefined || value === "" ? "" :
    item.choices?.[value] || (item.unit ? `${value} ${item.unit}` : value), "未设置");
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
  return el("div", {class: "table-scroll"}, el("table", {class: "profile-fields"},
    el("thead", {}, el("tr", {}, ["字段", "当前值", "含义"].map((label) => el("th", {scope: "col"}, label)))),
    groups.map(([group, fields]) => el("tbody", {},
      el("tr", {class: "group-row"}, el("th", {scope: "rowgroup", colspan: 3}, group)),
      fields.map((item) => el("tr", {},
        el("td", {class: "field-name"}, item.label), el("td", {}, fieldValue(item, config)),
        el("td", {class: "hint"}, item.help)))))));
}

function profileList() {
  const profiles = (state.profiles || []).filter(({settings, active, revision, id}) =>
    [settings.name, settings.device_name, protocol(settings), revision,
      active ? "启用" : "归档", id === currentProfile()?.id ? "当前" : ""]
      .join(" ").toLocaleLowerCase().includes(profileQuery.trim().toLocaleLowerCase()));
  return profiles.length ? profiles.map((profile) => {
    const current = profile.id === currentProfile()?.id;
    const config = profile.settings;
    const detail = [protocol(config), config.device_name, !profile.active ? "归档" : current ? "当前" : "", profile.favorite ? "收藏" : ""].filter(Boolean).join(" · ");
    const item = el("button", {
      type: "button", class: "profile-link", "aria-current": profile.id === findProfile()?.id ? "true" : undefined,
      on: {click: () => {
        selectedProfileId = profile.id;
        profileEdit = undefined;
        fieldQuery = "";
        render();
        $("profile-name")?.focus();
      }},
    }, el("strong", {}, config.name), el("small", {}, detail),
    el("small", {class: "mono"}, text(profile.parameter_id || profile.revision, "版本未知").slice(0, 12)));
    return item;
  }) : el("p", {class: "empty"}, "没有符合条件的档案。");
}

function profiles() {
  const profile = findProfile();
  const search = el("input", {type: "search", id: "profile-search", placeholder: "名称、协议、VPS 或版本", value: profileQuery});
  const list = el("div", {class: "profile-list"}, profileList());
  search.addEventListener("input", () => { profileQuery = search.value; list.replaceChildren(...[profileList()].flat()); });

  return [
    heading("档案", "查看完整字段，编辑前可检索当前值与含义。",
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
        el("p", {class: "hint"}, [protocol(config), text(config.device_name, "VPS 未设置"), current ? "当前档案" : profile.active ? "启用" : "已归档"].join(" · "))),
      button("编辑档案", () => editProfile("edit", profile), "primary")),
    actions(
      profile.active && !current && button("设为当前", () => makeCurrent(profile)),
      button("复制为变体", () => editProfile("copy", profile)),
      profile.active && button("临时参数快测", () => editProfile("temporary", profile), "", {disabled: jobRunning()}),
      button(profile.favorite ? "取消收藏" : "收藏", async () => {
        await api("/api/profiles/favorite", {profile_id: profile.id});
        await syncState();
      }),
      button(profile.active ? "归档" : "恢复启用", () => archiveProfile(profile)),
      button("删除档案", () => deleteProfile(profile), "destructive")),
    el("div", {class: "profile-toolbar"}, el("h3", {}, "完整档案预览"), field("搜索字段", search)),
    catalog);
}

function makeCurrent(profile) {
  return confirmAction("确认切换线路", `先在代理客户端手动选择「${profile.settings.name}」，再确认。`,
    "已切换，使用此档案", async () => {
      await api("/api/profiles/select", {profile_id: profile.id, confirmed: true});
      await syncState();
      return "当前线路已更新。";
    });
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
    : operation === "copy" ? {...original, name: `${original.name} 副本`, entry_allowed: false} : {...original};
  profileEdit = {operation, profile, original, values};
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
    let options = item.choices;
    if (property === "transport" && Array.isArray(state.transports?.[values.protocol])) {
      options = Object.fromEntries(state.transports[values.protocol].filter((key) => key in item.choices)
        .map((key) => [key, item.choices[key]]));
    }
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
    el("p", {class: "hint", id: id + "-desc"}, item.help)), input);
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

function profileEditor() {
  const {operation, profile, original, values} = profileEdit;
  const mode = {edit: "编辑档案", create: "新建档案", copy: "复制为变体", temporary: "临时参数快测"}[operation];
  const search = el("input", {type: "search", id: "edit-field-search", value: fieldQuery, placeholder: "例如 IP、端口、带宽"});
  const controls = el("div", {class: "stack", id: "profile-edit-controls"}, editControls(values));
  search.addEventListener("input", () => { fieldQuery = search.value; controls.replaceChildren(...[editControls(values)].flat()); });
  const vpsOptions = {"": "沿用当前 VPS 身份", new: "创建新的 VPS 身份"};
  for (const other of state.profiles || []) {
    if (other.id !== profile?.id && other.settings.device_name) {
      vpsOptions[other.id] = `${other.settings.device_name}（${other.settings.name}）`;
    }
  }
  const vpsChoice = select("vps-source", vpsOptions, profileEdit.vpsSource || "");
  vpsChoice.addEventListener("change", () => {
    profileEdit.vpsSource = vpsChoice.value;
    const source = getProfile(vpsChoice.value)?.settings || {};
    for (const key of ["device_name", "device_region", "device_role", "nominal_down_mbps", "nominal_up_mbps", "shared_capacity_mbps", "shared_quota_gb", "node_name", "entry", "entry_port", "entry_allowed"]) {
      const reset = ["node_name", "entry", "entry_port", "entry_allowed"].includes(key);
      values[key] = vpsChoice.value ? (reset ? null : source[key] ?? null) : original[key];
    }
    if (vpsChoice.value) values.entry_allowed = false;
    if (operation === "copy") values.entry_allowed = false;
    controls.replaceChildren(...[editControls(values)].flat());
  });
  const form = el("form", {class: "stack", on: {submit: (event) => {
    event.preventDefault();
    try { previewProfile(); } catch (error) { showNotice(error.message, true); }
  }}}, field("搜索字段", search), ["copy", "edit"].includes(operation) &&
    field("VPS 身份", vpsChoice, "更换 VPS 会重置节点与入口授权。"), controls,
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
      values.entry !== original.entry || values.entry_port !== original.entry_port);
  const confirmEntry = el("input", {type: "checkbox", id: "confirm-entry", required: true});
  const body = el("div", {class: "stack"},
    vpsSource && el("p", {}, vpsSource === "new" ? "将创建新的 VPS 身份。" : "将改用所选 VPS 身份。"),
    changes.length ? table(["字段", "原值", "新值"], changes.map((item) =>
      [item.label, fieldValue(item, original), fieldValue(item, values)])) : el("p", {}, "沿用原档案参数。"),
    operation === "temporary" && el("p", {}, "请先在代理客户端应用相同参数，再开始本次快测。"),
    needsEntryConfirm && el("label", {for: confirmEntry.id}, confirmEntry, "我确认有权探测此入口 IP 和端口。"));
  const dialog = modal("预览差异", body, operation === "temporary" ? "确认并临时快测" : "保存档案", async () => {
    if (needsEntryConfirm && !confirmEntry.reportValidity()) return;
    const candidates = operation === "edit" && !vpsSource || operation === "temporary" ? changes : fieldSchema();
    const settings = Object.fromEntries(candidates.filter((item) => Object.hasOwn(values, item.key) && values[item.key] !== undefined)
      .map(({key}) => [key, values[key]]));
    if (operation === "temporary") {
      await startQuick({profile_id: profile.id, expected_revision: profile.revision, settings, confirmed: true});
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
  const search = new URLSearchParams(Object.entries({...historyQuery, offset}).filter(([, value]) => value));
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
    context.font = "11px system-ui";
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
  return el("figure", {class: "trend"}, el("figcaption", {}, `${label} · ${unit}`), canvas,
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
    field("协议", input("filter-protocol", "protocol", protocols)), field("运行状态", input("filter-status", "status", status)),
    field("接入网络", input("filter-network", "network", networks)), field("参数版本", revision), field("TUN 声明", input("filter-tun", "environment", tunLabels)),
    el("datalist", {id: "history-revisions"}, Object.entries(revisions).map(([key, label]) => el("option", {value: key}, label)))),
  actions(el("button", {class: "button primary", type: "submit"}, "应用筛选"),
    button("清除筛选", () => { historyQuery = {}; loadHistory(); render(); })));
  return filters;
}

function historyPage() {
  if (viewedRun) {
    return [
      heading("运行详情", undefined, button("返回历史列表", () => { viewedRun = undefined; navigate("history"); })),
      viewedRun.error ? section("无法读取运行", el("p", {role: "alert"}, viewedRun.error))
        : viewedRun.loading ? section("测量结果", el("p", {class: "empty"}, "正在读取运行详情…")) : runDetails(viewedRun),
    ];
  }
  const runs = historyResults?.runs || [];
  const display = historyResults?.error ? el("p", {role: "alert"}, historyResults.error)
    : !historyResults ? el("p", {class: "empty", role: "status"}, "正在读取历史…")
      : !runs.length ? el("p", {class: "empty"}, "没有符合筛选条件的运行记录。")
        : table(["本地时间", "线路／参数", "接入网络／TUN", "状态", "下载 Mbps", "首字节 ms", "操作"], runs.map((run) => {
          const environment = run.details?.environment || run.environment || {};
          return [date(run.start_utc),
            el("div", {}, text(run.settings?.name), el("div", {class: "hint"}, protocol(run.settings),
              run.revision ? ` · ${run.revision.slice(0, 8)}` : "")),
            `${text(environment.network_name)} · ${tun(environment)}`, badge(run.status),
            num(sampleFacts(run).download_mbps), num(sampleFacts(run).download_ttfb_ms),
            pathId(run.id) ? button("查看详情", () => navigate("history", {run: run.id}), "link") : "不可用"];
        }), [4, 5]);

  const ordered = [...runs].reverse();
  const offset = historyResults?.offset || 0;
  return [
    heading("历史与报告", "筛选和对比本地快测，查看单次测量与离线报告。"),
    section("筛选运行", historyFilters()),
    runs.length > 0 && section("所选运行的观测值", el("div", {class: "stack"},
      el("p", {class: "hint"}, "每个点代表一次快测，可在运行详情查看条件与历史参考。"),
      el("div", {class: "trend-grid"}, trend("应用下载速率", "Mbps", ordered, (run) => sampleFacts(run).download_mbps),
        trend("下载首字节响应", "ms", ordered, (run) => sampleFacts(run).download_ttfb_ms)))),
    section("运行记录", el("div", {class: "stack"}, display,
      (offset > 0 || historyResults?.more) && actions(
        button("上一页", () => loadHistory(Math.max(0, offset - (historyResults.limit || 30))), "", {disabled: !offset}),
        button("下一页", () => loadHistory(offset + (historyResults.limit || runs.length)), "", {disabled: !historyResults.more})))),
  ];
}

async function loadBackups() {
  try {
    const data = await api("/api/backups");
    state.backups = data.backups || [];
  } catch (error) {
    state.backup_error = error.message;
  }
  if (page === "settings") render();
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

function settings() {
  const thresholds = state.thresholds || state.reference || {};
  const severe = el("input", {id: "threshold-severe", type: "number", required: true, step: "any",
    value: thresholds.severe ?? ""});
  const degraded = el("input", {id: "threshold-degraded", type: "number", required: true, step: "any",
    value: thresholds.degraded ?? ""});
  const settingsForm = el("form", {class: "stack", on: {submit: async (event) => {
    event.preventDefault();
    try {
      await api("/api/settings/thresholds", {severe: severe.valueAsNumber, degraded: degraded.valueAsNumber});
      await syncState();
      showNotice("诊断参考阈值已保存。");
    } catch (error) { showNotice(error.message, true); }
  }}}, field("明显下降阈值（%）", severe), field("下降阈值（%）", degraded),
  el("button", {class: "button primary", type: "submit"}, "保存参考阈值"));
  const job = state.job?.kind === "self-check" ? state.job : null;
  const storage = state.storage || {};

  return [
    heading("设置", "接入环境、诊断参考、本地存储和服务。"),
    el("div", {class: "settings-grid"},
      section("接入环境", kv([["接入网络", text(state.environment?.network_name)], ["TUN 声明", tun(state.environment)]]),
        button("修改环境", () => environmentDialog(false))),
      section("只读本地自检", el("div", {class: "stack"},
        el("p", {class: "hint"}, "检查本机接口与系统采集能力，日志留在本机。"),
        job && el("p", {role: "status"}, badge(job.status), " ", text(job.message || job.stage, "")),
        actions(button("运行自检", async () => {
          const data = await api("/api/jobs/self-check", {});
          state.job = data.job;
          render();
        }, "", {disabled: jobRunning()})))),
      section("历史参考阈值", settingsForm),
      section("私人备份与恢复", el("div", {class: "stack"},
        el("p", {class: "hint"}, "私人备份包含完整档案和报告，恢复会写入独立目录。"),
        el("p", {}, state.backup_error || (state.backups ? `本地备份 ${state.backups.length} 份` : "正在读取备份")),
        actions(button("创建私人备份", async () => {
          const data = await api("/api/backups/create", {});
          await loadBackups();
          showNotice(`已创建私人备份 ${text(data.name, "")}。`);
        }), button("恢复备份", restoreDialog, "", {disabled: !state.backups?.length})))),
      section("本地存储", el("div", {class: "stack"}, kv([
        ["数据库", measure(storage.database_bytes ?? storage.db_bytes, "B", "未记录")],
        ["运行记录", text(storage.run_count ?? storage.runs, "未记录")],
        ["档案数量", text(storage.profile_count ?? storage.profiles, "未记录")],
      ]), actions(button("整理数据库", () => confirmAction("整理数据库", "NetLab 将整理本地 SQLite 数据文件。",
        "确认整理", async () => {
          await api("/api/settings/compact", {confirmed: true});
          await syncState();
          return "已整理数据库。";
        }))))),
      state.monitor_available && section("监测存储", el("div", {class: "stack"},
        el("p", {class: "hint"}, "清理超过 14 天的原始样本，保留会话摘要。"),
        actions(button("清理旧监测样本", () => confirmAction("清理旧监测样本",
          "确认删除超过 14 天的监测原始样本。会话摘要继续可查看。", "确认清理", async () => {
            const result = await api("/api/monitor/cleanup", {confirmed: true});
            return `已清理 ${num(result.removed, "0")} 条原始样本。`;
          }, true), "destructive")))),
      section("本地服务", el("div", {class: "stack"}, el("p", {class: "hint"}, "关闭标签页后，本机服务仍可运行。"),
        el("p", {}, stopped ? "服务已停止。" : "正在本机运行。"),
        actions(button("停止服务", () => confirmAction("停止本机服务", "确认结束此本机管理服务。再次使用时请双击 Start.cmd。",
          "确认停止", async () => {
            await api("/api/shutdown", {confirmed: true});
            clearInterval(poller);
            clearInterval(monitorPoller);
            stopped = true;
            $("service-status").textContent = "服务已停止";
            render();
            return "本机服务已停止。";
          }, true), "destructive", {disabled: stopped}))))),
  ];
}

async function loadMonitor({refresh = false} = {}) {
  if (!state.monitor_available || stopped) return;
  const request = ++monitorRequest;
  const params = new URLSearchParams({minutes: monitorMinutes});
  if (monitorSessionId) params.set("session", monitorSessionId);
  try {
    const data = await api(`/api/monitor?${params}`);
    if (request !== monitorRequest) return;
    const changed = JSON.stringify(state.monitor) !== JSON.stringify(data);
    state.monitor = data;
    state.monitor_active = data.current?.status === "running";
    if (data.current?.id !== monitorStopping) monitorStopping = undefined;
    updateTopbar();
    if (page === "monitor" && (!refresh || changed)) {
      const active = document.activeElement;
      const editing = active?.matches("#monitor-session, #monitor-range");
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
    if (page === "monitor" && request === monitorRequest && !refresh) showNotice(error.message, true);
  }
}

function monitor() {
  return [
    heading("监测", "在同一时间窗内查看网卡负载与 HTTPS 响应。"),
    !state.monitor_available ?
      section("监测暂未开放", el("p", {class: "empty"},
        "本检查点提供即时检测。1 分钟、5 分钟观察与持续监测将在后续检查点开放。"),
      button("前往即时检测", () => navigate("quick"), "link")) : monitorAvailable(),
  ];
}

function monitorDialog(seconds) {
  const defaults = state.monitor?.defaults || {};
  const baseInterval = defaults.interval || 30;
  const limit = defaults.bytes_per_probe || 16385;
  const maxDuration = defaults.max_duration || 86400;
  const duration = el("input", {type: "number", id: "monitor-duration", required: true, min: 1, max: maxDuration / 60, step: 1,
    value: seconds ? seconds / 60 : 240, readonly: Boolean(seconds)});
  const interval = el("input", {type: "number", id: "monitor-interval", required: true, min: 30, max: 300, value: baseInterval});
  const passive = el("input", {type: "number", id: "monitor-passive", required: true, min: 2, max: 5, value: defaults.passive_interval || 3});
  const failures = el("input", {type: "number", id: "monitor-failures", required: true, min: 2, max: 10, value: defaults.max_failures || 3});
  const estimate = () => Math.ceil(duration.valueAsNumber * 60 / interval.valueAsNumber) * limit;
  const budget = el("input", {type: "number", id: "monitor-budget", required: true, min: 0, max: estimate(), value: estimate()});
  let editedBudget = false;
  budget.addEventListener("input", () => { editedBudget = true; });
  const planned = el("p", {class: "hint", role: "status"});
  const update = () => {
    const bytes = estimate();
    planned.textContent = hasNumber(bytes) ? `按当前间隔，最多计划 ${measure(bytes, "B")} 应用载荷（含每次探针上限）。达到预算后停止主动探针。` : "";
  };
  for (const input of [duration, interval]) input.addEventListener("input", () => {
    const bytes = estimate();
    if (hasNumber(bytes)) {
      budget.max = bytes;
      if (!editedBudget || budget.valueAsNumber > bytes) budget.value = bytes;
    }
    update();
  });
  update();
  const inputs = [duration, interval, passive, failures, budget];
  const config = currentProfile()?.settings;
  const dialog = modal(seconds ? `观察 ${seconds / 60} 分钟` : "持续监测", el("div", {class: "fields"},
    kv([["当前线路", text(config?.name)], ["实际检测方式", "显式 SOCKS5"], ["主动探针", "Cloudflare HTTPS · 每次 16 KiB 目标"]]),
    el("div", {class: "fields inline"}, field("时长（分钟）", duration), field("HTTPS 间隔（秒）", interval),
      field("网卡间隔（秒）", passive), field("连续失败提醒次数", failures), field("应用载荷预算（B）", budget, "设为 0 时仅观测网卡。")),
    planned, el("p", {class: "hint"}, "网卡采样统计本机接口总流量。关掉标签页后，监测继续到设定时限或手动停止。")),
  "确认启动", async () => {
    if (!inputs.every((input) => input.reportValidity())) return;
    await api("/api/monitor/start", {duration: duration.valueAsNumber * 60, interval: interval.valueAsNumber,
      passive_interval: passive.valueAsNumber, max_failures: failures.valueAsNumber, budget: budget.valueAsNumber, confirmed: true});
    monitorSessionId = "";
    monitorMinutes = "60";
    dialog.close();
    await loadMonitor();
    showNotice("监测已启动。");
  });
}

function monitorFilters(data) {
  const available = Object.fromEntries((data.sessions || []).filter((session) => pathId(session.id))
    .map((session) => [session.id, `${date(session.started_utc)} · ${text(session.settings?.name)}`]));
  const sessionInput = select("monitor-session", {"": "最近监测", ...available}, monitorSessionId);
  const range = select("monitor-range", {1: "近 1 分钟", 5: "近 5 分钟", 15: "近 15 分钟", 60: "近 1 小时",
    240: "近 4 小时", 1440: "完整会话（最长 24 小时）"}, monitorMinutes);
  sessionInput.addEventListener("change", () => { monitorSessionId = sessionInput.value; loadMonitor(); });
  range.addEventListener("change", () => { monitorMinutes = range.value; loadMonitor(); });
  return el("div", {class: "fields inline"}, field("监测会话", sessionInput), field("时间范围", range));
}

function monitorStatus(status) {
  const map = {running: "监测中", stopping: "正在停止", stopped: "已停止", complete: "监测完成",
    completed: "监测完成", context_changed: "路径变化，已结束", interrupted: "已中断", failed: "运行失败", budget: "主动预算用完"};
  return badge(status, map[status] || statusNames[status] || text(status));
}

function monitorAvailable() {
  const data = state.monitor;
  if (!data) return section("监测", el("p", {class: "empty"}, "正在读取监测状态…"));
  const current = data.current;
  const active = ["running", "stopping"].includes(current?.status);
  const selected = data.selected || current;
  const statistics = data.summary || {};
  const startDisabled = !currentProfile() || active || stopped;
  const headerActions = active ?
    button(monitorStopping ? "正在停止" : "停止监测", () => confirmAction("停止本次监测", "确认后，NetLab 将结束采样并保存已取得的记录。", "确认停止", async () => {
      const result = await api("/api/monitor/stop", {confirmed: true});
      if (result.stopping || result.stopped) monitorStopping = current.id;
      await loadMonitor();
      return "已请求停止监测。";
    }, true), "destructive", {disabled: current.status === "stopping" || Boolean(monitorStopping)}) :
    actions(button("观察 1 分钟", () => monitorDialog(60), "primary", {disabled: startDisabled}),
      button("观察 5 分钟", () => monitorDialog(300), "", {disabled: startDisabled}),
      button("持续监测", () => monitorDialog(), "", {disabled: startDisabled}));

  return [
    el("div", {class: "monitor-controls"},
      section("监测状态", el("div", {class: "stack"},
        current ? el("div", {class: "result-meta"}, monitorStatus(monitorStopping ? "stopping" : current.status), text(current.settings?.name),
          `· ${text(current.environment?.network_name)} / TUN ${tun(current.environment)}`) :
          el("p", {class: "hint"}, currentProfile() ? "当前没有监测任务。" : "请选择当前档案后启动监测。"),
        headerActions), link("调整环境", "?view=settings")),
      section("监测历史", monitorFilters(data))),
    selected && monitorDetails(data, selected, statistics),
  ];
}

function monitorDetails(data, selected, stats) {
  const points = data.points || [];
  const events = data.events || [];
  const end = selected.ended_utc ? new Date(selected.ended_utc).getTime() : Date.now();
  const started = new Date(selected.started_utc).getTime();
  const domain = [Math.max(started || end, end - Number(monitorMinutes) * 60000), end];
  if (domain[0] >= domain[1]) domain[0] = domain[1] - 1;
  const passive = points.filter((point) => point.kind === "passive");
  const active = points.filter((point) => point.kind === "active");
  const href = allowedLink(selected.report_url || data.report_url,
    pathId(selected.id) ? `/api/monitor/${selected.id}/report` : "/api/monitor/invalid/");
  const used = selected.used ?? stats.used;
  const attempts = stats.active_attempts;
  const succeeded = stats.active_ok;
  const ttfb = stats.ttfb_median_ms;
  return el("div", {class: "stack"},
    section("会话摘要", el("div", {class: "stack"},
      el("div", {class: "result-meta"}, date(selected.started_utc), " · ", text(selected.settings?.name), " · ", monitorStatus(selected.status)),
      el("div", {class: "metrics"},
        metric("网卡累计接收", (stats.rx_bytes ?? NaN) / 1000000, "MB", "有效物理接口独立统计"),
        metric("网卡累计发送", (stats.tx_bytes ?? NaN) / 1000000, "MB", "包含本机接口全部流量"),
        metric("HTTPS 探针成功", succeeded, hasNumber(attempts) ? `/ ${attempts}` : "", "基于主动测量样本"),
        metric("HTTPS 中位首字节", ttfb, "ms", `P95 ${measure(stats.ttfb_p95_ms, "ms", "测量样本不足")}`)),
      el("div", {class: "result-meta"},
        el("span", {}, `采样时长 ${measure(stats.elapsed_seconds, "秒")}`), "·",
        el("span", {}, `应用载荷 / 预算 ${measure(used, "B")} / ${measure(selected.budget, "B")}`), "·",
        el("span", {}, `剩余 ${hasNumber(used) && hasNumber(selected.budget) ? measure(Math.max(0, selected.budget - used), "B") : "未记录"}`)),
      el("details", {id: "monitor-comparison"}, el("summary", {}, "峰值与时段对照"),
        kv([["接收／发送峰值", `${measure(stats.rx_peak_mbps, "Mbps")} / ${measure(stats.tx_peak_mbps, "Mbps")}`],
          ["空闲／繁忙时响应", text(stats.comparison, "当前可比较的样本不足。")]]),
        el("p", {class: "hint"}, "时段对照仅表示同时观察到的变化。探针成功率属于固定 HTTPS 请求，网卡统计涵盖本机全部流量。"))),
      href && link("打开离线报告", href, true)),
    el("div", {class: "monitor-graphs"},
      section("网卡流量", el("div", {class: "stack"},
        monitorChart("网卡接收与发送", "Mbps", passive, events, domain,
          [["rx_mbps", "接收", "#096964"], ["tx_mbps", "发送", "#6353a2"]], selected.passive_interval || 3),
        el("p", {class: "hint"}, "显示所选范围内的最新采样。缺测窗口留空，各网卡数据可在样本中查看。"),
        el("details", {id: "passive-samples"}, el("summary", {}, "网卡样本"), monitorSamples(passive)))),
      section("HTTPS 与本地网关响应", el("div", {class: "stack"},
        monitorChart("主动响应", "ms", active, events, domain,
          [["ttfb_ms", "HTTPS 首字节", "#096964"], ["total_ms", "HTTPS 总耗时", "#6353a2"],
            ["rtt_ms", "网关 RTT", "#8d5200"]], selected.interval || 30),
        el("p", {class: "hint"}, "探针失败、暂停和环境变化见下方事件。"),
        el("details", {id: "active-samples"}, el("summary", {}, "主动样本"), monitorSamples(active))))),
    section("监测事件", events.length ? table(["本地时间", "事件", "记录"], events.slice().reverse().map((event) => [
      date(event.utc), monitorEvent(event.kind), text(event.detail, "未记录"),
    ])) : el("p", {class: "empty"}, "所选时段暂无记录。")));
}

function monitorEvent(kind) {
  const labels = {start: "开始", started: "开始", stop: "停止", stopped: "停止", interrupted: "中断",
    end: "结束", context_changed: "线路或环境改变", quick_pause: "快测暂停主动探针",
    failure: "探针失败", probe_failure: "探针失败", recovery: "探针恢复", recovered: "探针恢复",
    pause: "探针暂停", resumed: "采样恢复", environment: "环境变化", gap: "采样缺失",
    budget: "达到主动预算", cooldown: "异常冷却"};
  return labels[kind] || text(kind, "未知");
}

function monitorSamples(points) {
  const sample = points.slice(-60).reverse();
  if (!sample.length) return el("p", {class: "empty"}, "所选时段暂无样本。");
  if (sample[0].kind === "active") {
    return table(["本地时间", "状态", "HTTPS 首字节", "HTTPS 总耗时", "网关 RTT", "应用载荷", "说明"], sample.map((point) =>
      [date(point.utc), badge(point.status), measure(point.ttfb_ms, "ms"), measure(point.total_ms, "ms"), measure(point.rtt_ms, "ms"),
        measure(point.actual_bytes, "B"), text(point.reason, "—")]), [2, 3, 4, 5]);
  }
  return el("div", {class: "stack"}, table(["本地时间", "状态", "报表接口", "接收", "发送", "说明"], sample.map((point) =>
    [date(point.utc), badge(point.status), text(point.interface_name, "未记录"),
      measure(point.rx_mbps, "Mbps"), measure(point.tx_mbps, "Mbps"), text(point.reason, "—")]), [3, 4]),
  sample.filter((point) => point.interfaces?.length).map((point) => el("details", {},
    el("summary", {}, `${date(point.utc)} · 接口计数`),
    table(["网卡", "类型", "接收 B", "发送 B", "原因"], point.interfaces.map((row) =>
      [text(row.name), {physical: "物理", virtual: "虚拟", loopback: "回环"}[row.scope] || text(row.scope),
        num(row.rx), num(row.tx), text(row.reason, "—")]), [2, 3]))));
}

function monitorChart(title, unit, samples, events, [start, end], series, interval) {
  const colors = ["teal", "violet", "brown"];
  const legend = el("div", {class: "monitor-legend"}, series.map(([, label], index) =>
    el("span", {class: `legend-${colors[index]}`}, label)),
  events.length > 0 && el("span", {class: "legend-events"}, "事件"));
  if (!samples.some((sample) => series.some(([key]) => hasNumber(sample[key]))) && !events.length) {
    return el("figure", {class: "monitor-chart"}, el("figcaption", {}, `${title} · ${unit}`), legend,
      el("p", {class: "empty"}, "所选时段暂无有效样本。"));
  }

  const canvas = el("canvas", {role: "img", "aria-label": `${title}（${unit}），详细数值见样本与事件表。`});
  const draw = () => {
    if (!canvas.isConnected || !canvas.clientWidth) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    const ratio = window.devicePixelRatio || 1;
    const width = canvas.clientWidth, height = canvas.clientHeight;
    canvas.width = width * ratio;
    canvas.height = height * ratio;
    ctx.scale(ratio, ratio);
    const values = samples.flatMap((point) => series.map(([key]) => point[key])).filter(hasNumber);
    const max = values.reduce((peak, value) => Math.max(peak, value), 1);
    const x = (time) => 48 + (time - start) / Math.max(1, end - start) * (width - 60);
    const y = (value) => height - 10 - value / max * (height - 22);
    ctx.font = "11px system-ui";
    ctx.textBaseline = "middle";
    for (const value of [0, max / 2, max]) {
      ctx.fillStyle = "#4e666d";
      ctx.fillText(num(value), 0, y(value));
      ctx.beginPath();
      ctx.strokeStyle = "#d9e3e5";
      ctx.moveTo(48, y(value));
      ctx.lineTo(width - 10, y(value));
      ctx.stroke();
    }
    for (const event of events) {
      const time = new Date(event.utc).getTime();
      if (time < start || time > end || !hasNumber(time)) continue;
      ctx.strokeStyle = "#965627";
      ctx.setLineDash([3, 4]);
      ctx.beginPath();
      ctx.moveTo(x(time), 8);
      ctx.lineTo(x(time), height - 10);
      ctx.stroke();
    }
    ctx.setLineDash([]);
    for (const [index, [key, , color]] of series.entries()) {
      let previous;
      ctx.strokeStyle = color;
      ctx.fillStyle = color;
      ctx.lineWidth = 1.75;
      ctx.setLineDash([[], [6, 4], [2, 3]][index]);
      for (const sample of samples) {
        const time = new Date(sample.utc).getTime(), value = sample[key];
        if (!hasNumber(time) || !hasNumber(value) || time < start || time > end) {
          previous = undefined;
          continue;
        }
        if (previous && time - previous.time <= interval * 1500 && time >= previous.time) {
          ctx.beginPath();
          ctx.moveTo(x(previous.time), y(previous.value));
          ctx.lineTo(x(time), y(value));
          ctx.stroke();
        }
        ctx.beginPath();
        ctx.arc(x(time), y(value), 2.3, 0, 2 * Math.PI);
        ctx.fill();
        previous = {time, value};
      }
    }
  };
  window.requestAnimationFrame(draw);
  return el("figure", {class: "monitor-chart"}, el("figcaption", {}, `${title} · ${unit}`), legend, canvas,
    el("div", {class: "trend-axis"}, el("span", {}, date(start)), el("span", {}, date(end))));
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
    await syncState(false);
    $("service-status").textContent = "本机服务已连接";
    goFromUrl(false);
    poller = window.setInterval(pollJob, 1000);
    if (state.monitor_available) {
      if (page !== "monitor") loadMonitor({refresh: true});
      monitorPoller = window.setInterval(() => {
        if (page === "monitor" || state.monitor_active) loadMonitor({refresh: true});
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
    if (!csrf) return;
    showNotice();
    navigate(anchor.dataset.view);
  });
}
window.addEventListener("popstate", () => { if (csrf) goFromUrl(true); });
$("switch-line").addEventListener("click", () => switchDialog());
$("quick-start").addEventListener("click", () => startQuick().catch((error) => showNotice(error.message, true)));
$("dialog-close").addEventListener("click", () => $("dialog").close());
$("dialog").addEventListener("close", () => {
  if ($("dialog").open) return;
  $("dialog-body").replaceChildren();
  $("dialog-actions").replaceChildren();
  $("dialog-error").hidden = true;
  if (modalReturn?.isConnected) modalReturn.focus();
  modalReturn = undefined;
});
connect();
