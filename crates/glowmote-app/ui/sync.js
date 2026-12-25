(() => {
  "use strict";
  if (location.origin !== "http://127.0.0.1:8815") return;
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
  let pilots = [], pilotLabels = {};
  const autoPilot = "Авто · music CLI";
  const filter = el("pilot-filter"), separation = el("color-separation"), scheduler = el("scheduler-v2");
  const extraSmooth=el("extra-smoothing");
  const historyAck=el("history-ack-recording");
  const OptionalRank=el("optional-conflict-rank");
  const SameWire=el("same-wire-creative");
  const StrictC=el("strict-c-priority");
  const sourceCheck=el("source-status-check"), sourceStatus=el("source-status");

  const experimental = {"weak_percussion":el("weak-percussion"),"room_effects":el("room-effects"),"instrument_reaction":el("instrument-reaction"),"primary_reaction":el("primary-reaction"),"bass_wave":el("bass-wave"),"quiet_fade":el("quiet-fade"),"calm_smooth":el("calm-smooth"),"arrangement_6s":el("arrangement-6s"),"spatial_dwell":el("spatial-dwell"),"sync_lock_v2":el("sync-lock-v2"),"native_accent_beta":el("native-accent-beta"),"persistent_ack_timing":el("persistent-ack-timing")};
  const catalog=el("catalog-effect");
  const folded = text => text.toLocaleLowerCase().normalize("NFKC");
  function label(name) {
    if (name === autoPilot) return "Авто · нейросеть C";
    const row = pilotLabels[name];
    return Array.isArray(row) ? (row[0] ? row[0]+" — "+row[1] : row[1]) : name;
  }
  function filterPilots(selected=el("pilot").value) {
    const query = folded((filter?.value || "").trim());
    const words = query.split(/\s+/).filter(Boolean);
    const control = el("pilot");
    control.replaceChildren(...pilots.filter(name => name === autoPilot || name === selected ||
      words.every(word => folded(label(name)+" "+name).includes(word)))
      .map(name => new Option(label(name),name)));
    if (pilots.includes(selected)) control.value = selected;
  }
  if (filter) filter.oninput = () => filterPilots();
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
  function readControls(includeDiagnostics=true) {
    const cfg = {};
    if (includeDiagnostics && historyAck) cfg.history_ack_recording=historyAck.checked===true;
    if (includeDiagnostics && OptionalRank) cfg.optional_conflict_rank=OptionalRank.checked===true;
    if (includeDiagnostics && SameWire) cfg.same_wire_creative=SameWire.checked===true;
    if (includeDiagnostics && StrictC) cfg.strict_c_priority=StrictC.checked===true;
    if (extraSmooth) cfg.extra_smoothing=extraSmooth.checked===true;
    if (separation) cfg.color_separation = separation.checked === true;
    if (scheduler) cfg.scheduler_v2 = scheduler.checked === true;
    for (const [key,control] of Object.entries(experimental)) if (control) cfg[key]=control.checked===true;
    if (catalog) cfg.catalog_effect=catalog.value||"off";
    for (const key of selectors) cfg[key] = el(key).value;
    for (const key of ranges) cfg[key] = Number(el(key).value);
    return cfg;
  }
  function applyControls(cfg, brightness) {
    slider.value = brightness;
    if (extraSmooth&&Object.hasOwn(cfg,"extra_smoothing")) extraSmooth.checked=cfg.extra_smoothing===true;
    if (separation) separation.checked = cfg.color_separation === true;
    if (scheduler && !scheduler.disabled) scheduler.checked = cfg.scheduler_v2 === true;
    for (const [key,control] of Object.entries(experimental)) if (control&&!control.disabled&&Object.hasOwn(cfg,key)) control.checked=cfg[key]===true;
    if (catalog&&!catalog.disabled) catalog.value=cfg.catalog_effect||"off";
    for (const [key, value] of Object.entries(cfg)) {
      if (key === "pilot") {
        filterPilots(pilots.includes(value) ? value : pilots.includes(autoPilot) ? autoPilot : pilots[0]);
      } else if (selectors.includes(key) || ranges.includes(key)) el(key).value = value;
    }
    refreshLabels();
  }
  function listPresets() {
    el("presets").replaceChildren(new Option("Выбрать…", ""));
    for (const name of presets.keys()) el("presets").add(new Option(name, name));
  }
  function initialize(s) {
    slider.max = s.limit;
    pilots = s.choices.pilot || [];
    pilotLabels = s.pilot_labels || {};
    for (const key of selectors) {
      if (key === "pilot") continue;
      for (const name of s.choices[key]) el(key).add(new Option(name, name));
    }
    applyControls(s.settings, s.brightness);
    if (typeof window==="undefined" || !window.RGBPresets || !el("preset-host")) {
      try {
        for (const [name, data] of JSON.parse(localStorage.getItem(storageKey) || "[]")) presets.set(name, data);
      } catch {message.textContent = "Не удалось загрузить пресеты.";}
      listPresets();
    }
    initialized = true;
  }
  if(sourceCheck)sourceCheck.onclick=async()=>{
    if(!sourceStatus||sourceCheck.disabled)return;
    sourceCheck.disabled=true;
    try{
      const s=await call("source-status");
      const name=[s.artist,s.title].filter(Boolean).join(" — ")||"Плеер не передал название";
      const state={Playing:"играет",Paused:"пауза",Stopped:"остановлен",Unavailable:"нет связи",Preview:"предпросмотр",Unknown:"неизвестно"}[s.status]||"неизвестно";
      sourceStatus.textContent=`music CLI: ${name} · ${state}. Карта: ${s.map||"не найдена"}.`;
    }catch(e){sourceStatus.textContent="Не удалось прочитать состояние music CLI.";}
    finally{sourceCheck.disabled=false;}
  };
  el("save").onclick = () => {
    const name = el("name").value.trim();
    if (!name) {message.textContent = "Укажите название пресета."; return;}
    presets.set(name, {settings:readControls(false), brightness:Number(slider.value)});
    try {
      localStorage.setItem(storageKey, JSON.stringify([...presets]));
      listPresets();
      el("presets").value = name;
      message.textContent = "";
    } catch {message.textContent = "Не удалось сохранить пресет в этом окне.";}
  };
  if (extraSmooth) extraSmooth.onchange=()=>action("settings");
  if (historyAck) historyAck.onchange=()=>historyAck.disabled?undefined:action("settings");
  if (OptionalRank) OptionalRank.onchange=()=>OptionalRank.disabled?undefined:action("settings");
  if (SameWire) SameWire.onchange=()=>SameWire.disabled?undefined:action("settings");
  if (StrictC) StrictC.onchange=()=>StrictC.disabled?undefined:action("settings");
  if (separation) separation.onchange = () => action("settings");
  if (scheduler) scheduler.onchange = () => scheduler.disabled ? undefined : action("settings");
  for (const control of Object.values(experimental)) if (control) control.onchange=()=>control.disabled?undefined:action("settings");
  if (catalog) catalog.onchange=()=>catalog.disabled?undefined:action("settings");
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
  const stripPixels = 200;
  const validRgb = /^#[0-9a-f]{6}$/i;
  const painted = new WeakMap();
  function frameColors(values) {
    if (!Array.isArray(values) || !values.length || values.length > stripPixels ||
        values.some(pixel => typeof pixel !== "string" || !validRgb.test(pixel))) return [];
    return values.map(pixel => pixel.toLowerCase());
  }
  function stripe(target, values, gain, fallback = "") {
    let background = fallback;
    if (values.length) {
      const bands = [];
      const color = hex => "rgb(" + [1,3,5].map(start =>
        Math.min(255, Math.round(parseInt(hex.slice(start,start+2),16)*gain))).join(",") + ")";
      const pct = i => Number((100*i/values.length).toFixed(3)) + "%";
      let start = 0;
      for (let i = 1; i <= values.length; i++) {
        if (values[i] === values[start]) continue;
        bands.push(color(values[start]) + " " + pct(start) + " " + pct(i));
        start = i;
      }
      background = bands.length === 1 ? color(values[0]) : "linear-gradient(90deg," + bands.join(",") + ")";
    }
    if (painted.get(target) !== background) {
      target.style.background = background;
      painted.set(target, background);
    }
  }
  function putText(element, text) {
    if (element.textContent !== text) element.textContent = text;
  }
  function describeFrame(values) {
    const distinct = new Set(values).size;
    const samples = values.length === stripPixels ? "200 LED" :
      "значений по длине: " + values.length;
    return samples + (distinct === 1 ? " · один оттенок на кадре" : " · оттенков: " + distinct);
  }
  function showSwatches(s, active) {
    const firmware = s.zones_kind === "native";
    const actual = active && !firmware ? frameColors(s.zones) : [];
    const planned = active ? frameColors(s.composition_zones) : [];
    const brightness = Number(s.brightness);
    const gain = 255 / Math.max(1, Math.floor(255*(brightness > 0 ? brightness : 2)/100));
    const fallback = typeof s.color === "string" && validRgb.test("#" + s.color) ? "#" + s.color : "";
    // The controller may display just one color even if the desired mix spans all 200 LEDs.
    stripe(el("swatch"), actual, gain, !active ? fallback : "");
    putText(el("swatch-title"), !active ? "Индикатор цвета" :
      firmware ? "Эффект контроллера" : s.preview ? "Имитация вывода" : "Последний отправленный кадр");
    putText(el("swatch-note"), actual.length ? describeFrame(actual) +
      " · экранное усиление RGB, не замер ленты." :
      firmware ? "Рисунок вычисляет контроллер: отдельных кадров от него нет." :
      !active && fallback ? "Индикатор цвета: нет покадровых данных по светодиодам." :
      "Покадровых данных пока нет.");
    el("composition-row").hidden = false;
    stripe(el("composition-swatch"), planned, gain);
    const pattern = typeof s.composition_pattern === "string" ? s.composition_pattern.trim().slice(0,80) : "";
    putText(el("composition-note"), planned.length ? (pattern ? pattern + " · " : "") +
      describeFrame(planned) + " · расчёт на ПК, этот рисунок не обязательно отправлен." : "Расчётного рисунка пока нет.");
    el("strip-axis").hidden = false;
    for (const id of ["swatch-note","composition-note","swatch-title","composition-title"]) {
      const node = el(id); node.title = node.textContent;
    }
  }
  const diagClasses = new Map([
    ["mono","Один цвет"],["black+one","Чёрный + один цвет"],["multi-lit","Два и больше цветов"],
    ["black","Полностью чёрный"],["native","Эффект прошивки"],["unknown","Неизвестно"],
  ]);
  const diagRoutes = {fill:"Заливка",bulk:"Покадровая загрузка",native:"Эффект прошивки",
    color:"Статический цвет",intent:"Расчётный кадр"};
  const diagEvents = {
    generated:"Создан кадр",queued:"В очереди",slot_evaluated:"Проверено окно",
    slot_rejected:"Окно не подходит",intent:"Выбрана команда",planned:"Запланировано",
    sent:"Отправлено",ack:"ACK",acked:"ACK",failed:"Ошибка / без ACK",skip:"Пропуск",
    skipped:"Пропуск",hold:"Удержание",held:"Удержание",stop:"Остановлено",
    session_start:"Начало сеанса",session_stop:"Конец сеанса",map_changed:"Смена карты",
    preview:"Имитация",calibration:"Замер",session_error:"Ошибка сеанса",rhythm_accepted:"Акценты приняты",
    same_wire_creative_ack:"Новый цветовой рисунок · ACK",same_wire_creative_hold:"Интервал до следующей отправки",
    strict_c_priority:"Строгий приоритет C",optional_rank:"Выбор между допущенными реакциями",
  };
  const diagReason = {
    reserve_bass:"Резерв перед ударом баса",duplicate:"Идентично предыдущему",
    duplicate_raw:"Совпадение исходного кадра",held_spatial:"Удержание пространственного кадра",
    no_map:"Нет подтверждённой позиции карты",map_lost:"Потеряна позиция карты",
    late:"Кадр опоздал",baseline:"Исходная заливка",not_admitted:"Не вошло в окно отправки",
    native:"Рисунок формирует контроллер", hold:"Карта удерживает кадр",
    queue_overwritten:"Очередь обновлена более новым кадром",crest_retained:"Очередь сохранила музыкальный акцент",
    dedup:"Команда не изменилась",unmapped:"Нет подтверждённой позиции карты",
    decorative_backoff:"Цветные подстановки приостановлены",identical_target:"Рисунок не отличается",
    original_hit_priority:"Приоритет исходного удара",original_special:"Исходный специальный эффект",
    no_distinct_compact_color:"Нет другого цвета в компактном кадре",aged_frame:"Кадр устарел",
    recovery_backoff:"Замена после ударов приостановлена",
    no_distinct_calibrated_color:"На этом уровне RGB нет подтверждённо различимого цвета",
    instrument_protected:"Приоритет исходной атаки или фразы",
    missing_recovery_measurement:"Не хватает измерений передачи",no_eligible_slot:"Нет подходящего окна",
    offset_warmup:"Заполняется задержка",slot_closed_after_link_check:"Окно закрылось при проверке связи",
    slot_all_rejected:"Нет подходящего окна",protected_native:"Исходная команда защищена",session_ending:"Завершение сеанса",
    verified_multi_layer_transition:"Подтверждённая смена нескольких слоёв",
    verified_sustained_relative_exchange:"Устойчивая противоположная динамика нескольких слоёв",
    legacy_bass_priority:"Исходный приоритет басовой волны",weak_or_late_transition:"Смена слоёв слабая или опоздала",
    short_optional_window:"Слишком короткое окно",edge_not_confirmed_at_position:"Позиция ещё не подтверждает начало",
    weaker_historical_contrast:"У альтернативы слабее историческое подтверждение контраста",
    geometry_or_energy_not_interchangeable:"Не совпадает допустимая геометрия или цифровая яркость",
    texture_not_stronger:"Изменение фактуры не сильнее басовой реакции",protected_or_expired:"Защищённый или устаревший кадр",
    rank_unavailable:"Оценка недоступна; исходный выбор сохранён",
  };
  const hasNumber = n => typeof n === "number" && Number.isFinite(n);
  const fmtNumber = (n,digits=3) => hasNumber(n) ? n.toFixed(digits) : "—";
  function diagName(names,key) {
    return typeof key === "string" && key ? (Object.hasOwn(names,key) ? names[key] : key) : "";
  }
  function trackClock(seconds) {
    if (!hasNumber(seconds) || seconds < 0) return "—";
    const ms = Math.round(seconds*1000);
    const m = Math.floor(ms/60000), remainder = ms%60000;
    return String(m).padStart(2,"0") + ":" + String(Math.floor(remainder/1000)).padStart(2,"0")
      + "." + String(remainder%1000).padStart(3,"0");
  }
  function diagClock(seconds) {
    return hasNumber(seconds) ? fmtNumber(seconds)+" с" : "";
  }
  function diagFrameInfo(frame, elapsed=true) {
    if (!frame || typeof frame !== "object") return "—";
    const result = [];
    const route = diagName(diagRoutes,frame.route);
    if (route) result.push(route);
    if (hasNumber(frame.wire_brightness)) result.push("яркость команды: "+frame.wire_brightness+"%");
    else if (hasNumber(frame.brightness)) result.push("настройка: "+frame.brightness+"%");
    const kind = diagClasses.get(frame.class);
    if (kind) result.push(kind);
    if (hasNumber(frame.lit_colors)) result.push("цветов без чёрного: "+frame.lit_colors);
    if (hasNumber(frame.runs)) result.push("серий RLE: "+frame.runs);
    const tx = diagClock(frame.sent_s), ack = diagClock(frame.ack_s), mono = diagClock(frame.mono_s);
    if (tx) result.push("отправка "+tx);
    if (ack) result.push("ACK "+ack);
    if (!tx && !ack && mono) result.push("t "+mono);
    if (elapsed && hasNumber(frame.elapsed_ms)) result.push(fmtNumber(frame.elapsed_ms)+" мс");
    return result.join(" · ") || "—";
  }
  function frameRle(frame) {
    if (!Array.isArray(frame?.rle) || !frame.rle.length || frame.rle.length>stripPixels ||
        frame.rle.some(entry => !Array.isArray(entry) || entry.length!==2 ||
          !Number.isInteger(entry[0]) || entry[0]<1 || entry[0]>stripPixels ||
          typeof entry[1]!=="string" || !validRgb.test(entry[1]))) return null;
    const count=frame.rle.reduce((a,[n])=>a+n,0);
    return count<=stripPixels ? {rows:frame.rle,count} : null;
  }
  function diagPayload(frame) {
    if (!frame || typeof frame !== "object") return "Нет кадра.";
    if (frame.route === "native") {
      const native = frame.native && typeof frame.native==="object" ? frame.native : frame;
      const body = {};
      for (const key of ["effect","speed","variant","brightness"]) {
        if (hasNumber(native[key])) body[key]=native[key];
        else if (hasNumber(frame[key])) body[key]=frame[key];
      }
      if (Array.isArray(native.colors)) body.colors=native.colors;
      if (typeof native.reverse==="boolean") body.reverse=native.reverse;
      return "Параметры прошивки, не пиксели: "+JSON.stringify(body);
    }
    const rle = frameRle(frame);
    if (!rle) return "Точные значения пикселей недоступны.";
    const wire=hasNumber(frame.wire_brightness) ? " · яркость команды "+frame.wire_brightness+"%" :
      frame.route==="bulk" ? " · яркость задаётся самими кодами" : "";
    return "RLE [длина, RGB] · "+rle.count+" LED"+wire+"\n"+JSON.stringify(rle.rows);
  }
  function diagHeadline(frame) {
    if (!frame) return "Нет записи.";
    const position = "карта "+trackClock(frame.position_s);
    const number = typeof frame.frame_id === "string" || hasNumber(frame.frame_id) ? "кадр "+frame.frame_id : "";
    const track = typeof frame.track === "string" ? frame.track : "";
    return [position,number,track,diagFrameInfo(frame)].filter(Boolean).join(" · ");
  }
  const diagFingerprints = new WeakMap();
  function replaceDiagnosticChildren(target, fingerprint, build) {
    if (diagFingerprints.get(target) === fingerprint) return;
    target.replaceChildren(...build());
    diagFingerprints.set(target,fingerprint);
  }
  let latestDiagnostic=null, frozenDiagnostic=null;
  const stemNames = new Map([
    ["voice","Вокал"],["bass","Бас"],["drums","Ударные"],["other","Остальное"],
  ]);
  function showMapEvidence(shown,intent,ack) {
    const panel=el("diag-map-cues");
    if (!panel) return;
    const source = [
      [intent?.cues,intent?.position_s,"Снимок последнего расчёта"],
      [ack?.cues,ack?.position_s,"Карта для последней команды с ACK"],
      [shown.features,shown.features?.position,"Снимок текущего состояния"],
    ].find(([c])=>c && (c.instrument_layers || Array.isArray(c.instrument_entrances) || c.instrument_spectrum));
    panel.hidden=!source;
    if (!source) return;
    const [cues,position,caption]=source;
    const unit = n => hasNumber(n)&&n>=0&&n<=1 ? fmtNumber(100*n,1)+"%" : "";
    const layers = Array.from(stemNames,([role,label])=>{
      const layer=cues.instrument_layers?.[role];
      if (!layer || typeof layer.active!=="boolean" || !unit(layer.level)) return null;
      return {active:layer.active,label:label+" "+unit(layer.level)+(layer.active?" (активен)":" (неактивен)")};
    }).filter(Boolean);
    const active=layers.filter(x=>x.active).length;
    putText(el("diag-map-source"),caption+(hasNumber(position)?" · "+trackClock(position):"")+
      ". Это признаки карты и групп дорожек, не названия инструментов и не измерение света.");
    putText(el("diag-layers"),layers.length ? "Слои · активных "+active+"/"+layers.length+": "+
      layers.map(x=>x.label).join(" · ") : "Слои: данных нет.");
    const cueNames={entry:"вход",lift:"рост уровня",section:"секция"};
    const marks=(Array.isArray(cues.instrument_entrances)?cues.instrument_entrances:[]).slice(0,20)
      .map(cue=>{
        const role=cue?.role==="part"?"Структура":stemNames.get(cue?.role);
        const kind=diagName(cueNames,cue?.kind);
        if (!role||!Object.hasOwn(cueNames,cue?.kind)||!hasNumber(cue?.time_ms)||cue.time_ms<0) return "";
        const when=trackClock(cue.time_ms/1000)+" ("+cue.time_ms+" мс)";
        const until=hasNumber(cue.until_ms)&&cue.until_ms>=cue.time_ms ? " до "+cue.until_ms+" мс" : "";
        return when+until+" · "+role+" · "+kind;
      }).filter(Boolean);
    putText(el("diag-entrances"),marks.length?"Отметки карты: "+marks.join("; "):
      Array.isArray(cues.instrument_entrances)?"Отметки карты: сейчас нет.":"Отметки карты: данных нет.");
    const spectrum = cues.instrument_spectrum;
    const summary = [
      ["Теплота",unit(spectrum?.warmth)],["Баланс верхов",unit(spectrum?.high_balance)],
      ["Гармонический сдвиг",spectrum?.harmony_change===null?"нет оценки":unit(spectrum?.harmony_change)],
    ].filter(([,value])=>value).map(([key,value])=>key+": "+value);
    putText(el("diag-spectrum"),summary.length?"Спектр: "+summary.join(" · "):"Спектр: данных нет.");
  }
  function drawDiagnostics(s) {
    if (!s) return;
    latestDiagnostic=s;
    const details=el("diagnostics"), frozen=el("diag-freeze")?.checked;
    if (frozen && !frozenDiagnostic) frozenDiagnostic=s;
    if (!frozen) frozenDiagnostic=null;
    const shown=frozenDiagnostic||s;
    const target=el("diag-data"), telemetry=shown.telemetry;
    if (!target) return;
    const valid=telemetry?.schema===1;
    target.hidden=!valid;
    if (!valid) {
      putText(el("diag-status"),"Данных диагностики от сервера пока нет.");
      return;
    }
    const classes=dwellRows(telemetry.dwell_s);
    const total=classes.reduce((sum,[,seconds])=>sum+seconds,0);
    const state=diagClasses.get(telemetry.current_class)||"Неизвестно";
    const phase=shown.preview ? "Предпросмотр · без отправки" :
      telemetry.active ? "Текущий сеанс" : telemetry.session ? "Сеанс завершён" : "Сеанс не начат";
    putText(el("diag-status"),(frozen ? "Вид зафиксирован · " : "")+phase+" · "+state+
      (total>0 ? " · "+fmtNumber(total,1)+" с наблюдений" : ""));
    if (!details?.open) return;
    const flow=el("pipeline-proof-status");
    if (flow) {
      const p=telemetry.pipeline_proof;
      if (shown.preview||p?.authority!==false) putText(flow,shown.preview?"Предпросмотр: реальных ACK нет.":"Нет подтверждённой диагностики.");
      else {
        const route=x=>diagName(diagRoutes,x?.route)||"—";
        const mark=x=>x&&hasNumber(x.position_s)?trackClock(x.position_s):"—";
        const count=k=>Number.isInteger(p.counts?.[k])?p.counts[k]:0;
        const lines=[
          "Рассчитано: "+count("planned")+" · последний "+mark(p.planned),
          "Допущено в окно: "+count("eligible")+" · необязательные рисунки · последний "+mark(p.eligible),
          "Отправлено: "+count("sent")+" · "+route(p.sent)+" · "+mark(p.sent),
          "Подтверждённый транспортный ACK: "+count("ack_verified")+" · "+(p.ack?.stage==="ack"?route(p.ack)+" · "+mark(p.ack)+" · "+fmtNumber(p.ack.elapsed_ms,1)+" мс":"последний ответ без полной проверки"),
          "Без полной проверки ответа: "+count("unverified_reply")
        ];
        if(p.blocked?.reason) lines.push("Последний блок в "+mark(p.blocked)+": "+diagName(diagReason,p.blocked.reason));
        if(p.timing_state==="cold") lines.push("Модель передачи холодная: недостаточно свежих замеров. Это не доказывает причину каждого пропуска.");
        if(p.eligible?.rank) lines.push("Выбор допуска: "+(p.eligible.rank==="arrangement"?"смена слоёв":"басовая волна")+" · "+diagName(diagReason,p.eligible.reason));
        if(p.hold&&hasNumber(p.hold.idle_between_requests_ms)&&hasNumber(p.hold.ack_to_ack_ms))
          lines.push("Последняя непрерывная пара ACK: "+route(p.hold)+" · "+mark(p.hold)+" · до следующей отправки "+fmtNumber(p.hold.idle_between_requests_ms,1)+" мс; между ACK "+fmtNumber(p.hold.ack_to_ack_ms,1)+" мс.");
        const creative=Number.isInteger(telemetry.counts?.same_wire_creative_ack)?telemetry.counts.same_wire_creative_ack:0;
        if(creative>0) lines.push("Изменения цвета внутри прежних пакетов: "+creative+" ACK.");
        const creativeHold=(Array.isArray(telemetry.last_decisions)?telemetry.last_decisions:[]).slice().reverse().find(e=>e?.event==="same_wire_creative_hold"&&hasNumber(e.ack_to_next_send_s));
        if(creativeHold) lines.push("Последний новый рисунок: от ACK до следующей отправки "+fmtNumber(creativeHold.ack_to_next_send_s,3)+" с"+(creativeHold.short===true?" · короткий интервал, повтор запрещён.":"."));
        lines.push("Физический цвет и время свечения не доказаны.");
        putText(flow,lines.join("\n"));
      }
    }
    const ackStats=el("ack-class-stats");
    if (ackStats) {
      const a=telemetry.transport_ack_classes;
      const names={entry:"Вход в рисунок",bulk:"Рисунок",return:"Возврат к заливке",direct:"Заливка → заливка",fill:"Прочая заливка"};
      const lines=[];
      if (!shown.preview && a?.schema===1 && a.authority===false) {
        for (const [kind,label] of Object.entries(names)) {
          const groups=a.grouped_runs?.[kind]||{};
          const byRun=a.exact_runs?.[kind]||{};
          for (const [group,row] of Object.entries(groups)) {
            if (!/^(?:1|2–3|4–8|9–14|15–28|>28)$/.test(group) || !Number.isInteger(row?.n)||row.n<1) continue;
            const enough=row.enough_samples===true && hasNumber(row.p95_ms) && hasNumber(row.max_guard_ms);
            const levels=Array.isArray(row.brightness_levels)?row.brightness_levels.filter(v=>Number.isInteger(v)&&v>=0&&v<=100):[];
            lines.push(label+" · "+group+" участков · "+row.n+" ACK"+(levels.length?" · "+levels.join("/")+"%":"")+(enough?
              " · p95 "+fmtNumber(row.p95_ms,1)+" мс · граница "+fmtNumber(row.max_guard_ms,1)+" мс":
              " · недостаточно данных"));
          }
          if (["entry","bulk","return"].includes(kind) && Object.keys(byRun).length>0) {
            const exact=Object.entries(byRun).filter(([n,row])=>/^\d{1,3}$/.test(n)&&Number.isInteger(row?.n)&&row.n>0)
              .map(([n,row])=>n+": "+row.n+" ACK"+(row.enough_samples===true&&hasNumber(row.p95_ms)?" / p95 "+fmtNumber(row.p95_ms,1)+" мс":""));
            if(exact.length) lines.push("  Точно: "+exact.join(" · "));
          }
        }
      }
      putText(ackStats,shown.preview?"Предпросмотр: реальных замеров нет.":lines.length?lines.join("\n"):"Пока нет подтверждённых измерений текущего сеанса.");
    }
    const ack=telemetry.last_ack, intent=telemetry.last_intent;
    showMapEvidence(shown,intent,ack);
    putText(el("diag-ack"),diagHeadline(ack));
    putText(el("diag-ack-payload"),diagPayload(ack));
    putText(el("diag-intent"),diagHeadline(intent));
    putText(el("diag-intent-payload"),diagPayload(intent));
    const spans=classes.map(([label,seconds])=>label+": "+fmtNumber(seconds,1)+" с"+
      (total>0 ? " ("+fmtNumber(100*seconds/total,1)+"%)" : ""));
    replaceDiagnosticChildren(el("diag-dwell"),JSON.stringify(spans),()=>spans.map(label=>{
      const li=document.createElement("li"); li.textContent=label; return li;
    }));
    const all=el("diag-all").checked;
    const rawEvents=Array.isArray(telemetry.last_decisions) ? telemetry.last_decisions : [];
    const events=rawEvents.filter(e=>e && typeof e==="object" &&
      (all || !["generated","queued","sent","slot_evaluated","slot_rejected"].includes(e.event))).slice(-32).reverse();
    const skipped=telemetry.skipped && typeof telemetry.skipped==="object" ?
      Object.entries(telemetry.skipped).filter(([,n])=>hasNumber(n)&&n>0).sort((a,b)=>b[1]-a[1]).slice(0,4) : [];
    const counted=telemetry.counts && typeof telemetry.counts==="object" ?
      Object.entries(telemetry.counts).filter(([key,n])=>hasNumber(n)&&n>0 &&
        (all || ["sent","ack","failed","skip","slot_rejected","rhythm_accepted","preview"].includes(key)))
        .slice(0,20) : [];
    const caption=["Последние "+events.length+" · новые сверху"];
    if (events[0]) caption.push("Последнее решение: "+(diagName(diagEvents,events[0].event)||"—")+
      (events[0].reason ? " ("+diagName(diagReason,events[0].reason)+")" : ""));
    if (counted.length) caption.push(counted.map(([key,n])=>diagName(diagEvents,key)+": "+n).join(", "));
    if (skipped.length) caption.push("Частые пропуски: "+skipped.map(([key,n])=>diagName(diagReason,key)+" ×"+n).join(", "));
    if (hasNumber(telemetry.log_dropped)&&telemetry.log_dropped>0)
      caption.push("В журнал не записано: "+telemetry.log_dropped);
    if (telemetry.log_error===true) caption.push("Файл журнала недоступен.");
    putText(el("diag-summary"),caption.join(" · "));
    const timeline=events.filter(e=>e && typeof e==="object").map(e=>[
      [trackClock(e.position_s), typeof e.frame_id==="string" || hasNumber(e.frame_id) ? "#"+e.frame_id : ""].filter(Boolean).join(" · "),
      diagName(diagEvents,e.event)||"—",diagName(diagReason,e.reason||e.detail)||"—",diagFrameInfo(e),
    ]);
    replaceDiagnosticChildren(el("diag-events"),JSON.stringify(timeline),()=>timeline.map(columns=>{
      const tr=document.createElement("tr");
      for (const text of columns) {const td=document.createElement("td"); td.textContent=text; tr.append(td);}
      return tr;
    }));
  }
  function dwellRows(dwell) {
    return Array.from(diagClasses,([code,label])=>{
      const seconds=dwell?.[code];
      return [label,hasNumber(seconds)&&seconds>=0 ? seconds : 0];
    });
  }
  let roomEpoch=0;
  const roomEditor = (() => {
    const form = el("room-form");
    if (!form) return null;
    const edges=[el("room-edge-1"),el("room-edge-2")];
    const numbers=[el("room-number-1"),el("room-number-2")];
    const save=el("room-save"), reset=el("room-reset"), show=el("room-show");
    const text=el("room-message"), testText=el("room-test-status");
    let saved=null, draft=null, pending=false, invalid=false, playing=false, preview=false;
    const same=(a,b)=>a?.[0]===b?.[0] && a?.[1]===b?.[1];
    const dirty=()=>Boolean(saved && draft && !same(saved.boundaries,draft));
    const valid=(a,b,n)=>Number.isInteger(a)&&Number.isInteger(b)&&0<a&&a<b&&b<n;
    function availability() {
      if (!saved) return;
      for (const control of [...edges,...numbers]) control.disabled=pending;
      save.disabled=pending||invalid||(!dirty()&&!saved.approximate);
      reset.disabled=pending;
      show.disabled=pending||invalid||playing;
      show.textContent=preview?"Предпросмотр границ (без ленты)":"Показать границы на ленте";
    }
    function paint(syncNumbers=true) {
      if (!saved || !draft) return;
      const [a,b]=draft, n=saved.led_count;
      const pct=k=>Number((100*k/n).toFixed(4))+"%";
      el("room-bar").style.background="linear-gradient(90deg,#a54d56 0 "+pct(a)+
        ",#38845e "+pct(a)+" "+pct(b)+",#4676b4 "+pct(b)+" 100%)";
      putText(el("room-end"),n+" · конец ленты");
      putText(el("room-count-desk"),"Стол · "+a+" LED (1–"+a+")");
      putText(el("room-count-room"),"Комната · "+(b-a)+" LED ("+(a+1)+"–"+b+")");
      putText(el("room-count-ceiling"),"Потолок · "+(n-b)+" LED ("+(b+1)+"–"+n+")");
      numbers[0].max=b-1;
      numbers[1].min=a+1;
      numbers[1].max=n-1;
      for (const [i,edge] of edges.entries()) {
        edge.max=n;
        edge.value=String(draft[i]);
        edge.setAttribute("aria-valuetext","Последний LED зоны: "+draft[i]+" из "+n);
        if (syncNumbers) numbers[i].value=String(draft[i]);
        numbers[i].setAttribute("aria-invalid",String(invalid));
      }
      availability();
    }
    function accepted(profile,force=false) {
      if (!profile || profile.schema!==1 || typeof profile.approximate!=="boolean" ||
          !Number.isInteger(profile.led_count) || profile.led_count<3 || profile.led_count>400 ||
          !Array.isArray(profile.boundaries) || profile.boundaries.length!==2 ||
          !valid(...profile.boundaries,profile.led_count)) return false;
      const previous=saved;
      if (!force && previous && previous.led_count===profile.led_count &&
          previous.approximate===profile.approximate && same(previous.boundaries,profile.boundaries) &&
          previous.warning===profile.warning) return true;
      const preserve=!force && previous && previous.led_count===profile.led_count && (dirty()||invalid);
      saved=profile;
      if (!preserve) {draft=profile.boundaries.slice();invalid=false;}
      form.hidden=false;
      putText(el("room-source"),profile.warning || (profile.approximate ?
        profile.led_count+" LED · примерные трети, не замер." :
        profile.led_count+" LED · сохранённая схема (границы указаны вручную)."));
      if (!preserve) putText(text,"");
      paint(!preserve);
      return true;
    }
    for (const [i,edge] of edges.entries()) edge.oninput=()=>{
      if (!draft||pending) return;
      const v=Number(edge.value);
      if (!Number.isInteger(v)) return;
      draft[i]=i===0 ? Math.max(1,Math.min(draft[1]-1,v)) :
        Math.max(draft[0]+1,Math.min(saved.led_count-1,v));
      invalid=false;
      putText(text,dirty()?"Черновик, ещё не сохранён.":"");
      paint();
    };
    for (const number of numbers) number.oninput=()=>{
      if (!saved||pending) return;
      const values=numbers.map(f=>/^[1-9]\d*$/.test(String(f.value))?Number(f.value):NaN);
      invalid=!valid(...values,saved.led_count);
      if (!invalid) draft=values;
      putText(text,invalid?"Введи два целых номера по порядку: хотя бы один LED в каждой зоне.":
        dirty()?"Черновик, ещё не сохранён.":"");
      paint(false);
    };
    async function submit(op) {
      if (!draft||pending||(op!=="reset"&&invalid)||(op==="show"&&playing)) return;
      pending=true;
      roomEpoch++;
      const output=op==="show"?testText:text;
      putText(output,op==="show"?"Готовлю один неподвижный образец…":"Сохраняю карту…");
      availability();
      try {
        const data=await call("room-profile",op==="reset"?{op}:{op,boundaries:draft.slice()});
        if (op==="show") {
          const codes = Array.isArray(data.runs) ? data.runs.map(([count,code])=>count+" × "+code).join(" / ") : "";
          putText(output,(data.preview?"Только расчёт, без передачи.":"Контроллер подтвердил рисунок. Проверь границы глазами.")+
            (codes?" · "+codes:""));
        } else {
          if (!accepted(data,true)) throw new Error("Сервер не вернул корректный профиль");
          putText(output,op==="reset"?"Примерные трети сохранены.":"Карта сохранена, музыка не менялась.");
        }
      } catch (err) {putText(output,err.message||"Нет ответа сервера.");}
      finally {pending=false;availability();}
    }
    form.onsubmit=event=>{event.preventDefault();return submit("save");};
    reset.onclick=()=>submit("reset");
    show.onclick=()=>submit("show");
    return {display(s,expected){
      preview=s.preview===true;
      playing=s.mode!=="idle";
      if (expected===roomEpoch&&!pending) accepted(s.room_profile);
      availability();
    }};
  })();
  let presetPanel=null;
  async function applyPreset(payload, expectedPilot) {
    if (busy || !initialized) throw new Error("Панель занята, попробуй ещё раз.");
    busy=true; revision++; message.textContent="";
    for (const button of buttons) button.disabled=true;
    el("settings").inert=true; slider.disabled=true;
    try {
      const state=await call("preset-apply",{...payload,expected_pilot:expectedPilot});
      applyControls(state.settings,state.brightness);
      display(state);
    } finally {
      for (const button of buttons) button.disabled=false;
      el("settings").inert=false; slider.disabled=false; busy=false;
    }
  }
  function updateExtensions(s) {
    if (typeof window==="undefined") return;
    window.rgbTerminalLastState=s;
    if (typeof document.dispatchEvent==="function" && typeof CustomEvent==="function")
      document.dispatchEvent(new CustomEvent("rgb-terminal-state",{detail:s}));
    window.rgbTimeline?.update(s);
    try {window.RGBABLab?.update(s);} catch (e) {
      const lab=document.getElementById("sync-ab-lab");
      if (lab) lab.dataset.error=String(e.message||e).slice(0,140);
    }
    if (!presetPanel && window.RGBPresets && el("preset-host")) {
      presetPanel=window.RGBPresets.mount(el("preset-host"),{
        call,showQuickEffect:false,
        read:()=>({settings:readControls(false),brightness:Number(slider.value)}),
        apply:applyPreset,
        legacyRead:()=>localStorage.getItem(storageKey)
      });
      const legacy=el("legacy-presets");
      if (legacy) legacy.hidden=true;
    }
    presetPanel?.update(s);
  }
  let lastSameWireSummary=null;
  function showSameWireStatus(s) {
    const target=el("same-wire-status");
    if(!target)return;
    if(s.preview){lastSameWireSummary=null;putText(target,"Предпросмотр: реальных ACK нет. Физический показ не подтверждён.");return;}
    const telemetry=s.telemetry, session=telemetry?.session;
    const known=telemetry?.schema===1&&typeof session==="string"&&session.length>0&&telemetry.counts&&typeof telemetry.counts==="object";
    const raw=known?telemetry.counts.same_wire_creative_ack:undefined;
    const count=known&&(raw===undefined||Number.isSafeInteger(raw)&&raw>=0)?raw??0:null;
    const current=telemetry?.active===true;
    const rows=Array.isArray(telemetry?.last_decisions)?telemetry.last_decisions:[];
    if(!known||lastSameWireSummary?.session!==session)lastSameWireSummary=null;
    const found=known?[...rows].reverse().find(r=>r?.event==="same_wire_creative_summary"&&r.scope==="diagnostic_only"&&r.session===session):null;
    // The server's bounded recent-event ring may evict the summary before
    // the next 20-second update. Retain only an actually observed row from
    // this exact session, never infer a cause from a missing event.
    if(found&&(!lastSameWireSummary||!hasNumber(lastSameWireSummary.mono_s)||!hasNumber(found.mono_s)||found.mono_s>=lastSameWireSummary.mono_s))
      lastSameWireSummary=found;
    const summary=lastSameWireSummary;
    const plans={waiting:"план ожидает карту",loading:"план загружается",ready:"план готов",missing:"нет карты дополнительных рисунков",
      stale:"карта устарела",invalid:"карта не прошла проверку","no-supported-cues":"нет подходящих признаков",
      "pending-alignment":"совмещение карты не подтверждено","verified-silent-c-only":"только исходная карта C",unavailable:"план недоступен"};
    const labels={
      predicted_overlap_short:"слишком короткий прогноз окна рисунка",protected_budget_short:"не хватает запаса до защищённого акцента C",
      plan_waiting:"ожидание карты",plan_loading:"загрузка плана",plan_missing:"нет карты дополнительных рисунков",
      plan_stale:"карта устарела",plan_invalid:"карта не прошла проверку","plan_no-supported-cues":"нет подходящих признаков",
      "plan_pending-alignment":"совмещение не подтверждено","plan_verified-silent-c-only":"доступна только карта C",plan_unavailable:"план недоступен",
      lease_owned:"текущее удержание рисунка имеет приоритет",lease_seed_additional:"сохраняется прежнее удержание рисунка",
      outer_silence_or_native:"тишина или исходный эффект прошивки",weak_percussion_owned:"приоритет исходной перкуссии",
      not_approved_existing_optional:"не было уже разрешённого необязательного пакета",
      stale_settings:"настройки изменились",stale_frame:"кадр устарел",adapter_error:"внутренняя проверка не пройдена",ack_unconfirmed:"ответ контроллера не подтверждён",
      binding_or_family:"нет точной привязки рисунка",map_mismatch:"карта не совпала",protected:"защищённый кадр исходной карты",
      unknown_current_timing:"не хватает свежих замеров передачи",unknown_protected_deadline:"нет срока до следующего защищённого акцента",
      not_fast_two_color:"не подходит компактная двухцветная геометрия",no_current_cue:"сейчас нет подходящей отметки карты",
      no_eligible_alignment:"не найден равноценный вариант рисунка",already_attempted_cue:"этот рисунок уже использован",
      wire_invariant:"не совпадают допустимые параметры прежней команды",section_mismatch:"не совпала секция карты",other:"другие зарегистрированные пропуски"
    };
    let parts=[];
    if(s.settings.same_wire_creative!==true)parts.push("Выключено.");
    if(count!==null)parts.push((current?"Текущий сеанс":"Последний сеанс")+": "+count+" подтверждённых ACK новых рисунков.");
    else parts.push("Нет данных текущего сеанса.");
    if(summary){
      if(Object.hasOwn(plans,summary.plan_status))parts.push("По последней сводке: "+plans[summary.plan_status]+".");
      const all=summary.reasons&&typeof summary.reasons==="object"?Object.entries(summary.reasons):[];
      let blocked=all.filter(([key,n])=>Object.hasOwn(labels,key)&&Number.isSafeInteger(n)&&n>0);
      if(blocked.some(([key])=>key!=="not_approved_existing_optional"))
        blocked=blocked.filter(([key])=>key!=="not_approved_existing_optional");
      blocked.sort((a,b)=>b[1]-a[1]||a[0].localeCompare(b[0]));
      if(blocked.length)parts.push("Чаще всего пропуск: "+labels[blocked[0][0]]+" ("+blocked[0][1]+").");
      else if(all.some(([k,n])=>k!=="same_wire_predicted_advisory"&&Number.isSafeInteger(n)&&n>0))parts.push("Есть пропуски; подробность недоступна.");
      else parts.push("Причины пропусков не зарегистрированы.");
    }else if(count!==null&&s.settings.same_wire_creative===true)parts.push("Сводка причин пока не поступила.");
    parts.push("Физический показ не подтверждён.");
    putText(target,parts.join(" "));
  }
  function display(s,roomRequested=roomEpoch) {
    if (!initialized) initialize(s);
    el("device").textContent = s.preview ? "Предпросмотр • без BLE" : s.device;
    const music = s.mode === "music", classic = s.mode === "classic";
    if (scheduler) { scheduler.disabled = music; scheduler.checked = s.settings.scheduler_v2 === true; }
    if (historyAck) {historyAck.disabled=s.mode!=="idle";historyAck.checked=s.settings.history_ack_recording===true;}
    if (OptionalRank) {OptionalRank.disabled=s.mode!=="idle";OptionalRank.checked=s.settings.optional_conflict_rank===true;}
    if (SameWire) {SameWire.disabled=s.mode!=="idle";SameWire.checked=s.settings.same_wire_creative===true;}
    showSameWireStatus(s);
    if (StrictC) {StrictC.disabled=s.mode!=="idle";StrictC.checked=s.settings.strict_c_priority===true;}
    for (const [key,control] of Object.entries(experimental)) if (control) {control.disabled=music;control.checked=s.settings[key]===true;}
    if (catalog) {catalog.disabled=music;catalog.value=s.settings.catalog_effect||"off";}
    next.hidden = !music;
    if (awaitingScene && s.settings.scene !== el("scene").value) {
      el("scene").value = s.settings.scene;
      awaitingScene = false;
    }
    if (!busy && s.settings.pilot && s.settings.pilot !== el("pilot").value) {
      filterPilots(s.settings.pilot);
    }
    const f = s.features || {};
    if (extraSmooth) extraSmooth.checked=s.settings.extra_smoothing===true;
    const ds=el("anchor-detail");
    if(ds){
      const lock=f.sync_lock;
      const names={locked:"подтверждено",hold:"удержание последнего кадра",acquire:"ищу аудиоотпечаток",reacquire:"повторный поиск",end:"конец песни",waiting:"ожидание"};
      const secs=v=>typeof v==="number"&&Number.isFinite(v)?v.toFixed(3)+"с":"—";
      const ms=v=>typeof v==="number"&&Number.isFinite(v)?v.toFixed(0)+"мс":"—";
      putText(ds,s.settings.sync_lock_v2!==true?"Привязка V2 выключена.":
        !lock?"Привязка V2: ожидаю music CLI.":
        "V2 · "+(names[lock.state]||lock.state)+" · "+String(lock.reason||"")+
          " · Факт C "+secs(lock.raw_position)+" / Плеер "+secs(lock.mpris_position)+
          " · offset "+ms(lock.capture_offset_ms)+" · снимок "+ms(lock.anchor_age_ms)+" · эпоха "+String(lock.anchor_epoch??"—"));
    }
    const passiveState=el("passive-timing-status");
    const passive=s.telemetry?.passive_timing;
    if(passiveState) putText(passiveState,s.settings.persistent_ack_timing!==true?"Старый сбор замеров выключен.":
      passive?.error?"Хранилище замеров недоступно; старое управление сохранено.":
      passive?.recording?"Новых замеров: "+String(Object.values(passive.observed||{}).reduce((n,v)=>n+(Number.isFinite(v)?v:0),0))+". Сохраняю только реальные ACK контроллера.":
      !music?"В следующем сеансе будут записываться только фактические ответы контроллера.":"Ожидаю подтверждённое соединение и ACK.");
    const historyState=el("history-ack-status"), history=s.telemetry?.historical_ack_timing;
    if (historyState) {
      const saved=history?.authority===false&&Number.isInteger(history.n)&&history.n>=0?history.n:null;
      const text=s.settings.history_ack_recording!==true?"Архив выключен. Новые данные не записываются.":
        s.preview?"Предпросмотр: архив реальных ACK не создаётся.":
        history?.error?"Архив недоступен. Управление светом не изменено.":
        history?.recording?"Сохраняю реальные ACK при прослушивании.":history?.reason?"Ожидаю подтверждённое устройство.":"Архив включён; запись начнётся при обычном прослушивании.";
      const natural=history?.natural_validation, archival=history?.diagnostic_archive;
      const naturalLabels={waiting_for_ordinary_ack:"Жду обычных подтверждённых команд",insufficient_current_direct:"Недостаточно обычных подтверждений текущего соединения",
        waiting_for_qualified_history:"Недостаточно исторических пар",history_preplanning_only:"История только для предварительной оценки",route_observed_advisory:"Точный класс наблюдался; оценка только диагностическая"};
      const detail=natural&&Object.hasOwn(naturalLabels,natural.status)?" "+naturalLabels[natural.status]+
        (Number.isInteger(natural.ordinary_n)?" · обычных ACK: "+natural.ordinary_n:"")+".":"";
      const expired=archival&&Number.isInteger(archival.expired_n)&&archival.expired_n>0?" Просрочено (только архив, не допуск): "+archival.expired_n+" ACK.":"";
      putText(historyState,text+(saved!==null?" Сохранено за последние 12 ч: "+saved+" ACK.":"")+detail+expired+
        (history?.continuity_blocked===true?" После разрыва соединения оценки ждут новой подтверждённой пары.":"")+
        " Только локальные замеры, без названий треков. Сами по себе новых эффектов не включают.");
    }
    const nativeState=el("native-accent-status");
    if(nativeState) putText(nativeState,s.settings.native_accent_beta!==true?"Нативный акцент выключен. Оригинальная реакция сохранена.":
      !music?"Для следующего сеанса: короткая калибровка и привязка C · V2 обязательны.":
      typeof s.native_accent_status==="string"?s.native_accent_status:"Проверяю музыкальное окно; обычный ритм сохранён.");
    const pitchState=el("instrument-reaction-status");
    if (pitchState) {
      const detail=f.instrument_reaction_ack;
      const msg=s.settings.instrument_reaction!==true?"Высота вокала: эксперимент выключен.":
        s.settings.scheduler_v2!==true?"Высота вокала: нужен планировщик V2.":!music?"Высота вокала: включена для следующего сеанса.":
        detail?"Инструментальный акцент · ACK · "+({"pitch-up":"вокал вверх","pitch-down":"вокал вниз","entry":"вступление "+(detail.role||""),"lift":"подъём "+(detail.role||"")}[detail.kind]||"цветовой акцент")+
          (Number.isInteger(detail.led_from)&&Number.isInteger(detail.led_to_exclusive)?" · LED "+(detail.led_from+1)+"–"+detail.led_to_exclusive:""):
        (f.instrument_reaction_status||"Высота вокала: ожидаю подтверждённый участок карты C.");
      putText(pitchState,msg);
    }
    const primary=el("primary-reaction-status");
    if (primary) {
      const last=s.primary_reaction_last;
      const current=f._diagnostic?.track;
      const detail=f.primary_reaction_ack||(last&&current&&last.track===current?last:null);
      const label={"guitar-entry":"появление гитарной дорожки","guitar-repeat":"похожая гитарная фраза",
        "stereo-left":"баланс влево","stereo-right":"баланс вправо","pitch-up":"контур вокала вверх","pitch-down":"контур вокала вниз"};
      putText(primary,s.settings.primary_reaction!==true?"6s: выключено.":
        s.settings.scheduler_v2!==true?"6s: нужен планировщик V2.":!music?"6s: включено для следующего сеанса.":
        detail?"6s · ACK · "+(label[detail.kind]||"цветовой штрих")+
          (Number.isInteger(detail.led_from)&&Number.isInteger(detail.led_to_exclusive)?" · LED "+(detail.led_from+1)+"–"+detail.led_to_exclusive:"")+
          (typeof detail.position_s==="number"&&Number.isFinite(detail.position_s)?" · "+detail.position_s.toFixed(2)+" с":""):
        (f.primary_reaction_status||"6s: ожидаю подтверждённую запись C."));
    }
    const envelope=el("envelope-reaction-status");
    if (envelope) {
      const enabled=s.settings.bass_wave===true||s.settings.quiet_fade===true||s.settings.calm_smooth===true;
      const last=s.envelope_reaction_last;
      const detail=last&&last.track===f._diagnostic?.track?last:null;
      const visible=detail&&typeof detail.position_s==="number"&&Number.isFinite(detail.position_s);
      const states={loading:"проверяю данные",ready:"6s готовы, жду подходящий кадр",missing:"данных 6s нет, свет по прежней карте",
        stale:"файл 6s устарел, свет по прежней карте",invalid:"файл 6s не прошёл проверку",
        "no-supported-cues":"нет подходящих подтверждённых окон"};
      putText(envelope,!enabled?"Волна и спад: выключены.":
        s.settings.scheduler_v2!==true?"Волна и спад: нужен V2.":!music?"Волна и спад: настройки для следующего сеанса.":
        visible?"6s · ACK · "+(detail.kind==="fade"?"ступень спада "+detail.rgb:"граница баса · "+Math.abs(detail.offset)+" LED")+
           " · "+detail.position_s.toFixed(2)+" с":
        "Волна и спад: "+(states[f.envelope_status]||"ожидаю подтверждения C и границ комнаты")+".");
    }
    const spatial=el("spatial-status");
    if (spatial) {
      const last=s.spatial_dwell_last;
      const ack=last&&last.track===f._diagnostic?.track?last:null;
      putText(spatial,s.settings.spatial_dwell!==true?"Удержание рисунка: выключено.":
        s.settings.scheduler_v2!==true?"Удержание рисунка: нужен V2.":!music?"Удержание рисунка: следующий сеанс.":
        ack&&Array.isArray(ack.colors)&&Number.isFinite(ack.position_s)?"Последний ACK · "+ack.position_s.toFixed(2)+" с · "+ack.runs+" зон · "+ack.colors.join(" / ")+
          (ack.palette==="known-pair"?" · проверенная пара":" · расчётные коды"):
        "Удержание рисунка: жду безопасного окна для карты C.");
    }
    const arrangement=el("arrangement-status");
    if (arrangement) {
      const last=s.arrangement_reaction_last;
      const detail=last&&last.track===f._diagnostic?.track?last:null;
      const names={"layer-gap":"пауза слоёв","layer-return":"возврат слоёв",
        "texture":"новая фактура","bass-bed":"устойчивая басовая партия"};
      const state={loading:"проверяю 6s",ready:"данные готовы; жду разрешённый цветовой кадр",
         missing:"6s пока нет; обычная карта C",stale:"6s устарел; обычная карта C",
         invalid:"6s не прошёл проверку; обычная карта C","no-supported-cues":"надёжных вариантов пока нет"};
      putText(arrangement,s.settings.arrangement_6s!==true?"Паузы, партии, бас: выключены.":
         s.settings.scheduler_v2!==true?"Паузы, партии, бас: нужен V2.":!music?"Паузы, партии, бас: включены для следующего сеанса.":
         detail&&Number.isFinite(detail.position_s)?"6s · ACK · "+(names[detail.kind]||"композиция")+
           " · "+detail.position_s.toFixed(2)+" с · "+Math.abs(detail.offset)+" LED":
         "Паузы, партии, бас: "+(state[f.arrangement_status]||"ожидаю C и сохранённых границ комнаты")+".");
    }
    const activeEffect=el("additional-effect-status");
    if (activeEffect) {
      const names={riff:"Отпечаток риффа",bar:"След предыдущего такта",wall:"Стена и трещины",duet:"Два независимых голоса",memory:"Память тембра",scale:"Смена масштаба",lock:"Ритмический замок",hinge:"Гармонический шарнир",reply:"Вопрос–ответ",strata:"Археология слоёв","room-dialogue":"Диалог зон","room-canopy":"Потолочный купол","room-rise":"Подъём к потолку"};
      const effect=f.additional_effect_ack;
      const label=typeof effect==="string"?names[effect.replace(/-derived$/,"")]:null;
      const weak=f.weak_percussion_ack;
      if (weak) putText(activeEffect,"ACK · слабый цветовой штрих · LED "+(weak.led_from+1)+"–"+weak.led_to);
      else if (label) putText(activeEffect,"ACK · "+label+(effect.endsWith("-derived")?" · расчётный оттенок":""));
      else putText(activeEffect,"На текущем кадре дополнительный эффект не подтверждён.");
    }
    el("match").textContent = f.pilot_status
      ? f.pilot_status + (f.position == null ? "" : " · " + f.position.toFixed(2) + " с" +
        (f.sync_quality == null ? "" : " · совпадение " + f.sync_quality + "%") + " · упреждение " + f.advance + " мс")
      : "Свет только по карте C; звук сверяет позицию.";
    const debug = music && el("debug").checked && f.graph;
    el("graph").hidden = el("stats").hidden = !debug;
    if (debug) drawGraph(f, s.latency);
    el("scene-name").hidden = !classic && !(music && f.scene);
    el("scene-name").textContent = classic ? "Classic" : f.scene + " · " + structures[f.structure];
    showSwatches(s, music || classic);
    drawDiagnostics(s);
    roomEditor?.display(s,roomRequested);
    drawTrackSmoothness(s);
    el("status").textContent = s.message || (s.preview ? "Гирлянда не управляется" : "Нажмите «Связь» для проверки");
    el("status").title=el("status").textContent;
    el("device").title=el("device").textContent;
    for (const button of buttons) button.setAttribute("aria-pressed", String(button.dataset.op === s.mode));
    try {updateExtensions(s);} catch (e) {
      // Optional front-end features must never break the transport controls.
      message.textContent="Панель дополнений: "+(e.message||"ошибка интерфейса");
    }
  }
  const smoothRange=el("track-smoothness"), smoothReset=el("track-smoothness-reset");
  let smoothCurrent=null,smoothEditing=false,smoothBusy=false,smoothEditTrack=null;
  function drawTrackSmoothness(s) {
    if (!smoothRange || !smoothReset) return;
    const info=s.track_smoothness;
    const track=typeof info?.track==="string"?info.track:null;
    if (track!==smoothCurrent?.track) {
      smoothEditing=false;smoothEditTrack=null;
    }
    smoothCurrent=track?info:null;
    smoothRange.disabled=!track||smoothBusy;
    smoothReset.disabled=!track||smoothBusy||!info?.custom;
    el("track-smoothness-track").textContent=track?label(track)+(info.custom?" · настройка трека":" · дефолт"):"Ожидаю подтверждённый трек.";
    if (!smoothEditing && !smoothBusy) {
      smoothRange.value=track?info.value:0;
      el("track-smoothness-value").textContent=smoothLabel(smoothRange.value);
    }
  }
  function smoothLabel(value){
    const percent=Number(value);
    return percent+"%"+(extraSmooth?.checked?" → "+Math.min(100,percent+5)+"%":"");
  }
  async function saveTrackSmoothness(value,track) {
    if (!track||smoothBusy) return;
    smoothBusy=true;smoothRange.disabled=true;smoothReset.disabled=true;
    try {
      const data=await call("track-smoothness",{track,value});
      if (smoothCurrent?.track===track) {
        smoothBusy=false;
        drawTrackSmoothness({track_smoothness:data});
      }
    } catch(err) {
      message.textContent=err.message||"Плавность не сохранена.";
    } finally {
      smoothEditing=false;smoothEditTrack=null;smoothBusy=false;
      // Reconcile using the server's current track/state, including a seek
      // or track switch that happened while the slider was being edited.
      await poll();
    }
  }
  if (smoothRange && smoothReset) {
    smoothRange.oninput=()=>{if(!smoothEditing)smoothEditTrack=smoothCurrent?.track;
      smoothEditing=true;el("track-smoothness-value").textContent=smoothLabel(smoothRange.value);};
    smoothRange.onchange=()=>saveTrackSmoothness(Number(smoothRange.value),smoothEditTrack||smoothCurrent?.track);
    smoothReset.onclick=()=>saveTrackSmoothness(null,smoothCurrent?.track);
  }
  async function poll() {
    if (busy || polling) return;
    polling = true;
    const requested = revision, roomRequested=roomEpoch;
    try {const s = await call("state"); if (!busy && revision === requested) display(s,roomRequested);}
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
      return true;
    }
    catch (error) {message.textContent = error.message; el("status").textContent = "";return false;}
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
  if (el("diagnostics")) {
    el("diagnostics").ontoggle = () => drawDiagnostics(latestDiagnostic);
    el("diag-freeze").onchange = el("diag-all").onchange = () => drawDiagnostics(latestDiagnostic);
  }
  poll();
  setInterval(poll, 160);
})();
