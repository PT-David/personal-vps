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

  function niceAxis(maximum, fallback) {
    const target = (maximum || fallback) / 4;
    const scale = 10 ** Math.floor(Math.log10(target));
    const step = scale * [1, 2, 2.5, 5, 10].find((value) => value * scale >= target);
    const count = Math.ceil((maximum || fallback) / step);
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
    const svg = shape("svg", {class: "netlab-chart-svg", role: "group", tabindex: "0",
      "aria-label": `${lane.title}，按方向键选择样本，回车固定`});
    svg.style.width = "100%";
    svg.style.height = "auto";
    figure.append(caption, legend, svg);
    return {lane, figure, legend, svg};
  }

  function drawPlot(plot, bounds, events, points, width, font, enabled, context, window) {
    const {svg, lane} = plot;
    const [start, end] = bounds;
    const series = lane.series.filter(([key]) => enabled.has(key));
    const maximum = points.reduce((peak, {sample}) => Math.max(peak,
      ...series.map(([key]) => measured(sample[key]) ? sample[key] : 0)), 0);
    const axis = niceAxis(maximum, lane.fallback);
    const labelLength = Math.max(...axis.ticks.map((tick) => number.format(tick).length));
    const left = Math.max(45, labelLength * font * .63 + 14), right = width - 12;
    const top = 25, bottom = lane.id === "gateway" ? 112 : 143, height = bottom + font * 2.1;
    const x = (time) => left + (time - start) * (right - left) / (end - start);
    const y = (value) => bottom - value * (bottom - top) / axis.max;
    const elements = [];
    const line = (x1, y1, x2, y2, stroke, extra = {}) => shape("line",
      {x1, y1, x2, y2, stroke, "stroke-width": 1, ...extra});

    svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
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
    for (const {time} of events) {
      const xpos = x(time);
      elements.push(line(xpos, top, xpos, bottom, "#966624", {"stroke-dasharray": "2 4", opacity: ".65"}));
      elements.push(shape("path", {d: `M${xpos} 3l4 4-4 4-4-4z`, fill: "#966624", stroke: "none"}));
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
        pause: [`M${xpos - 2} ${yStatus - 3}v6m4-6v6`, "#855002"]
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
    plot.range = shape("rect", {x: left, y: top, width: 0, height: bottom - top, fill: "#0c625c", opacity: ".14",
      stroke: "none", visibility: "hidden", "pointer-events": "none"});
    plot.cursor = line(left, top - 5, left, bottom, "#172e35", {visibility: "hidden", "pointer-events": "none"});
    svg.replaceChildren(...elements, plot.range, plot.cursor);
    Object.assign(plot, {width, left, right, x, times: timesFor(points, events)});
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

    let source, points, events, basis, plotsBounds, entries = new Map();
    let picked = restore?.picked || null, zoom = restore?.zoom || null;
    let leftEdge = null, rightEdge = null, dragging = null, down = null;
    const enabled = new Set(restore?.enabled || lanes.flatMap(({series}) => series.map(([key]) => key)));
    const dates = node("p", "", {class: "hint"});
    const controls = node("div", "", {class: "actions"});
    const output = node("output", "", {class: "hint", "aria-live": "off"});
    const eventList = node("select", "", {"aria-label": "定位事件"});
    const root = node("div", "", {class: "netlab-monitor-charts stack"});
    const plots = lanes.map(createPlot);
    let width = 0;
    const button = (text, click) => {
      const element = node("button", text, {type: "button", class: "button secondary"});
      element.addEventListener("click", click);
      controls.append(element);
      return element;
    };

    const startButton = button("设为起点", () => { leftEdge = picked.time; highlight(); });
    const endButton = button("设为终点", () => { rightEdge = picked.time; highlight(); });
    const zoomButton = button("放大选段", () => {
      zoom = [Math.min(leftEdge, rightEdge), Math.max(leftEdge, rightEdge)];
      leftEdge = rightEdge = null;
      render();
      onRange?.({start_utc: new Date(zoom[0]).toISOString(), end_utc: new Date(zoom[1]).toISOString()});
    });
    const resetButton = button("恢复时间范围", () => {
      if (!zoom && leftEdge === null && rightEdge === null) return;
      zoom = null;
      leftEdge = rightEdge = null;
      render();
      onRange?.(null);
    });
    const clearButton = button("清除样本定位", () => { picked = null; highlight(true); });

    controls.append(eventList);
    eventList.addEventListener("change", () => {
      if (eventList.value) setPicked(Number(eventList.value), true);
    });
    root.append(dates, controls, output, ...plots.map(({figure}) => figure));
    host.replaceChildren(root);

    for (const {lane, legend} of plots) {
      for (const [key, label, color, dash] of lane.series) {
        const toggle = node("input", "", {type: "checkbox"});
        toggle.checked = enabled.has(key);
        const name = node("span", `${dash ? "┄" : "━"} ${label}`);
        name.style.color = color;
        const control = node("label");
        control.append(toggle, name);
        toggle.addEventListener("change", () => {
          if (toggle.checked) enabled.add(key);
          else enabled.delete(key);
          render();
        });
        legend.append(control);
      }
      legend.append(node("span", "× 失败　□ 未测　Ⅱ 暂停　◆ 事件"));
    }

    function inRange(time) {
      return time >= plotsBounds[0] && time <= plotsBounds[1];
    }

    function highlight(announce = false) {
      const selectedTime = picked?.time;
      const rangeReady = leftEdge !== null && rightEdge !== null && Math.abs(leftEdge - rightEdge) >= 1000;
      startButton.disabled = endButton.disabled = !picked || !inRange(selectedTime);
      zoomButton.disabled = !rangeReady;
      resetButton.disabled = !zoom && leftEdge === null && rightEdge === null;
      clearButton.disabled = !picked;
      for (const plot of plots) {
        if (!plot.cursor) continue;
        plot.cursor.setAttribute("visibility", picked && inRange(selectedTime) ? "visible" : "hidden");
        if (picked && inRange(selectedTime)) {
          plot.cursor.setAttribute("x1", plot.x(selectedTime));
          plot.cursor.setAttribute("x2", plot.x(selectedTime));
        }
        plot.range.setAttribute("visibility", rangeReady ? "visible" : "hidden");
        if (rangeReady) {
          plot.range.setAttribute("x", plot.x(Math.max(plotsBounds[0], Math.min(leftEdge, rightEdge))));
          plot.range.setAttribute("width", Math.max(0, plot.x(Math.min(plotsBounds[1], Math.max(leftEdge, rightEdge))) -
            plot.x(Math.max(plotsBounds[0], Math.min(leftEdge, rightEdge)))));
        }
      }
      output.setAttribute("aria-live", announce ? "polite" : "off");
      const parts = picked ? [`${localStamp.format(selectedTime)}${picked.pin ? "（已固定）" : ""}`,
        ...detailRows(picked.rows), ...(!inRange(selectedTime) ? ["该样本在当前显示范围之外"] : [])]
        : ["移动鼠标或按方向键查看样本。点击或按回车固定，拖动或指定起止点可放大。"];
      if (rangeReady) parts.push(`选段：${localStamp.format(Math.min(leftEdge, rightEdge))} 至 ${localStamp.format(Math.max(leftEdge, rightEdge))}`);
      output.textContent = parts.join("　");
    }

    function setPicked(time, pin = false, announce = false) {
      if (time !== null && entries.has(time)) picked = {time, pin, rows: entries.get(time)};
      highlight(pin || announce);
    }

    function coordinates(plot, event) {
      const rect = plot.svg.getBoundingClientRect();
      return Math.max(0, Math.min(1, ((event.clientX - rect.left) / rect.width * plot.width - plot.left) /
        (plot.right - plot.left)));
    }

    for (const plot of plots) {
      const at = (event) => {
        const position = coordinates(plot, event);
        return plotsBounds[0] + position * (plotsBounds[1] - plotsBounds[0]);
      };
      plot.svg.addEventListener("pointerdown", (event) => {
        down = {plot, x: event.clientX, time: at(event)};
        if (event.pointerType !== "touch") plot.svg.setPointerCapture(event.pointerId);
      });
      plot.svg.addEventListener("pointermove", (event) => {
        if (down?.plot === plot && event.pointerType !== "touch" && Math.abs(event.clientX - down.x) > 5) dragging = down;
        if (dragging?.plot === plot) {
          leftEdge = dragging.time;
          rightEdge = at(event);
          highlight();
        } else if (!picked?.pin && event.pointerType !== "touch") {
          setPicked(nearest(plot.times, at(event)));
        }
      });
      plot.svg.addEventListener("pointerup", (event) => {
        if (!dragging && down?.plot === plot) setPicked(nearest(plot.times, at(event)), true);
        down = dragging = null;
      });
      plot.svg.addEventListener("pointercancel", () => { down = dragging = null; });
      plot.svg.addEventListener("keydown", (event) => {
        const {times} = plot;
        if (!times.length) return;
        if (!["ArrowLeft", "ArrowRight", "Home", "End", "Enter", "Escape"].includes(event.key)) return;
        event.preventDefault();
        const closest = times.indexOf(nearest(times, picked?.time ?? times[0]));
        if (event.key === "Escape") { picked = null; highlight(true); }
        else if (event.key === "Enter") setPicked(times[closest], true);
        else {
          const index = event.key === "Home" ? 0 : event.key === "End" ? times.length - 1
            : Math.max(0, Math.min(times.length - 1, closest + (event.key === "ArrowLeft" ? -1 : 1)));
          setPicked(times[index], false, true);
        }
      });
    }

    function render() {
      if (!basis) return;
      const candidate = zoom && [Math.max(zoom[0], basis[0]), Math.min(zoom[1], basis[1])];
      plotsBounds = candidate && candidate[1] > candidate[0] ? candidate : basis;
      const window = source.window || {};
      const aggregation = window.aggregated ? `　每 ${window.bucket_seconds} 秒聚合，图中保留代表点与极值。` +
        (!onRange ? " 离线报告可放大随附样本。" : "") : "";
      dates.textContent = `本地时间 ${localStamp.format(plotsBounds[0])} 至 ${localStamp.format(plotsBounds[1])}${aggregation}`;
      const font = Math.max(11, Math.round(parseFloat(getComputedStyle(host).fontSize || 16) * .82));
      for (const plot of plots) drawPlot(plot, plotsBounds, events.filter(({time}) => inRange(time)),
        points.filter(({time, sample}) => sample.kind === plot.lane.kind && inRange(time)),
        width || Math.max(275, Math.round(host.getBoundingClientRect().width) || 720), font, enabled,
        source.selected?.context || source.selected || {}, window);
      highlight();
    }

    function update(next) {
      if (source?.selected?.id && source.selected.id !== next.selected?.id) {
        picked = zoom = leftEdge = rightEdge = null;
      } else if (source?.window?.event_id !== undefined && source.window?.event_id !== next.window?.event_id) {
        zoom = leftEdge = rightEdge = null;
      }
      source = next;
      const timed = (samples) => (samples || []).map((sample) => ({sample, time: dateMs(sample.utc)}))
        .filter(({time}) => Number.isFinite(time)).sort((left, right) => left.time - right.time);
      points = timed(next.points);
      events = timed(next.events);
      const times = timesFor(points, events);
      const start = dateMs(next.window?.start_utc), end = dateMs(next.window?.end_utc);
      const first = Number.isFinite(start) ? start : times[0], last = Number.isFinite(end) ? end : times.at(-1);
      basis = Number.isFinite(first) && Number.isFinite(last) ? [first, Math.max(first + 1000, last)] : null;
      entries = new Map();
      for (const [key, values] of [["points", points], ["events", events]]) {
        for (const {time, sample} of values) {
          if (!entries.has(time)) entries.set(time, {points: [], events: []});
          entries.get(time)[key].push(sample);
        }
      }
      if (picked && entries.has(picked.time)) picked.rows = entries.get(picked.time);
      else if (picked && !picked.pin) picked = null;
      eventList.replaceChildren(node("option", "定位事件", {value: ""}), ...events.map(({time, sample}) =>
        node("option", `${localClock.format(time)}　${eventText[eventKind(sample)] || eventKind(sample) || "事件"}`, {value: time})));
      eventList.disabled = !events.length;
      dates.textContent = "所选时段暂无可显示的监测样本。";
      for (const plot of plots) plot.figure.hidden = !basis;
      controls.hidden = output.hidden = !basis;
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
    const controller = {update, capture: () => ({picked, zoom, enabled: [...enabled]})};
    mounted.set(host, controller);
    update(data);
    return controller;
  }

  window.NetLabMonitorCharts = {mount};
  function mountOffline() {
    const source = document.getElementById("monitor-chart-data");
    const host = document.querySelector("[data-monitor-chart]");
    if (source && host) mount(host, JSON.parse(source.textContent));
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", mountOffline, {once: true});
  else mountOffline();
})();
