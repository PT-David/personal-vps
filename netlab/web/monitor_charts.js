(() => {
  "use strict";

  const svgNS = "http://www.w3.org/2000/svg";
  const localStamp = new Intl.DateTimeFormat("zh-CN", {
    year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit",
    hourCycle: "h23"
  });
  const localClock = new Intl.DateTimeFormat("zh-CN", {
    hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23"
  });
  const localShortDate = new Intl.DateTimeFormat("zh-CN", {
    month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23"
  });
  const number = new Intl.NumberFormat("zh-CN", {maximumFractionDigits: 3});
  const lanes = [
    {id: "traffic", title: "物理网卡流量", kind: "passive", unit: "Mbps", fallback: 1, series: [
      ["rx_mbps", "接收", "#0c625c"], ["tx_mbps", "发送", "#6a4ba9", "7 4"]
    ]},
    {id: "https", title: "HTTPS 响应", kind: "active", unit: "ms", fallback: 200, series: [
      ["ttfb_ms", "首字节", "#0c625c"], ["total_ms", "请求总耗时", "#6a4ba9", "7 4"]
    ]},
    {id: "gateway", title: "本地网关 ICMP RTT", kind: "active", unit: "ms", fallback: 5, series: [
      ["rtt_ms", "网关响应", "#855002"]
    ]}
  ];
  const statusText = {
    ok: "成功", timeout: "超时", cancelled: "已取消", paused: "已暂停", not_measured: "未测",
    not_applicable: "不适用", unavailable: "不可用", unknown: "未知", failed: "失败",
    socks_unavailable: "本地 SOCKS5 无法连接", connect_failed: "连接失败", tls_verify_failed: "TLS 验证失败",
    budget_exhausted: "主动预算用尽", incomplete: "响应不完整"
  };
  const eventText = {
    start: "开始监测", end: "结束监测", gap: "采样空窗", quick_pause: "快测期间暂停主动探针",
    budget: "主动预算用尽", probe_failure: "单次探针失败", failure: "连续失败", recovery: "恢复",
    manual_mark: "手动标记", boost_start: "开始加密采样", boost_end: "结束加密采样",
    context_changed: "线路或环境已改变", interrupted: "中断", slow_response: "响应变慢", slow_recovery: "响应恢复"
  };
  const intervals = [1000, 2000, 5000, 10000, 15000, 30000, 60000, 120000, 300000, 600000,
    900000, 1800000, 3600000, 7200000, 14400000, 21600000, 43200000, 86400000];

  function node(tag, text = "", attributes = {}, svg = false) {
    const element = svg ? document.createElementNS(svgNS, tag) : document.createElement(tag);
    for (const [key, value] of Object.entries(attributes)) element.setAttribute(key, value);
    if (text) element.textContent = text;
    return element;
  }

  const shape = (tag, attributes, text) => node(tag, text, attributes, true);
  const dateMs = (value) => typeof value === "string" ? Date.parse(value) : NaN;
  const measured = (value) => typeof value === "number" && Number.isFinite(value) && value >= 0;
  const formatValue = (value, unit) => measured(value) ? `${number.format(value)} ${unit}` : "未测";
  const eventKind = (event) => event.status || event.kind;
  const abnormalEvents = new Set(["failure", "probe_failure", "slow_response", "manual_mark", "interrupted"]);
  const clamp = (value, minimum, maximum) => Math.max(minimum, Math.min(value, maximum));
  const localInput = (stamp) => {
    const value = new Date(stamp);
    const pad = (field) => String(field).padStart(2, "0");
    return `${value.getFullYear()}-${pad(value.getMonth() + 1)}-${pad(value.getDate())}T${pad(value.getHours())}:${pad(value.getMinutes())}:${pad(value.getSeconds())}`;
  };
  const rowStatus = (point, lane) => lane.id === "gateway"
    ? point.gateway_status || (measured(point.rtt_ms) ? "ok" : point.status === "paused" ? "paused" : "not_measured")
    : point.status;

  function statusKind(status) {
    if (status === "ok") return "";
    if (["paused", "cancelled", "budget_exhausted"].includes(status)) return "pause";
    if (!status || ["not_measured", "unknown", "not_applicable", "unavailable", "unsupported"].includes(status)) return "missing";
    return "failure";
  }

  function timesFor(points, events) {
    return [...new Set([...points, ...events].map(({time}) => time))].sort((left, right) => left - right);
  }

  function nearest(times, time) {
    let low = 0, high = times.length - 1;
    if (high < 0) return null;
    while (low < high) {
      const middle = Math.floor((low + high) / 2);
      if (times[middle] < time) low = middle + 1;
      else high = middle;
    }
    if (low > 0 && Math.abs(time - times[low - 1]) < Math.abs(time - times[low])) return times[low - 1];
    return times[low];
  }

  function niceAxis(maximum, fallback = 1) {
    const peak = measured(maximum) && maximum > 0 ? maximum : fallback;
    const target = peak / 4;
    const scale = 10 ** Math.floor(Math.log10(target));
    const step = scale * [1, 2, 2.5, 5, 10].find((value) => value * scale >= target);
    const count = Math.ceil(peak / step);
    return {max: step * count, ticks: Array.from({length: count + 1}, (_, index) => index * step)};
  }

  function timeTicks(start, end, count) {
    const step = intervals.find((seconds) => seconds >= (end - start) / count) || intervals.at(-1);
    const times = [start];
    for (let value = Math.ceil(start / step) * step; value < end; value += step) {
      if (value - start > step * .6 && end - value > step * .6) times.push(value);
    }
    times.push(end);
    return times;
  }

  function segmentPath(points, lane, key, x, y, context, window, interrupted) {
    const segments = [], dots = [];
    let previous;
    for (const {time, sample} of points) {
      const value = sample[key];
      if (!measured(value) || sample.gap || rowStatus(sample, lane) !== "ok") {
        previous = undefined;
        continue;
      }
      const activeGap = sample.cadence === "boost" && previous?.sample.cadence === "boost" ? 5 : context.interval || 30;
      const cadence = lane.kind === "passive" ? context.passive_interval || 3 : activeGap;
      const maxGap = 1000 * Math.max(cadence * 1.7, (window.bucket_seconds || 0) * 1.35);
      const connect = previous && time > previous.time && time - previous.time <= maxGap &&
        !interrupted.some((gap) => gap > previous.time && gap <= time);
      const coordinate = `${x(time).toFixed(2)} ${y(value).toFixed(2)}`;
      segments.push(`${connect ? "L" : "M"}${coordinate}`);
      dots.push(`M${coordinate}h0`);
      previous = {time, sample};
    }
    return {segments: segments.join(""), dots: dots.join("")};
  }

  function createPlot(lane) {
    const figure = node("figure", "", {class: "monitor-chart"});
    const caption = node("figcaption", `${lane.title}（${lane.unit}）`);
    const legend = node("div", "", {class: "monitor-legend"});
    const stage = node("div", "", {class: "netlab-chart-stage"});
    stage.style.position = "relative";
    const svg = shape("svg", {class: "netlab-chart-svg", "data-lane": lane.id, role: "group", tabindex: "0",
      "aria-label": `${lane.title}，方向键查看样本，回车固定，Esc 取消选段`});
    Object.assign(svg.style, {width: "100%", height: "auto", touchAction: "pan-y pinch-zoom"});
    const graphics = shape("g", {"aria-hidden": "true"});
    const area = shape("rect", {class: "netlab-chart-plot-area", fill: "transparent", stroke: "none", "pointer-events": "all"});
    const axisHit = shape("rect", {class: "netlab-chart-time-axis", fill: "transparent", stroke: "none",
      "pointer-events": "all", tabindex: "0", role: "group", "aria-label": `${lane.title}时间轴，拖动或按左右方向键平移`});
    axisHit.style.cursor = "grab";
    area.style.cursor = "crosshair";
    const tooltip = node("div", "", {class: "netlab-chart-tooltip", "aria-label": "图中样本详情"});
    Object.assign(tooltip.style, {
      position: "absolute", zIndex: "3", boxSizing: "border-box", width: "max-content", maxWidth: "min(26rem, calc(100% - 8px))",
      backgroundColor: "#122a33", color: "#f8fbfb", border: "1px solid #7fabae", borderRadius: "8px",
      boxShadow: "0 5px 18px #10262b66", padding: "8px 11px", fontSize: ".91rem", lineHeight: "1.4",
      overflowWrap: "anywhere", pointerEvents: "none"
    });
    const tooltipText = node("div");
    const close = node("button", "关闭", {type: "button", "aria-label": "关闭图中固定点"});
    Object.assign(close.style, {marginTop: "5px", backgroundColor: "#f8fbfb", color: "#122a33",
      border: "1px solid #bad2d3", pointerEvents: "auto"});
    tooltip.append(tooltipText, close);
    tooltip.hidden = true;
    svg.append(graphics, area, axisHit);
    stage.append(svg, tooltip);
    figure.append(caption, legend, stage);
    return {lane, figure, legend, svg, graphics, area, axisHit, tooltip, tooltipText, close};
  }

  function pauseSpans(points, events, lane, end) {
    if (lane.kind !== "active") return [];
    const paused = new Map(points.map(({time, sample}) => [time, statusKind(rowStatus(sample, lane)) === "pause"]));
    for (const {time, sample} of events) {
      if (["quick_pause", "budget"].includes(eventKind(sample))) paused.set(time, true);
    }
    let first = null;
    const spans = [];
    for (const [time, isPaused] of [...paused].sort(([left], [right]) => left - right)) {
      if (isPaused) {
        if (first === null) first = time;
      } else if (first !== null) {
        spans.push([first, time]);
        first = null;
      }
    }
    if (first !== null) spans.push([first, end]);
    return spans;
  }

  function drawPlot(plot, bounds, events, points, width, font, enabled, context, window) {
    const {svg, lane, graphics, axisHit, area} = plot;
    const [start, end] = bounds;
    const series = lane.series.filter(([key]) => enabled.has(key));
    const maximum = points.reduce((peak, {sample}) => Math.max(peak,
      ...series.map(([key]) => measured(sample[key]) ? sample[key] : 0)), 0);
    const axis = niceAxis(maximum, lane.fallback);
    const labelLength = Math.max(...axis.ticks.map((tick) => number.format(tick).length));
    const left = Math.max(54, labelLength * font * .63 + 14), right = width - 12;
    const top = 25, bottom = lane.id === "gateway" ? 112 : 143, height = bottom + font * 2.45;
    const x = (time) => left + (time - start) * (right - left) / (end - start);
    const y = (value) => bottom - value * (bottom - top) / axis.max;
    const elements = [];
    const line = (x1, y1, x2, y2, stroke, extra = {}) => shape("line",
      {x1, y1, x2, y2, stroke, "stroke-width": 1, ...extra});

    svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
    svg.dataset.rangeStart = new Date(start).toISOString();
    svg.dataset.rangeEnd = new Date(end).toISOString();
    const place = (element, attrs) => {
      for (const [key, value] of Object.entries(attrs)) element.setAttribute(key, value);
    };
    place(area, {x: left, y: 0, width: right - left, height: bottom});
    place(axisHit, {x: left, y: bottom, width: right - left, height: height - bottom});
    elements.push(shape("rect", {x: left, y: bottom, width: right - left, height: height - bottom,
      fill: "#edf3f3", stroke: "none"}));
    for (const [from, to] of pauseSpans(points, events, lane, end)) {
      elements.push(shape("rect", {x: x(from), y: top, width: Math.max(1, x(to) - x(from)), height: bottom - top,
        fill: "#c9d8e1", stroke: "none", opacity: ".8", "data-status": "pause-band"}));
    }
    for (const value of axis.ticks) {
      elements.push(line(left, y(value), right, y(value), "#d7e2e3"));
      elements.push(shape("text", {x: left - 7, y: y(value) + font * .3, "text-anchor": "end", fill: "#4e666d",
        "font-size": font, stroke: "none"}, number.format(value)));
    }
    const timeLabel = end - start < 3600000 ? localClock : localShortDate;
    const ticks = timeTicks(start, end, Math.max(2, Math.floor((right - left) / (font * (timeLabel === localClock ? 6 : 9)))));
    ticks.forEach((time, index) => {
      elements.push(line(x(time), bottom, x(time), bottom + 4, "#9eb5ba"));
      elements.push(shape("text", {x: x(time), y: bottom + font * 1.5,
        "text-anchor": index === 0 ? "start" : index === ticks.length - 1 ? "end" : "middle",
        "font-size": font, fill: "#4e666d", stroke: "none"}, timeLabel.format(time)));
    });
    for (const {time, sample} of events) {
      const xpos = x(time), abnormal = abnormalEvents.has(eventKind(sample));
      if (abnormal) {
        elements.push(line(xpos, top, xpos, bottom, "#a85110", {"stroke-dasharray": "3 3", opacity: ".82"}));
        elements.push(shape("path", {d: `M${xpos} 12v-10l7 3-7 3`, stroke: "#a85110",
          "stroke-width": 1.5, fill: "#d98c48", "data-event": "abnormal"}));
      } else {
        elements.push(shape("circle", {cx: xpos, cy: 6, r: 3.25, fill: "#fff", stroke: "#5e747d",
          "stroke-width": 1.5, "data-event": "ordinary"}));
      }
    }
    const interrupted = events.filter(({sample}) => {
      const kind = eventKind(sample);
      return ["gap", "interrupted", "context_changed"].includes(kind) ||
        (lane.kind === "active" && ["quick_pause", "budget"].includes(kind));
    }).map(({time}) => time);
    for (const [key, label, color, dash] of series) {
      const {segments, dots} = segmentPath(points, lane, key, x, y, context, window, interrupted);
      if (!segments) continue;
      elements.push(shape("path", {d: segments, "data-series": key, "aria-label": label,
        stroke: color, "stroke-width": 2, fill: "none", ...(dash ? {"stroke-dasharray": dash} : {})}));
      elements.push(shape("path", {d: dots, stroke: color, "stroke-width": 4, "stroke-linecap": "round", fill: "none"}));
    }
    for (const {time, sample} of points) {
      const status = statusKind(rowStatus(sample, lane));
      if (!status) continue;
      const xpos = x(time), yStatus = 16;
      const symbols = {
        failure: [`M${xpos - 3} ${yStatus - 3}l6 6m0-6-6 6`, "#9f2935"],
        missing: [`M${xpos - 3} ${yStatus - 3}h6v6h-6z`, "#62777b"],
        pause: [`M${xpos - 2} ${yStatus - 3}v6m4-6v6`, "#466478"]
      };
      const [d, stroke] = symbols[status];
      elements.push(shape("path", {d, stroke, fill: "none", "data-status": status, "stroke-width": 1.65}));
      if (status === "failure") {
        for (const [key] of series) {
          if (!measured(sample[key])) continue;
          elements.push(shape("circle", {cx: xpos, cy: y(sample[key]), r: 4, stroke, fill: "#fff", "stroke-width": 1.65}));
        }
      }
    }
    const empty = !points.length || !points.some(({sample}) => series.some(([key]) => measured(sample[key])));
    if (empty) elements.push(shape("text", {x: (left + right) / 2, y: (top + bottom) / 2,
      "text-anchor": "middle", "font-size": font, fill: "#4e666d", stroke: "none"},
    series.length ? "所选时段暂无有效样本" : "当前指标均已隐藏"));
    plot.range = shape("rect", {x: left, y: top, width: 0, height: bottom - top, fill: "#0c625c", opacity: ".17",
      stroke: "none", visibility: "hidden", "pointer-events": "none"});
    plot.draftLines = ["start", "end"].map((edge) => line(left, 0, left, bottom, "#0c625c", {
      class: "netlab-chart-draft-line", "data-edge": edge, visibility: "hidden", "stroke-width": 2, "pointer-events": "none"
    }));
    plot.cursor = line(left, top - 5, left, bottom, "#172e35", {visibility: "hidden", "pointer-events": "none"});
    plot.cursorDot = shape("circle", {cx: left, cy: top, r: 4.5, fill: "#fff", stroke: "#172e35",
      "stroke-width": 2, visibility: "hidden", "pointer-events": "none"});
    graphics.replaceChildren(...elements, plot.range, ...plot.draftLines, plot.cursor, plot.cursorDot);
    Object.assign(plot, {width, height, left, right, top, bottom, x, y, series, times: timesFor(points, events)});
  }

  function detailRows(entries) {
    const rows = [];
    for (const point of entries.points) {
      if (point.kind === "passive") {
        rows.push(`网卡${point.interface_name ? " " + point.interface_name : ""}：${statusText[point.status] || point.status || "未记录"}`,
          `接收 ${formatValue(point.rx_mbps, "Mbps")}，发送 ${formatValue(point.tx_mbps, "Mbps")}`);
      } else {
        rows.push(`HTTPS：${statusText[point.status] || point.status || "未记录"}`,
          `首字节 ${formatValue(point.ttfb_ms, "ms")}，总耗时 ${formatValue(point.total_ms, "ms")}`,
          `网关：${point.gateway_result_label || statusText[rowStatus(point, lanes[2])] || "已记录"}，RTT ${formatValue(point.rtt_ms, "ms")}`);
      }
      if (point.reason) rows.push(String(point.reason));
      if (point.bucket) {
        const {start_utc, end_utc, count} = point.bucket;
        if (Number.isFinite(dateMs(start_utc)) && Number.isFinite(dateMs(end_utc))) {
          rows.push(`聚合代表样本。区间 ${localClock.format(dateMs(start_utc))}–${localClock.format(dateMs(end_utc))}，${count ?? "未知"} 条记录`);
          for (const lane of lanes.filter((lane) => lane.kind === point.kind)) {
            for (const [key, label] of lane.series) {
              const minimum = point.bucket.min?.[key], maximum = point.bucket.max?.[key];
              if (measured(minimum) && measured(maximum)) {
                rows.push(`区间${label} ${formatValue(minimum, lane.unit)} 至 ${formatValue(maximum, lane.unit)}`);
              }
            }
          }
        }
      }
    }
    for (const event of entries.events) rows.push(`${eventText[eventKind(event)] || eventKind(event) || "事件"}${event.detail ? "："+event.detail : ""}`);
    return rows;
  }

  const mounted = new WeakMap();

  function mount(host, data, {onRange, restore} = {}) {
    if (mounted.has(host)) {
      const controller = mounted.get(host);
      controller.update(data);
      return controller;
    }

    let source, points, events, basis, initialBasis, full, plotsBounds, entries = new Map();
    let picked = restore?.picked || null, zoom = restore?.zoom || null;
    let draft = Array.isArray(restore?.draft) ? [...restore.draft] : [null, null];
    let visibleLane = restore?.visibleLane || "all";
    let edgeMode = null, down = null, panPreview = null, cursorPlot = null, scheduled = false;
    const enabled = new Set(restore?.enabled || lanes.flatMap(({series}) => series.map(([key]) => key)));
    const dates = node("p", "", {class: "hint netlab-chart-range-label"});
    const controls = node("div", "", {class: "actions netlab-chart-controls"});
    const timeControls = node("div", "", {class: "actions netlab-chart-time-controls"});
    const output = node("output", "", {class: "hint", "aria-live": "off"});
    const draftNote = node("p", "", {class: "hint netlab-chart-draft-status", "aria-live": "polite"});
    draftNote.style.minHeight = "1.5em";
    const eventList = node("select", "", {"aria-label": "定位事件"});
    const laneSelect = node("select", "", {"aria-label": "显示图表"});
    const guide = node("p", "三图共享时间轴。拖动图内选段，拖动下方时间轴平移。", {class: "hint"});
    const root = node("div", "", {class: "netlab-monitor-charts stack"});
    const plots = lanes.map(createPlot);
    let width = 0;
    for (const group of [controls, timeControls]) {
      Object.assign(group.style, {display: "flex", flexWrap: "wrap", gap: ".45rem", alignItems: "center"});
    }
    const labelControl = (name, field, group) => {
      const label = node("label", name);
      label.style.maxWidth = "100%";
      field.style.maxWidth = "100%";
      label.append(document.createTextNode(" "), field);
      group.append(label);
    };
    const button = (title, click, group = controls) => {
      const element = node("button", title, {type: "button", class: "button secondary"});
      element.addEventListener("click", click);
      group.append(element);
      return element;
    };

    laneSelect.append(node("option", "全部三图", {value: "all"}), ...lanes.map(({id, title}) => node("option", title, {value: id})));
    if (![...laneSelect.options].some((option) => option.value === visibleLane)) visibleLane = "all";
    laneSelect.value = visibleLane;
    laneSelect.addEventListener("change", () => {
      visibleLane = laneSelect.value;
      render();
    });
    labelControl("显示图表", laneSelect, controls);

    const modes = ["设为起点", "设为终点"].map((name, index) => button(name, () => {
      if (picked && inRange(picked.time)) draft[index] = Math.round(picked.time);
      edgeMode = edgeMode === index ? null : index;
      highlight();
    }, timeControls));
    const fields = ["起点时间", "终点时间"].map((name, index) => {
      const field = node("input", "", {type: "datetime-local", step: 1, "aria-label": name});
      labelControl(name, field, timeControls);
      field.addEventListener("change", () => {
        const value = dateMs(field.value);
        if (field.value && (!Number.isFinite(value) || value < full[0] || value > full[1])) {
          field.setAttribute("aria-invalid", "true");
          draftNote.textContent = "请输入监测会话范围内的本地时间。";
          return;
        }
        field.removeAttribute("aria-invalid");
        draft[index] = Number.isFinite(value) ? value : null;
        edgeMode = null;
        highlight();
      });
      return field;
    });
    const zoomButton = button("放大选段", () => {
      if (document.activeElement === fields[0] || document.activeElement === fields[1]) document.activeElement.blur();
      if (!draftReady()) return;
      const range = [...draft];
      clearDraft(false);
      commit(range);
    });
    const cancelButton = button("取消选段", () => clearDraft());
    const resetButton = button("恢复时间范围", () => {
      if (!zoom && !(onRange && source.window?.anchor === "clip")) return;
      zoom = null;
      render();
      onRange?.(null);
    });
    const clearButton = button("关闭固定点", clearPoint);

    eventList.addEventListener("change", () => {
      if (eventList.value) setPicked(Number(eventList.value), cursorPlot || plots.find((plot) => !plot.figure.hidden), true);
    });
    controls.append(eventList);
    root.append(dates, guide, controls, timeControls, draftNote, ...plots.map(({figure}) => figure), output);
    host.replaceChildren(root);

    for (const plot of plots) {
      const {lane, legend} = plot;
      plot.close.addEventListener("click", () => {
        clearPoint();
        plot.svg.focus({preventScroll: true});
      });
      for (const [key, label, color, dash] of lane.series) {
        const toggle = node("input", "", {type: "checkbox", "aria-label": label});
        toggle.checked = enabled.has(key);
        const name = node("span", `${dash ? "┄" : "━"} ${label}`);
        name.style.color = color;
        labelControl("", toggle, legend);
        toggle.after(name);
        toggle.addEventListener("change", () => {
          if (toggle.checked) enabled.add(key);
          else enabled.delete(key);
          render();
        });
      }
      const markers = [["× 失败", "#9f2935"], ["□ 未测", "#62777b"], ["Ⅱ 暂停", "#466478"],
        ["⚑ 异常", "#a85110"], ["○ 其他事件", "#5e747d"]];
      for (const [name, color] of markers) {
        const symbol = node("span", name, {class: "netlab-chart-status-legend"});
        Object.assign(symbol.style, {color, marginInlineEnd: ".5em", whiteSpace: "nowrap"});
        legend.append(symbol);
      }
    }

    function sameRange(left, right) {
      return left && right && left[0] === right[0] && left[1] === right[1];
    }

    function boundedRange(range) {
      const duration = Math.min(range[1] - range[0], full[1] - full[0]);
      const start = Math.round(clamp(range[0], full[0], full[1] - duration));
      return [start, Math.round(start + duration)];
    }

    function commit(range) {
      const chosen = boundedRange(range);
      if (chosen[1] <= chosen[0]) return;
      if (sameRange(chosen, plotsBounds)) { render(); return; }
      zoom = chosen;
      render();
      onRange?.({start_utc: new Date(chosen[0]).toISOString(), end_utc: new Date(chosen[1]).toISOString()});
    }

    function clearDraft(repaint = true) {
      draft = [null, null];
      edgeMode = null;
      for (const field of fields) {
        field.value = "";
        field.removeAttribute("aria-invalid");
      }
      if (repaint) highlight();
    }

    function clearPoint() {
      picked = null;
      highlight(true);
    }

    function inRange(time) {
      return Number.isFinite(time) && plotsBounds && time >= plotsBounds[0] && time <= plotsBounds[1];
    }

    function draftReady() {
      return draft.every(Number.isFinite) && draft[1] - draft[0] >= 1000 &&
        draft.every((time) => time >= full[0] && time <= full[1]) &&
        fields.every((field) => !field.hasAttribute("aria-invalid"));
    }

    function positionTooltip(plot) {
      const tooltip = plot.tooltip;
      const point = picked.rows.points.find((sample) => plot.lane.kind === sample.kind);
      const key = point && plot.series.find(([id]) => measured(point[id]))?.[0];
      const y = key ? plot.y(point[key]) : plot.top;
      const ratio = plot.svg.getBoundingClientRect().width / plot.width;
      const position = plot.x(picked.time) * ratio;
      tooltip.hidden = false;
      const section = node("strong", `${localStamp.format(picked.time)}${picked.pin ? " · 已固定" : ""}`);
      const values = detailRows({...picked.rows, events: []});
      const details = values.map((value) => node("div", value));
      const eventLines = detailRows({points: [], events: picked.rows.events});
      if (eventLines.length > 1) {
        const group = node("details");
        group.style.pointerEvents = picked.pin ? "auto" : "none";
        group.open = plot.tooltipText.querySelector("details")?.open || false;
        group.append(node("summary", `同刻 ${eventLines.length} 条事件`), ...eventLines.map((value) => node("div", value)));
        details.push(group);
      } else if (eventLines.length) details.push(node("div", eventLines[0]));
      const keyValue = `${picked.time}:${picked.pin}:${values.join("|")}:${eventLines.join("|")}`;
      if (plot.tooltipValue !== keyValue) {
        plot.tooltipValue = keyValue;
        plot.tooltipText.replaceChildren(section, ...details);
      }
      plot.close.hidden = !picked.pin;
      const maxLeft = plot.width * ratio - tooltip.offsetWidth - 4;
      tooltip.style.left = `${Math.max(4, position + 12 <= maxLeft ? position + 12 : Math.min(maxLeft, position - tooltip.offsetWidth - 12))}px`;
      tooltip.style.top = `${Math.max(3, Math.min(plot.height * ratio - tooltip.offsetHeight, y * ratio - 8))}px`;
      return y;
    }

    function highlight(announce = false) {
      if (!plotsBounds) return;
      const selectedTime = picked?.time;
      const visiblePoint = picked && inRange(selectedTime);
      const ready = draftReady();
      const activeTooltip = visiblePoint && (cursorPlot && !cursorPlot.figure.hidden ? cursorPlot : plots.find((plot) => !plot.figure.hidden));
      zoomButton.disabled = !ready;
      cancelButton.disabled = !draft.some(Number.isFinite) && edgeMode === null && !fields.some((field) => field.hasAttribute("aria-invalid"));
      resetButton.disabled = !zoom && !(onRange && source.window?.anchor === "clip");
      clearButton.disabled = !picked?.pin;
      for (let index = 0; index < fields.length; index++) {
        const field = fields[index];
        field.min = localInput(full[0]);
        field.max = localInput(full[1]);
        if (document.activeElement !== field && !field.hasAttribute("aria-invalid")) {
          const formatted = Number.isFinite(draft[index]) ? localInput(draft[index]) : "";
          if (field.value !== formatted) field.value = formatted;
        }
        modes[index].setAttribute("aria-pressed", String(edgeMode === index));
      }
      if (!fields.some((field) => field.hasAttribute("aria-invalid"))) {
        const edges = [];
        if (edgeMode !== null) edges.push(`在图内点选${edgeMode ? "终点" : "起点"}`);
        else if (ready) edges.push(`已选 ${number.format((draft[1] - draft[0]) / 1000)} 秒`);
        else if (draft.every(Number.isFinite)) edges.push("终点须在起点之后至少 1 秒，且都在会话内");
        else if (draft.some(Number.isFinite)) edges.push(`请设置${draft[0] === null ? "起点" : "终点"}`);
        draftNote.setAttribute("aria-live", down?.moved ? "off" : "polite");
        draftNote.textContent = edges.join("　");
        draftNote.hidden = false;
      } else draftNote.hidden = false;
      for (const plot of plots) {
        if (!plot.cursor) continue;
        plot.cursor.setAttribute("visibility", visiblePoint ? "visible" : "hidden");
        plot.cursorDot.setAttribute("visibility", activeTooltip === plot ? "visible" : "hidden");
        if (visiblePoint) {
          const x = plot.x(selectedTime);
          plot.cursor.setAttribute("x1", x);
          plot.cursor.setAttribute("x2", x);
          plot.cursor.setAttribute("stroke-width", picked.pin ? 2 : 1);
          if (activeTooltip === plot) {
            plot.cursorDot.setAttribute("cx", x);
            plot.cursorDot.setAttribute("cy", positionTooltip(plot));
          } else plot.tooltip.hidden = true;
        } else plot.tooltip.hidden = true;
        for (let index = 0; index < draft.length; index++) {
          const line = plot.draftLines[index], time = draft[index];
          line.setAttribute("visibility", inRange(time) ? "visible" : "hidden");
          if (inRange(time)) {
            line.setAttribute("x1", plot.x(time));
            line.setAttribute("x2", plot.x(time));
          }
        }
        const from = Math.max(plotsBounds[0], Math.min(...draft)), to = Math.min(plotsBounds[1], Math.max(...draft));
        plot.range.setAttribute("visibility", ready && to > from ? "visible" : "hidden");
        if (ready && to > from) {
          plot.range.setAttribute("x", plot.x(from));
          plot.range.setAttribute("width", plot.x(to) - plot.x(from));
        }
      }
      Object.assign(output.style, picked && !visiblePoint
        ? {position: "static", clipPath: "none", width: "auto", height: "auto", overflow: "visible"}
        : {position: "absolute", clipPath: "inset(50%)", width: "1px", height: "1px", overflow: "hidden"});
      output.setAttribute("aria-live", announce ? "polite" : "off");
      output.textContent = picked ? [
        `${localStamp.format(selectedTime)}${picked.pin ? "（已固定）" : ""}`,
        ...detailRows(picked.rows), ...(!inRange(selectedTime) ? ["该样本在当前显示范围之外"] : [])
      ].join("　") : "悬停、点按或用方向键查看样本，按回车固定。";
    }

    function setPicked(time, plot, pin = false, announce = false) {
      if (time !== null && entries.has(time)) {
        picked = {time, pin, hover: !pin && !announce, rows: entries.get(time), lane: plot?.lane.id};
        cursorPlot = plot;
      }
      highlight(pin || announce);
    }

    function positionAt(plot, event, bounds = plotsBounds) {
      const rect = plot.svg.getBoundingClientRect();
      const position = ((event.clientX - rect.left) / rect.width * plot.width - plot.left) / (plot.right - plot.left);
      return bounds[0] + clamp(position, 0, 1) * (bounds[1] - bounds[0]);
    }

    function renderSoon() {
      if (scheduled) return;
      scheduled = true;
      requestAnimationFrame(() => { scheduled = false; render(); });
    }

    for (const plot of plots) {
      const {svg, axisHit, area} = plot;
      svg.addEventListener("pointerdown", (event) => {
        if (!event.isPrimary || event.button !== 0 || (event.target !== axisHit && event.target !== area)) return;
        const bounds = [...plotsBounds], rect = svg.getBoundingClientRect();
        down = {plot, x: event.clientX, mode: event.target === axisHit ? "pan" : "select", bounds,
          time: positionAt(plot, event, bounds), width: (plot.right - plot.left) * rect.width / plot.width,
          moved: false, draft: [...draft], edgeMode};
        (event.target === axisHit ? axisHit : svg).focus({preventScroll: true});
        svg.setPointerCapture(event.pointerId);
      });
      svg.addEventListener("pointermove", (event) => {
        if (!event.isPrimary) return;
        if (down?.plot === plot) {
          down.moved ||= Math.abs(event.clientX - down.x) >= 5;
          if (!down.moved) return;
          if (down.mode === "pan") {
            const delta = (down.x - event.clientX) / down.width * (down.bounds[1] - down.bounds[0]);
            panPreview = boundedRange(down.bounds.map((time) => time + delta));
            renderSoon();
          } else {
            const delta = (event.clientX - down.x) / down.width * (down.bounds[1] - down.bounds[0]);
            const end = clamp(down.time + delta, ...down.bounds);
            draft = [Math.round(down.time), Math.round(end)].sort((a, b) => a - b);
            edgeMode = null;
            highlight();
          }
          return;
        }
        if (!picked?.pin && event.pointerType !== "touch" && event.target === area) {
          const pointer = positionAt(plot, event), time = nearest(plot.times, pointer);
          if (time !== null && Math.abs(plot.x(time) - plot.x(pointer)) <= 16) setPicked(time, plot);
          else if (picked?.hover) clearPoint();
        }
      });
      svg.addEventListener("pointerleave", () => {
        if (!down && picked?.hover) clearPoint();
      });
      svg.addEventListener("pointerup", (event) => {
        if (down?.plot !== plot) return;
        const finished = down;
        down = null;
        if (finished.mode === "pan") {
          const range = panPreview;
          panPreview = null;
          if (range && !sameRange(range, finished.bounds)) {
            plotsBounds = finished.bounds;
            commit(range);
          } else render();
          return;
        }
        if (finished.moved) { highlight(); return; }
        const time = positionAt(plot, event);
        if (edgeMode !== null) {
          draft[edgeMode] = Math.round(time);
          edgeMode = null;
          highlight();
        } else {
          const sample = nearest(plot.times, time);
          if (sample !== null && Math.abs(plot.x(sample) - plot.x(time)) <= 24) setPicked(sample, plot, true);
        }
      });
      svg.addEventListener("pointercancel", () => {
        if (down?.mode === "select" && down.moved) {
          draft = down.draft;
          edgeMode = down.edgeMode;
        }
        down = null;
        if (panPreview) { panPreview = null; render(); }
        else highlight();
      });
      axisHit.addEventListener("keydown", (event) => {
        if (!["ArrowLeft", "ArrowRight"].includes(event.key)) return;
        event.preventDefault();
        event.stopPropagation();
        const delta = (plotsBounds[1] - plotsBounds[0]) * (event.shiftKey ? .5 : .2) * (event.key === "ArrowLeft" ? -1 : 1);
        commit(plotsBounds.map((time) => time + delta));
      });
      svg.addEventListener("keydown", (event) => {
        const {times} = plot;
        if (!times.length || !["ArrowLeft", "ArrowRight", "Home", "End", "Enter"].includes(event.key)) return;
        event.preventDefault();
        const closest = times.indexOf(nearest(times, picked?.time ?? times[0]));
        if (event.key === "Enter") setPicked(times[closest], plot, true);
        else {
          const index = event.key === "Home" ? 0 : event.key === "End" ? times.length - 1
            : clamp(closest + (event.key === "ArrowLeft" ? -1 : 1), 0, times.length - 1);
          setPicked(times[index], plot, false, true);
        }
      });
    }

    root.addEventListener("keydown", (event) => {
      if (event.key === "Escape") { event.preventDefault(); clearDraft(); }
    });

    function render() {
      if (!basis) return;
      plotsBounds = panPreview || (zoom && boundedRange(zoom)) || basis;
      const window = source.window || {};
      const aggregation = window.aggregated ? `　每 ${window.bucket_seconds} 秒聚合，保留代表点与极值。` +
        (!onRange ? " 离线报告可放大随附样本。" : "") : "";
      dates.textContent = `本地时间 ${localStamp.format(plotsBounds[0])} 至 ${localStamp.format(plotsBounds[1])}${aggregation}`;
      const font = Math.max(11, Math.round(parseFloat(getComputedStyle(host).fontSize || 16) * .82));
      for (const plot of plots) {
        plot.figure.hidden = visibleLane !== "all" && plot.lane.id !== visibleLane;
        drawPlot(plot, plotsBounds, events.filter(({time}) => inRange(time)),
          points.filter(({time, sample}) => sample.kind === plot.lane.kind && inRange(time)),
          width || Math.max(275, Math.round(host.getBoundingClientRect().width) || 720), font, enabled,
          source.selected?.context || source.selected || {}, window);
      }
      highlight();
    }

    function update(next) {
      const selectedId = next.selected?.id ?? null, oldId = source?.selected?.id ?? restore?.selectedId ?? null;
      const changed = (source || restore) && oldId !== selectedId;
      if (changed) {
        picked = zoom = initialBasis = panPreview = null;
        clearDraft(false);
      }
      const previousWindow = source?.window;
      source = next;
      const timed = (samples) => (samples || []).map((sample) => ({sample, time: dateMs(sample.utc)}))
        .filter(({time}) => Number.isFinite(time)).sort((left, right) => left.time - right.time);
      points = timed(next.points);
      events = timed(next.events);
      const times = timesFor(points, events);
      const start = dateMs(next.window?.start_utc), end = dateMs(next.window?.end_utc);
      const first = Number.isFinite(start) ? start : times[0], last = Number.isFinite(end) ? end : times.at(-1);
      const nextBasis = Number.isFinite(first) && Number.isFinite(last) ? [first, Math.max(first + 1, last)] : null;
      if (!changed && onRange && nextBasis && basis && previousWindow) {
        const nextWindow = next.window || {};
        if (previousWindow.event_id !== nextWindow.event_id ||
            (previousWindow.anchor === "clip" && nextWindow.anchor && nextWindow.anchor !== "clip") ||
            (sameRange(basis, zoom) && !sameRange(basis, nextBasis))) zoom = null;
      }
      basis = nextBasis;
      if (basis && !initialBasis) initialBasis = basis;
      const sessionStart = dateMs(next.window?.session_start_utc), sessionEnd = dateMs(next.window?.session_end_utc);
      full = Number.isFinite(sessionStart) && Number.isFinite(sessionEnd) && sessionEnd > sessionStart
        ? [sessionStart, sessionEnd] : initialBasis;
      entries = new Map();
      for (const [key, values] of [["points", points], ["events", events]]) {
        for (const {time, sample} of values) {
          if (!entries.has(time)) entries.set(time, {points: [], events: []});
          entries.get(time)[key].push(sample);
        }
      }
      if (picked && entries.has(picked.time)) picked.rows = entries.get(picked.time);
      else if (picked && !picked.pin) picked = null;
      if (picked) cursorPlot = plots.find((plot) => plot.lane.id === picked.lane) || cursorPlot;
      if (document.activeElement !== eventList) {
        const selectedEvent = eventList.value;
        eventList.replaceChildren(node("option", "定位事件", {value: ""}), ...events.map(({time, sample}) =>
          node("option", `${localClock.format(time)}　${eventText[eventKind(sample)] || eventKind(sample) || "事件"}`, {value: time})));
        if ([...eventList.options].some((option) => option.value === selectedEvent)) eventList.value = selectedEvent;
      }
      eventList.disabled = !events.length;
      dates.textContent = "所选时段暂无可显示的监测样本。";
      for (const plot of plots) plot.figure.hidden = !basis;
      guide.hidden = controls.hidden = timeControls.hidden = draftNote.hidden = output.hidden = !basis;
      if (basis) render();
    }

    if (window.ResizeObserver) {
      let previousFont;
      const resize = new ResizeObserver(([record]) => {
        const measuredWidth = Math.round(record.contentRect.width);
        const fontScale = getComputedStyle(host).fontSize;
        if (measuredWidth < 200 || (width === measuredWidth && previousFont === fontScale)) return;
        width = measuredWidth;
        previousFont = fontScale;
        render();
      });
      resize.observe(host);
    }
    const controller = {
      update,
      resetRange() {
        zoom = panPreview = down = null;
        clearDraft(false);
        render();
      },
      capture: () => ({picked, zoom, draft: [...draft], visibleLane, enabled: [...enabled],
        selectedId: source?.selected?.id ?? null})
    };
    mounted.set(host, controller);
    update(data);
    return controller;
  }

  window.NetLabMonitorCharts = {mount, niceAxis, timeTicks};
  function mountOffline() {
    const source = document.getElementById("monitor-chart-data");
    const host = document.querySelector("[data-monitor-chart]");
    if (source && host) mount(host, JSON.parse(source.textContent));
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", mountOffline, {once: true});
  else mountOffline();
})();
