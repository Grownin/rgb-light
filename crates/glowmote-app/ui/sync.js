(() => {
  "use strict";
  if (location.origin !== "http://127.0.0.1:8485") return;
  const root = document.getElementById("pc-sync");
  if (!root) return;
  root.hidden = false;
  const el = (name) => root.querySelector("#sync-" + name);
  const buttons = [...root.querySelectorAll("[data-op]")];
  const message = el("err"), slider = el("level"), monitor = el("monitor");
  let busy = false, polling = false, initialized = false, revision = 0;
  async function call(path, data) {
    const reply = await fetch("/__sync/" + path, {
      headers: {"Content-Type":"application/json", "X-Sync":"1"},
      method: data ? "POST" : "GET", body: data ? JSON.stringify(data) : undefined,
      signal: AbortSignal.timeout(50000)
    });
    const json = await reply.json();
    if (!reply.ok) throw new Error(json.error || reply.statusText);
    return json;
  }
  const selectors = ["pilot", "mode", "scene", "genre", "palette", "hue", "blink"];
  const ranges = ["sensitivity", "diversity", "speed", "saturation", "offset", "red"];
  const presets = new Map();
  const storageKey = "rgb-light.music.presets.v1";
  const structures = {quiet:"Тишина", verse:"Куплет", drop:"Дроп", build:"Нарастание", breakdown:"Спад"};
  const next = buttons.find(b => b.dataset.op === "next");
  let awaitingScene = false;
  function refreshLabels() {
    el("value").textContent = slider.value + "%";
    for (const key of ranges) {
      el(key + "-value").textContent = el(key).value + (key === "offset" ? " мс" : "%");
    }
    el("red").disabled = ["Плавно", "Только цвет"].includes(el("blink").value);
    el("blink-hint").textContent = {
      "Мягкий ритм":"Только сильные басовые удары 30–135 Гц приподнимают яркость. В спокойных местах меняются оттенки.",
      "Только цвет":"Постоянный уровень яркости на всём треке. В тишине цвет сохраняется.",
      "По зонам":"На ударе загорается одна группа. Следующая гаснет и ждёт своего удара.",
      "Вся лента":"Внимание, вся гирлянда гаснет между ударами. До трёх вспышек в секунду.",
      "Плавно":"Обычные переходы сцен без ритмических отключений и усиления красного."
    }[el("blink").value];
    el("scene").disabled = el("mode").value !== "Фиксированная сцена";
  }
  function readControls() {
    const cfg = {};
    for (const key of selectors) cfg[key] = el(key).value;
    for (const key of ranges) cfg[key] = Number(el(key).value);
    return cfg;
  }
  function applyControls(cfg, brightness) {
    slider.value = brightness;
    for (const [key, value] of Object.entries(cfg)) {
      if (selectors.includes(key) || ranges.includes(key)) el(key).value = value;
    }
    refreshLabels();
  }
  function listPresets() {
    el("presets").replaceChildren(new Option("Выбрать…", ""));
    for (const name of presets.keys()) el("presets").add(new Option(name, name));
  }
  function initialize(s) {
    slider.max = s.limit;
    for (const key of selectors) {
      for (const name of s.choices[key]) el(key).add(new Option(name, name));
    }
    applyControls(s.settings, s.brightness);
    try {
      for (const [name, data] of JSON.parse(localStorage.getItem(storageKey) || "[]")) presets.set(name, data);
    } catch {message.textContent = "Не удалось загрузить пресеты.";}
    listPresets();
    initialized = true;
  }
  el("save").onclick = () => {
    const name = el("name").value.trim();
    if (!name) {message.textContent = "Укажите название пресета."; return;}
    presets.set(name, {settings:readControls(), brightness:Number(slider.value)});
    try {
      localStorage.setItem(storageKey, JSON.stringify([...presets]));
      listPresets();
      el("presets").value = name;
      message.textContent = "";
    } catch {message.textContent = "Не удалось сохранить пресет в этом окне.";}
  };
  el("presets").onchange = () => {
    const data = presets.get(el("presets").value);
    if (!data) return;
    el("name").value = el("presets").value;
    applyControls({blink:"Мягкий ритм", red:80, ...data.settings}, data.brightness);
    return action("settings");
  };
  for (const key of [...selectors, ...ranges]) {
    el(key).oninput = refreshLabels;
    el(key).onchange = () => {refreshLabels(); return action("settings");};
  }
  function drawGraph(f, latency) {
    const graph = el("graph"), ctx = graph.getContext("2d");
    ctx.clearRect(0, 0, graph.width, graph.height);
    const lines = ["#ff577c", "#ffb453", "#5de1bf", "#7db5ff", "#c797ff", "#ffffff"];
    const labels = ["Суб", "Бас", "Серед.", "Верх", "Flux", "Огиб."];
    ctx.font = "22px system-ui";
    lines.forEach((color, i) => {
      ctx.fillStyle = color;
      ctx.fillText(labels[i], 10 + i * graph.width/6, 24);
      ctx.beginPath();
      ctx.strokeStyle = color;
      ctx.lineWidth = 2;
      f.graph.forEach((sample, j) => ctx.lineTo((100 - f.graph.length + j) * graph.width/99,
                                               graph.height - 4 - sample[i] * (graph.height - 40)));
      ctx.stroke();
    });
    el("stats").textContent = [
      f.scene + " · " + structures[f.structure] + (f.mapped ? " · карта" : " · живой звук"),
      "Бас " + (f.bass_hz || "—") + " Гц · акценты " + f.hit + " · красный " + Math.round(f.heat*100) + "%",
      "Ударные " + (f.tempo || "—") + " · мелодия " + (f.melody_tempo || "—") + " BPM · " + (f.key || "—"),
      ...(f.stem_voice == null ? [] : [[["Вокал",f.stem_voice],["Бас",f.stem_low],
        ["Ударные",f.stem_kit],["Остальные",f.stem_other],["Вместе",f.stem_joint]]
        .map(([name,value]) => name+" "+Math.round(value*100)+"%").join(" · ")]),
      "Центроид " + Math.round(f.centroid*4000) + " Гц · нота " + (f.note || "—"),
      "Расчёт " + f.compute + " мс · до ответа " + (latency == null ? "—" : latency + " мс")
    ].join("\n");
  }
  function display(s) {
    if (!initialized) initialize(s);
    el("device").textContent = s.preview ? "Предпросмотр • без BLE" : s.device;
    const music = s.mode === "music", classic = s.mode === "classic";
    next.hidden = !music;
    if (awaitingScene && s.settings.scene !== el("scene").value) {
      el("scene").value = s.settings.scene;
      awaitingScene = false;
    }
    if (!busy && s.settings.pilot && s.settings.pilot !== el("pilot").value) {
      el("pilot").value = s.settings.pilot;
    }
    const f = s.features || {};
    el("match").textContent = f.pilot_status
      ? f.pilot_status + (f.position == null ? "" : " · " + f.position.toFixed(2) + " с" +
        (f.sync_quality == null ? "" : " · совпадение " + f.sync_quality + "%") + " · упреждение " + f.advance + " мс")
      : "A — живой звук. Для B выберите играющий трек.";
    const debug = music && el("debug").checked && f.graph;
    el("graph").hidden = el("stats").hidden = !debug;
    if (debug) drawGraph(f, s.latency);
    el("scene-name").hidden = !classic && !(music && f.scene);
    el("scene-name").textContent = classic ? "Classic" : f.scene + " · " + structures[f.structure];
    if ((music || classic) && s.zones?.length) {
      const gain = 255 / Math.max(1, Math.floor(255*s.brightness/100));
      const colors = s.zones.map((hex,i) => {
        const rgb = hex.slice(1).match(/../g).map(h => Math.round(parseInt(h,16)*gain));
        return "rgb(" + rgb.join(",") + ") " + (i*100/s.zones.length) + "% " + ((i+1)*100/s.zones.length) + "%";
      });
      el("swatch").style.background = "linear-gradient(90deg," + colors.join(",") + ")";
    } else el("swatch").style.background = "#" + s.color;
    el("status").textContent = s.message || (s.preview ? "Гирлянда не управляется" : "Нажмите «Связь» для проверки");
    for (const button of buttons) button.setAttribute("aria-pressed", String(button.dataset.op === s.mode));
  }
  async function poll() {
    if (busy || polling) return;
    polling = true;
    const requested = revision;
    try {const s = await call("state"); if (!busy && revision === requested) display(s);}
    catch {message.textContent = "Нет связи с локальной службой. Проверьте терминал.";}
    finally {polling = false;}
  }
  async function action(op) {
    if (busy || !initialized) return;
    busy = true;
    revision++;
    message.textContent = "";
    for (const button of buttons) button.disabled = true;
    const local = ["brightness", "settings", "next"].includes(op);
    el("settings").inert = true;
    slider.disabled = true;
    el("status").textContent = "Выполняю…";
    try {
      const mic = document.getElementById("music-on");
      if (mic?.checked && !local) {
        mic.checked = false;
        await setMusic(false);
      }
      const payload = {op, brightness:Number(slider.value), monitor:monitor.value};
      if (op === "music" || op === "settings") payload.settings = readControls();
      awaitingScene = op === "next" && el("mode").value === "Фиксированная сцена";
      const state = await call("action", payload);
      display(state);
      if (!state.preview && op !== "stop" && !local) {
        if (document.getElementById("link").dataset.state !== "on") {
          await showConnected(state.device);
        }
        if (op !== "connect") showPower(op !== "off");
      }
    }
    catch (error) {message.textContent = error.message; el("status").textContent = "";}
    finally {
      for (const button of buttons) button.disabled = false;
      el("settings").inert = false;
      slider.disabled = false;
      busy = false;
    }
  }
  for (const button of buttons) button.onclick = () => action(button.dataset.op);
  slider.oninput = () => {el("value").textContent = slider.value + "%";};
  slider.onchange = () => action("brightness");
  monitor.onchange = () => {if (root.querySelector("[data-op=cinema]").getAttribute("aria-pressed") === "true") action("cinema");};
  call("monitors").then(names => {
    if (!names.length) monitor.add(new Option("Монитор не найден", ""));
    for (const name of names) monitor.add(new Option(name, name));
  }).catch(error => {message.textContent = error.message;});
  poll();
  setInterval(poll, 160);
})();
