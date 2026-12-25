/* A read-only, full-length view for the confirmed local C map.
 * The existing state poll supplies the real playhead; this module never
 * interpolates playback, seeks, or sends a player/lighting command.
 */
(function () {
  "use strict";
  const ROUTE = "/__sync/timeline";
  const NS = "http://www.w3.org/2000/svg";
  const LEFT = 89, MAX_POINTS = 768, MAX_SECTIONS = 256, MAX_DROPS = 160;
  const sections = new Map(Object.entries({
    intro: ["Вступление", "#235a66"], verse: ["Куплет", "#2c425f"],
    chorus: ["Припев", "#594680"], bridge: ["Бридж", "#674951"],
    inst: ["Инструментал", "#266048"], solo: ["Соло", "#6b4d73"],
    outro: ["Завершение", "#414e52"], start: ["Начало", "#38444e"],
    end: ["Конец", "#394650"], silence: ["Тишина", "#28363c"], quiet: ["Тихая часть", "#3b4f52"],
    break: ["Пауза", "#6b5942"], build: ["Разгон", "#675135"], drop: ["Дроп", "#84503d"],
    breakdown: ["Брейкдаун", "#5b4357"]
  }));
  const dropNames = new Map(Object.entries({
    curtain: "Занавес и возврат", "deep-gap": "Глубокий спад",
    "sparse-gap": "Разреженная часть", "phrase-gap": "Спад фразы",
    "energy-cut": "Обрыв энергии", "section-drop": "Дроп по метке секции"
  }));
  let request = null, key = "", selected = null, response = null, elements = null, retryAt = 0;

  const finite = n => typeof n === "number" && Number.isFinite(n);
  function playback(state) {
    const live = state && state.timeline_context;
    if (!live || typeof live.track !== "string" || !live.track.startsWith("C · AI · ") ||
        live.track.length > 512 || !Number.isInteger(live.sensitivity) ||
        live.sensitivity < 0 || live.sensitivity > 100) return null;
    return {
      track: live.track, sensitivity: live.sensitivity,
      position: finite(live.position_s) && live.position_s >= 0 ? live.position_s : null
    };
  }

  function clock(s, decimal) {
    if (!finite(s) || s < 0) return "--:--";
    const t = Math.floor(s * 10), full = Math.floor(t / 10), sec = String(full % 60).padStart(2, "0");
    return Math.floor(full / 60) + ":" + sec + (decimal ? "." + t % 10 : "");
  }

  function div(tag, cls, text) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined) n.textContent = text;
    return n;
  }

  function svg(tag, attrs, parent, text) {
    const n = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, String(v));
    if (text !== undefined) n.textContent = text;
    if (parent) parent.appendChild(n);
    return n;
  }

  function sectionName(label) {
    return sections.get(label)?.[0] || label;
  }

  function sectionAt(d, p) {
    if (!d || !finite(p)) return null;
    const t = Math.min(p, Math.max(0, d.duration_s - 0.000001));
    return d.sections.find(s => s.start_s <= t && t < s.end_s) || null;
  }

  function canRender(host) {
    return !document.hidden && !host.hidden &&
      !(typeof host.closest === "function" && host.closest("[hidden],[aria-hidden='true']")) &&
      !(typeof host.getClientRects === "function" && !host.getClientRects().length);
  }

  function dataOf(raw) {
    const duration = raw?.duration_s;
    if (raw?.schema !== 1 || raw.status !== "ready" || !finite(duration) || duration <= 0 || duration > 10800) return null;
    const within = x => finite(x) && 0 <= x && x <= duration;
    const spans = (xs, prop, max) => (Array.isArray(xs) ? xs : []).slice(0, max).filter(item =>
      item && within(item.start_s) && within(item.end_s) && item.start_s <= item.end_s &&
      typeof item[prop] === "string" && item[prop].length <= 48);
    const ticks = xs => (Array.isArray(xs) ? xs : []).slice(0, MAX_POINTS).filter(within);
    const planned = (Array.isArray(raw.accepted_kicks) ? raw.accepted_kicks : [])
      .slice(0, MAX_POINTS).filter(k => k && within(k.time_s) && typeof k.accent === "boolean");
    return {
      track: raw.track, sensitivity: raw.sensitivity, duration_s: duration,
      sections: spans(raw.sections, "label", MAX_SECTIONS), drops: spans(raw.drops, "kind", MAX_DROPS),
      beats: ticks(raw.beats), downbeats: ticks(raw.downbeats), mix_kicks: ticks(raw.mix_kicks),
      confirmed_kicks: ticks(raw.confirmed_kicks), accepted_kicks: planned, beat_source: raw.beat_source,
      counts: raw.counts, truncated: raw.truncated === true
    };
  }

  function labelRow(graph, name, y) {
    svg("text", {x: 7, y, fill: "var(--muted,#b9c8d2)", "font-size": 11}, graph, name);
  }

  function lanePath(graph, ticks, x, y1, y2, color, width) {
    if (!ticks.length) return;
    const d = ticks.map(t => "M" + x(t).toFixed(2) + " " + y1 + "V" + y2).join("");
    svg("path", {d, fill: "none", stroke: color, "stroke-width": width, "stroke-linecap": "round"}, graph);
  }

  function chartWidth(host) {
    return finite(host.clientWidth) && host.clientWidth > 0
      ? Math.max(330, Math.floor(host.clientWidth)) : 510;
  }

  function draw(host, d) {
    const width = chartWidth(host), right = width - 16;
    const title = div("p", "sync-timeline-title", d.track.replace(/^C · AI · /, ""));
    const live = div("p", "sync-timeline-status");
    const graph = svg("svg", {viewBox: "0 0 " + width + " 155", width: "100%", role: "img",
      "aria-label": "Временная шкала подтверждённой карты C: секции, спады, доли и запланированные акценты"}, null);
    svg("rect", {x: 0, y: 0, width, height: 155, rx: 6, fill: "var(--term-graph,#141d25)"}, graph);
    const x = t => LEFT + (right - LEFT) * t / d.duration_s;
    for (const y of [38, 63, 86, 110, 133]) {
      svg("line", {x1: LEFT, x2: right, y1: y, y2: y, stroke: "var(--card-border,#384852)", opacity: ".7"}, graph);
    }
    for (let i = 0; i <= 4; i += 1) {
      const t = i * d.duration_s / 4, p = x(t);
      svg("line", {x1: p, x2: p, y1: 8, y2: 137, stroke: "var(--card-border,#415360)", opacity: ".5"}, graph);
      svg("text", {x: p, y: 149, fill: "var(--muted,#b9c8d2)", "font-size": 11, "text-anchor": i === 0 ? "start" : i === 4 ? "end" : "middle"}, graph, clock(t));
    }
    labelRow(graph, "Части C", 25);
    labelRow(graph, "Спады", 55);
    labelRow(graph, "Доли", 79);
    labelRow(graph, "Микс / оба", 102);
    labelRow(graph, "План C", 126);
    for (const s of d.sections) {
      const span = x(s.end_s) - x(s.start_s), name = sectionName(s.label);
      if (span <= 0) continue;
      const box = svg("rect", {x: x(s.start_s), y: 9, width: Math.max(.4, span - 1), height: 24, rx: 2,
        fill: sections.get(s.label)?.[1] || "#344a63"}, graph);
      svg("title", {}, box, name + " · " + clock(s.start_s, true) + "–" + clock(s.end_s, true));
      if (span > 13 + name.length * 6) {
        svg("text", {x: x(s.start_s) + 4, y: 25, fill: "var(--text,#f7f3f1)", "font-size": 10, "pointer-events": "none"}, graph, name);
      }
    }
    for (const drop of d.drops) {
      const pt = x(drop.start_s), span = x(drop.end_s) - pt;
      const rect = svg("rect", {x: pt, y: 45, width: Math.max(2.5, span), height: 12, rx: 2,
        fill: drop.kind === "curtain" || drop.kind === "deep-gap" ? "#e9a574" : "#899dbb"}, graph);
      svg("title", {}, rect, (dropNames.get(drop.kind) || "Переход") + " · " +
        clock(drop.start_s, true) + (drop.end_s > drop.start_s ? "–" + clock(drop.end_s, true) : ""));
    }
    lanePath(graph, d.beats, x, 72, 80, "#67adcf", .9);
    lanePath(graph, d.downbeats, x, 67, 83, "#a7e2ff", 1.1);
    lanePath(graph, d.mix_kicks, x, 90, 98, "#8598a6", .9);
    lanePath(graph, d.confirmed_kicks, x, 98, 106, "#65d7bc", 1.2);
    lanePath(graph, d.accepted_kicks.filter(k => !k.accent).map(k => k.time_s), x, 119, 128, "#d4a6ee", 1);
    lanePath(graph, d.accepted_kicks.filter(k => k.accent).map(k => k.time_s), x, 113, 131, "#e7c2ff", 1.8);
    const head = svg("line", {y1: 5, y2: 134, stroke: "var(--text,#ffffff)", "stroke-width": 1.7,
      visibility: "hidden", "pointer-events": "none", "aria-hidden": "true"}, graph);
    let timing = "сетка C";
    if (d.beat_source === "legacy-fallback") timing = "запасная сетка B";
    if (d.beat_source === "unmetered") timing = "сетка не определена";
    const line = ["Доли: " + timing, "Удары: метки микса / совпадение микса и стема",
      "План C при чувствительности " + d.sensitivity + ": бочки и отобранные томы, не подтверждение отправки"];
    if (d.truncated) line.push("Плотные ряды прорежены для обзора всей песни");
    const legend = div("p", "hint sync-timeline-legend", line.join(" · "));
    host.replaceChildren(title, live, graph, legend);
    elements = {host, live, head, x, width};
  }

  function playhead() {
    if (!elements || !response || !selected) return;
    const raw = selected.position;
    const p = finite(raw) && raw <= response.duration_s + .20 ? Math.min(raw, response.duration_s) : null;
    if (p === null) {
      elements.head.setAttribute("visibility", "hidden");
      elements.live.textContent = "Карта выбрана, позиция не подтверждена · " + clock(response.duration_s);
      return;
    }
    const x = elements.x(p);
    elements.head.setAttribute("x1", x);
    elements.head.setAttribute("x2", x);
    elements.head.setAttribute("visibility", "visible");
    const part = sectionAt(response, p);
    const text = clock(p, true) + " / " + clock(response.duration_s) + " · " +
      (part ? sectionName(part.label) : "часть не размечена");
    if (elements.live.textContent !== text) elements.live.textContent = text;
  }

  function message(host, text) {
    elements = null;
    if (host.firstChild?.className === "hint sync-timeline-empty" && host.firstChild.textContent === text) return;
    host.replaceChildren(div("p", "hint sync-timeline-empty", text));
  }

  function abort() {
    if (!request) return;
    request.controller?.abort();
    request = null;
  }

  function load(host, nowKey) {
    const controller = typeof AbortController === "function" ? new AbortController() : null;
    const pending = {controller, key: nowKey};
    request = pending;
    const options = {method: "GET", credentials: "same-origin", cache: "no-store",
      headers: {Accept: "application/json", "X-Sync": "1"}};
    if (controller) options.signal = controller.signal;
    Promise.resolve().then(() => {
      if (request !== pending) return null;
      return fetch(ROUTE, options);
    }).then(r => {
      if (r === null) return null;
      if (!r.ok) throw new Error("timeline");
      return r.json();
    }).then(raw => {
      if (request !== pending || nowKey !== key || !selected || !canRender(host)) return;
      if (raw?.track !== selected.track || raw.sensitivity !== selected.sensitivity) {
        retryAt = Date.now() + 1200;
        if (raw?.status === "unavailable") message(host, "Локальная карта недоступна.");
        return;
      }
      const d = dataOf(raw);
      if (!d) {
        retryAt = Date.now() + 2400;
        message(host, "Локальную шкалу сейчас не удалось прочитать.");
        return;
      }
      response = d;
      draw(host, d);
      playhead();
    }).catch(() => {
      if (request !== pending || nowKey !== key || !canRender(host)) return;
      retryAt = Date.now() + 2400;
      message(host, "Локальную шкалу сейчас не удалось прочитать.");
    }).finally(() => {
      if (request === pending) request = null;
    });
  }

  function update(state) {
    const host = document.getElementById("sync-timeline-host");
    if (!host) return;
    selected = playback(state);
    const next = selected ? selected.track + "\u0000" + selected.sensitivity : "";
    if (next !== key) {
      abort();
      response = null;
      key = next;
      retryAt = 0;
      message(host, selected ? "Читаю локальную карту C…" : "Ожидаю выбранную или подтверждённую карту C.");
    }
    if (!selected) {
      message(host, "Ожидаю выбранную или подтверждённую карту C.");
      return;
    }
    if (!canRender(host)) {
      abort();
      return;
    }
    if (response) {
      if (!elements || elements.host !== host || Math.abs(elements.width-chartWidth(host))>1) draw(host, response);
      playhead();
      return;
    }
    if (!request && Date.now() >= retryAt) load(host, key);
  }

  if (typeof document.addEventListener === "function") {
    document.addEventListener("visibilitychange", () => { if (document.hidden) abort(); });
    document.addEventListener("rgb-terminal-tab", event => {
      if (event.detail?.page !== "timeline") abort();
      else if (window.rgbTerminalLastState) update(window.rgbTerminalLastState);
    });
  }
  window.rgbTimeline = Object.freeze({update});
})();
