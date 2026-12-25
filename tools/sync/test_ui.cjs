// Integration check for the panel and HTTP arguments without a display or adapter.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const {test} = require("node:test");
const ui = path.resolve(__dirname, "../../crates/glowmote-app/ui");
const source = fs.readFileSync(path.join(ui, "sync.js"), "utf8");
const html = fs.readFileSync(path.join(ui, "index.html"), "utf8");
const flush = () => new Promise(resolve => setImmediate(resolve));

function harness(preview, overrides = {}) {
  const calls = [];
  const elements = {};
  const ids = [...html.matchAll(/ id="([^"]+)"/g)].map(match => match[1]);
  assert.equal(ids.length, new Set(ids).size, "all IDs must be unique");
  const element = () => ({
    style:{}, dataset:{}, hidden:true, value:"", children:[],
    add(option){this.value=option.value;},
    setAttribute(key,value){this[key]=value;},
    append(...items){this.children.push(...items);},
    replaceChildren(...items){this.value=""; this.children=items;},
  });
  for (const id of ids) elements[id]=element();
  let poll;
  elements["sync-diagnostics"].open=true;
  const buttons = {};
  for (const [, op] of html.matchAll(/data-op="([^"]+)"/g)) {
    buttons[op] = {dataset:{op}, setAttribute(k,v){this[k] = v;}, getAttribute(k){return this[k];}};
  }
  const root = elements["pc-sync"];
  root.querySelector = q => q.startsWith("#") ? elements[q.slice(1)] : buttons.cinema;
  root.querySelectorAll = () => Object.values(buttons);
  elements["sync-monitor"].add = option => {elements["sync-monitor"].value = option.value;};
  const config = {strict_c_priority:false,same_wire_creative:false,optional_conflict_rank:false,history_ack_recording:true,persistent_ack_timing:false,extra_smoothing:false,sync_lock_v2:false,instrument_reaction:false,scheduler_v2:true,weak_percussion:false,room_effects:false,catalog_effect:"off",pilot:"A · Импакт",mode:"Авто",scene:"Орбита",genre:"Поп",palette:"Спектр",hue:"Время",
                  blink:"Мягкий ритм",red:80,sensitivity:50,diversity:65,speed:65,saturation:95,offset:0};
  const choices = Object.fromEntries(Object.entries(config).filter(([,v])=>typeof v==="string").map(([k,v])=>[k,[v]]));
  const ctx = {
    localStorage:{getItem(){return null;}, setItem(key,val){this[key] = val;}},
    location:{origin:source.match(/location.origin !== "(http:\/\/127\.0\.0\.1:\d+)"/)[1]},
    document:{getElementById: id => elements[id], createElement:element, dispatchEvent(ev){overrides.events?.push(ev);}},
    window:overrides.window,
    CustomEvent:class {constructor(type,opts){this.type=type;this.detail=opts.detail;}},
    Option:class {constructor(text,value){this.value=value;}},
    setInterval(callback){poll=callback;}, AbortSignal,
    showConnected(name){calls.push(name);},
    showPower(on){calls.push(on);},
    async fetch(url,options) {
      if (url === "/__sync/source-status") return {ok:true,json:async()=>({status:"Paused",artist:"Test artist",title:"Test track",map:"Test artist — Test track"})};
      if (url === "/__sync/monitors") return {ok:true,json:async()=>["DP-1"]};
      const body = options.body ? JSON.parse(options.body) : null;
      if (body) calls.push(body);
      for (const key of ["strict_c_priority","same_wire_creative","optional_conflict_rank","history_ack_recording","persistent_ack_timing","extra_smoothing","sync_lock_v2","instrument_reaction","scheduler_v2","weak_percussion","room_effects"]) if (typeof body?.settings?.[key] === "boolean") config[key]=body.settings[key];
      if (typeof body?.settings?.catalog_effect === "string") config.catalog_effect=body.settings.catalog_effect;
      if (url==="/__sync/room-profile") {
        if (body.op==="show") return {ok:true,json:async()=>({preview,
          runs:[[body.boundaries[0],"#010201"],[body.boundaries[1]-body.boundaries[0],"#010102"],
            [200-body.boundaries[1],"#010201"]]})};
        const profile={schema:1,led_count:200,approximate:body.op==="reset",
          boundaries:body.boundaries||[66,133]};
        if (overrides.idle) overrides.idle.room_profile=profile;
        return {ok:true,json:async()=>profile};
      }
      if (url==="/__sync/track-smoothness") {
        const result={track:body.track,value:body.value||0,custom:Boolean(body.value),default:0};
        if (overrides.idle) overrides.idle.track_smoothness=result;
        return {ok:true,json:async()=>result};
      }
      const state = {device:"TEST-STRIP", color:"00ff00", brightness:url==="/__sync/preset-apply"?body.brightness:2, limit:3,
                     settings:config, choices, zones:["#030200","#000302","#030002"],
                     mode:body?.op === "stop" ? "idle" : body?.op || "idle", preview, ...overrides[body?.op || "idle"]};
      return {ok:true,json:async()=>state};
    }
  };
  vm.runInNewContext(source, ctx);
  return {elements, buttons, calls, poll};
}

test("preview uses the selected monitor and never adopts a BLE connection", async () => {
  const {elements, buttons, calls} = harness(true);
  await flush();
  assert.equal(elements["pc-sync"].hidden,false);
  await buttons.cinema.onclick();
  assert.deepEqual(calls,[{op:"cinema",brightness:2,monitor:"DP-1"}]);
  assert.equal(buttons.cinema["aria-pressed"],"true");
  assert.equal(elements["sync-swatch"].style.background,"#00ff00");
});
test("manual controls update Glowmote power and connection status", async () => {
  const {buttons, calls} = harness(false);
  await flush();
  await buttons.music.onclick();
  assert.equal(calls[0].op,"music");
  assert.equal(calls[1],"TEST-STRIP");
  assert.equal(calls[2],true);
  await buttons.off.onclick();
  assert.equal(calls.at(-1),false);
});

test("actual palette clicks preserve red, green and violet at USB brightness", async () => {
  const main = fs.readFileSync(path.join(ui, "main.js"), "utf8");
  const part = (start, end) => {
    const a = main.indexOf(start), b = main.indexOf(end, a);
    assert.ok(a >= 0 && b > a);
    return main.slice(a, b);
  };
  function element() {
    return {
      dataset:{}, style:{setProperty(){}}, children:[],
      setAttribute(){}, addEventListener(type, fn){this[type] = fn;},
      replaceChildren(...children){this.children = children;}
    };
  }
  const elements = Object.fromEntries(["palette","brightness","color","panel-color"].map(k=>[k,element()]));
  const calls = [];
  const ctx = {
    document:{createElement:element,documentElement:element()},
    $: id => elements[id], colorEffect:0, showPower(){},
    run:async (name, payload) => calls.push([name,payload.rgb,payload.brightness])
  };
  vm.runInNewContext(part("const PALETTE", "function setStatus") +
                     part("const WB_DEFAULT", "// Effects: names"), ctx);
  for (const level of [1,2,3]) {
    elements.brightness.value = String(level);
    for (const [index, expected] of [[0,"#ff0000"],[3,"#00ff00"],[8,"#8000ff"]]) {
      elements.palette.children[index].click();
      await flush();
      assert.deepEqual(calls.at(-1),["color",expected,level]);
    }
  }
  elements.brightness.value = "2";
  for (const [hex, expected] of [["#ff3b30","#ff0000"],["#af52de","#af00ad"],
                                 ["#ffffff","#ff8c66"],["#000000","#000000"]]) {
    elements.color.value = hex;
    elements.color.input();
    await flush();
    assert.deepEqual(calls.at(-1),["color",expected,2]);
  }
});

test("music controls, zoned preview and saved presets", async () => {
  const {elements, buttons, calls} = harness(true);
  await flush();
  const el = id => elements["sync-" + id];
  await buttons.music.onclick();
  assert.equal(calls[0].settings.genre, "Поп");
  assert.match(el("swatch").style.background, /linear-gradient.*rgb\(153,102,0\).*rgb\(0,153,102\)/);
  assert.equal(buttons.next.hidden, false);
  el("palette").value = "Триада";
  el("offset").value = "-80";
  await el("palette").onchange();
  assert.equal(calls.at(-1).op, "settings");
  assert.equal(calls.at(-1).settings.offset, -80);
  el("name").value = "Репетиция";
  el("save").onclick();
  el("palette").value = "Спектр";
  await el("presets").onchange();
  assert.equal(calls.at(-1).settings.palette, "Триада");
  await buttons.next.onclick();
  assert.equal(calls.at(-1).op, "next");
  await buttons.classic.onclick();
  assert.equal(buttons.next.hidden, true);
});

test("bass pulse mode and peak colour round-trip through a preset", async () => {
  const {elements, buttons, calls} = harness(true);
  await flush();
  const el = name => elements["sync-" + name];
  assert.match(el("blink-hint").textContent, /30–135/);
  el("red").value = "62";
  el("name").value = "Мягко";
  el("save").onclick();
  el("blink").value = "Плавно";
  await el("blink").onchange();
  assert.equal(el("red").disabled, true);
  await el("presets").onchange();
  await buttons.music.onclick();
  assert.equal(calls.at(-1).settings.red,62);
  assert.equal(calls.at(-1).settings.blink,"Мягкий ритм");
});

test("colour-only mode disables peak accents and is sent to the server", async () => {
  const {elements, buttons, calls} = harness(true);
  await flush();
  elements["sync-blink"].value = "Только цвет";
  await elements["sync-blink"].onchange();
  assert.equal(elements["sync-red"].disabled, true);
  await buttons.music.onclick();
  assert.equal(calls.at(-1).settings.blink, "Только цвет");
});

test("outgoing display keeps all 200 LED positions, even without a composition", async () => {
  const zones = Array.from({length:200}, (_, i) => i % 2 ? "#030200" : "#000302");
  const {elements, buttons} = harness(false, {music:{zones}});
  await flush();
  await buttons.music.onclick();
  const bg = elements["sync-swatch"].style.background;
  assert.equal(bg.match(/rgb\(/g).length,200);
  assert.match(bg,/rgb\(0,153,102\) 0% 0\.5%/);
  assert.match(bg,/rgb\(153,102,0\) 99\.5% 100%/);
  assert.equal(elements["sync-composition-row"].hidden,false);
  assert.match(elements["sync-composition-note"].textContent,/пока нет/);
  assert.equal(elements["sync-strip-axis"].hidden,false);
  assert.match(elements["sync-swatch-note"].textContent,/200 LED · оттенков: 2/);
});

test("uniform last command stays uniform even with a multicolor composition", async () => {
  const zones = Array(200).fill("#000101");
  const composition_zones = Array.from({length:200}, (_, i) => i < 85 ? "#030200" : "#000302");
  const {elements, buttons} = harness(false, {
    music:{zones,composition_zones,composition_pattern:"Тёплые верха"},
  });
  await flush();
  await buttons.music.onclick();
  assert.equal(elements["sync-swatch"].style.background,"rgb(0,51,51)");
  assert.match(elements["sync-swatch-note"].textContent,/один оттенок/);
  assert.equal(elements["sync-composition-row"].hidden,false);
  assert.match(elements["sync-composition-swatch"].style.background,
    /rgb\(153,102,0\) 0% 42\.5%,rgb\(0,153,102\) 42\.5% 100%/);
  assert.match(elements["sync-composition-note"].textContent,/Тёплые верха.*не обязательно отправлен/);
  await buttons.stop.onclick();
  assert.equal(elements["sync-composition-row"].hidden,false);
  assert.match(elements["sync-composition-note"].textContent,/пока нет/);
  assert.equal(elements["sync-composition-swatch"].style.background,"");
});

test("a native controller effect does not claim to report individual pixels", async () => {
  const zones = Array(200).fill("#010101");
  const {elements, buttons} = harness(false, {music:{zones,zones_kind:"native"}});
  await flush();
  await buttons.music.onclick();
  assert.equal(elements["sync-swatch"].style.background,"");
  assert.match(elements["sync-swatch-note"].textContent,/вычисляет контроллер/);
});

test("swatch rendering does not override the user's color-separation toggle", async () => {
  const {elements, buttons, calls} = harness(false, {music:{zones:Array(200).fill("#000101")}});
  await flush();
  const toggle = elements["sync-color-separation"];
  toggle.checked = true;
  await toggle.onchange();
  assert.equal(calls.at(-1).settings.color_separation,true);
  await buttons.music.onclick();
  assert.equal(toggle.checked,true);
  assert.equal(calls.find(call => call.op === "music").settings.color_separation,true);
  toggle.checked = false;
  await toggle.onchange();
  assert.equal(calls.at(-1).settings.color_separation,false);
});

function diagnosticFixture() {
  const base={frame_id:41,position_s:12.345,track:"Условный трек",brightness:2};
  return {
    schema:1,active:true,session:"fixture",
    current_class:"mono",
    dwell_s:{"mono":1.5,"black+one":.5,"multi-lit":2.0,"black":0,"native":0,"unknown":0},
    counts:{intent:3,sent:2,ack:1,skip:1},
    skipped:{reserve_bass:1},
    log_dropped:2,
    last_intent:{...base,frame_id:42,route:"bulk",lit_colors:2,runs:2,mono_s:50.345,
      class:"multi-lit",rle:[[85,"#010002"],[115,"#000102"]],wire_brightness:null},
    last_ack:{...base,route:"fill",lit_colors:1,runs:1,wire_brightness:2,
      sent_s:50.10,ack_s:50.14,elapsed_ms:40,class:"mono",rle:[[200,"#000301"]]},
    last_decisions:[{...base,event:"slot_rejected",reason:"aged_frame",mono_s:50.00},
      {...base,event:"ack",route:"fill",sent_s:50.10,ack_s:50.14,elapsed_ms:40},
      {...base,event:"skip",reason:"reserve_bass",mono_s:50.321}],
  };
}

test("diagnostics distinguish a planned spectrum from acknowledged uniform codes", async () => {
  const {elements,calls}=harness(false,{idle:{telemetry:diagnosticFixture()}});
  await flush();
  const diag=name=>elements["sync-diag-"+name];
  assert.equal(diag("data").hidden,false);
  assert.match(diag("ack").textContent,/00:12\.345.*Заливка.*без чёрного: 1.*отправка 50\.100 с.*ACK 50\.140 с.*40\.000 мс/);
  assert.match(diag("ack-payload").textContent,/яркость команды 2%.*\n\[\[200,"#000301"\]\]/);
  assert.match(diag("intent-payload").textContent,/яркость задаётся самими кодами.*\n\[\[85,"#010002"\],\[115,"#000102"\]\]/);
  assert.match(diag("intent").textContent,/без чёрного: 2/);
  assert.ok(diag("dwell").children.some(li=>li.textContent==="Два и больше цветов: 2.0 с (50.0%)"));
  assert.ok(diag("dwell").children.some(li=>li.textContent==="Чёрный + один цвет: 0.5 с (12.5%)"));
  assert.equal(diag("events").children.length,2);
  assert.equal(diag("events").children[0].children[2].textContent,"Резерв перед ударом баса");
  assert.match(diag("summary").textContent,/В журнал не записано: 2/);
  diag("all").checked=true;
  diag("all").onchange();
  assert.equal(diag("events").children.length,3);
  assert.equal(calls.length,0);
});

test("the freeze keeps one exact read-only snapshot and a failed route is not labeled current ACK", async () => {
  const overrides={idle:{telemetry:diagnosticFixture()}};
  const {elements,calls,poll}=harness(false,overrides);
  await flush();
  const diag=name=>elements["sync-diag-"+name];
  diag("freeze").checked=true;
  diag("freeze").onchange();
  overrides.idle.telemetry={...diagnosticFixture(),current_class:"unknown",
    last_ack:{route:"native",native:{effect:9,colors:["ff0000","0000ff"],speed:24,variant:3,brightness:2,reverse:false}}};
  await poll();
  assert.match(diag("status").textContent,/Вид зафиксирован.*Один цвет/);
  assert.match(diag("ack-payload").textContent,/#000301/);
  diag("freeze").checked=false;
  diag("freeze").onchange();
  assert.match(diag("status").textContent,/Неизвестно/);
  assert.match(diag("ack-payload").textContent,/не пиксели.*"colors":\["ff0000","0000ff"\].*"reverse":false/);
  assert.equal(calls.length,0);
});

test("older state contracts stay usable without fabricated telemetry", async () => {
  const {elements,calls}=harness(true,{idle:{telemetry:{schema:2}}});
  await flush();
  assert.equal(elements["sync-diag-data"].hidden,true);
  assert.match(elements["sync-diag-status"].textContent,/пока нет/);
  assert.equal(calls.length,0);
});

test("independent map layers and millisecond cues prefer the matching planned record", async () => {
  const telemetry=diagnosticFixture();
  telemetry.last_intent.cues={
    instrument_layers:{voice:{level:.71,active:true},bass:{level:.63,active:true},
      drums:{level:.18,active:false},other:{level:.41,active:true}},
    instrument_entrances:[{role:"voice",kind:"entry",time_ms:12340,until_ms:12850},
      {role:"bass",kind:"lift",time_ms:12345,until_ms:12400}],
    instrument_spectrum:{warmth:.52,high_balance:.61,harmony_change:null},
  };
  telemetry.last_ack.cues={instrument_layers:{drums:{level:.25,active:true}}};
  const {elements,calls}=harness(false,{idle:{telemetry}});
  await flush();
  const diag=name=>elements["sync-diag-"+name];
  assert.equal(diag("map-cues").hidden,false);
  assert.match(diag("map-source").textContent,/последнего расчёта · 00:12\.345.*не названия инструментов/);
  assert.match(diag("layers").textContent,/3\/4.*Вокал 71\.0%.*Бас 63\.0%.*Ударные 18\.0% \(неактивен\).*Остальное 41\.0%/);
  assert.match(diag("entrances").textContent,/12340 мс.*12850 мс · Вокал · вход.*12345 мс.*Бас · рост уровня/);
  assert.match(diag("spectrum").textContent,/Теплота: 52\.0%.*Баланс верхов: 61\.0%.*нет оценки/);
  assert.equal(calls.length,0);
});

test("map panel uses feature fallback and hides absent evidence without making up a stem", async () => {
  const telemetry=diagnosticFixture();
  const features={position:7.23,instrument_layers:{bass:{level:.44,active:true}},
    instrument_entrances:[{role:"part",kind:"section",time_ms:7200,until_ms:7500}],
    instrument_spectrum:{harmony_change:.31}};
  const overrides={idle:{telemetry,features}};
  const {elements,poll}=harness(false,overrides);
  await flush();
  const diag=name=>elements["sync-diag-"+name];
  assert.match(diag("map-source").textContent,/текущего состояния · 00:07\.230/);
  assert.match(diag("entrances").textContent,/7200 мс.*Структура · секция/);
  assert.match(diag("spectrum").textContent,/Гармонический сдвиг: 31\.0%/);
  assert.doesNotMatch(diag("layers").textContent,/Вокал/);
  overrides.idle.features={};
  await poll();
  assert.equal(diag("map-cues").hidden,true);
});

test("transition slider stores each track and reset is local to that recording",async()=>{
  const street="C · AI · Fixture Track A", talk="C · AI · Fixture Track B";
  const overrides={idle:{track_smoothness:{track:street,value:0,custom:false,default:0}}};
  const {elements,calls,poll}=harness(false,overrides);
  await flush();
  const range=elements["sync-track-smoothness"], reset=elements["sync-track-smoothness-reset"];
  assert.equal(range.disabled,false); assert.equal(reset.disabled,true);
  range.value="65";range.oninput();await range.onchange();
  assert.deepEqual(calls.at(-1),{track:street,value:65});
  assert.equal(range.value,65);
  assert.equal(reset.disabled,false);
  overrides.idle.track_smoothness={track:talk,value:0,custom:false,default:0};await poll();
  assert.equal(range.value,0);
  assert.match(elements["sync-track-smoothness-track"].textContent,/Fixture Track B.*дефолт/);
  overrides.idle.track_smoothness={track:street,value:65,custom:true,default:0};await poll();
  await reset.onclick();
  assert.deepEqual(calls.at(-1),{track:street,value:null});
  assert.equal(range.value,0);
});

test("room map uses configured count, clamps sliders and sends only explicit requests", async () => {
  const profile={schema:1,led_count:200,boundaries:[66,133],approximate:true};
  const {elements,buttons,calls,poll}=harness(false,{idle:{room_profile:profile}});
  await flush();
  const room=id=>elements["sync-room-"+id];
  assert.match(room("source").textContent,/примерные трети/);
  assert.equal(room("count-desk").textContent,"Стол · 66 LED (1–66)");
  assert.equal(room("count-room").textContent,"Комната · 67 LED (67–133)");
  room("edge-1").value="142";
  room("edge-1").oninput();
  assert.equal(room("number-1").value,"132");
  assert.equal(room("count-room").textContent,"Комната · 1 LED (133–133)");
  room("number-1").value="81"; room("number-1").oninput();
  room("number-2").value="80"; room("number-2").oninput();
  assert.equal(room("save").disabled,true);
  assert.equal(room("show").disabled,true);
  assert.equal(calls.length,0);
  room("number-2").value="150"; room("number-2").oninput();
  await buttons.music.onclick();
  assert.equal(room("show").disabled,true);
  const musicCallCount=calls.length;
  await room("form").onsubmit({preventDefault(){}});
  assert.deepEqual(calls.slice(musicCallCount),[{op:"save",boundaries:[81,150]}]);
  assert.match(room("message").textContent,/музыка не менялась/);
  await buttons.stop.onclick();
  await room("show").onclick();
  assert.deepEqual(calls.at(-1),{op:"show",boundaries:[81,150]});
  assert.match(room("test-status").textContent,/#010201.*#010102/);
  await room("reset").onclick();
  assert.deepEqual(calls.at(-1),{op:"reset"});
  await poll();
  assert.equal(room("count-ceiling").textContent,"Потолок · 67 LED (134–200)");
});


test("approved scheduler defaults on and can be switched before music", async () => {
  const {elements, buttons, calls} = harness(true);
  await flush();
  const toggle=elements["sync-scheduler-v2"];
  assert.equal(toggle.checked,true);
  toggle.checked=false;
  await toggle.onchange();
  assert.equal(calls.at(-1).settings.scheduler_v2,false);
  toggle.checked=true;
  await toggle.onchange();
  assert.equal(calls.at(-1).settings.scheduler_v2,true);
  await buttons.music.onclick();
  assert.equal(calls.at(-1).settings.scheduler_v2,true);
  assert.equal(toggle.disabled,true);
  await buttons.stop.onclick();
  assert.equal(toggle.disabled,false);
  toggle.checked=false;
  await toggle.onchange();
  assert.equal(calls.at(-1).settings.scheduler_v2,false);
});


test("room and weak percussion modes are separate and stopped-session only", async () => {
  const {elements, buttons, calls}=harness(true);
  await flush();
  const weak=elements["sync-weak-percussion"],room=elements["sync-room-effects"];
  assert.equal(weak.checked,false); assert.equal(room.checked,false);
  weak.checked=true; await weak.onchange();
  assert.equal(calls.at(-1).settings.weak_percussion,true);
  assert.equal(calls.at(-1).settings.room_effects,false);
  room.checked=true; await room.onchange();
  await buttons.music.onclick();
  assert.equal(calls.at(-1).settings.room_effects,true);
  assert.equal(weak.disabled,true); assert.equal(room.disabled,true);
});


test("catalog mode defaults off and is sent independently", async () => {
  const {elements, buttons, calls}=harness(true);
  await flush();
  const mode=elements["sync-catalog-effect"];
  assert.equal(mode.value,"off");
  mode.value="riff"; await mode.onchange();
  assert.equal(calls.at(-1).settings.catalog_effect,"riff");
  await buttons.music.onclick();
  assert.equal(calls.at(-1).settings.catalog_effect,"riff");
  assert.equal(mode.disabled,true);
});


test("terminal addons receive state, explicit preset apply uses settings-only endpoint",async()=>{
  const events=[],timeline=[],snapshots=[];let bridge;
  const W={rgbTimeline:{update(s){timeline.push(s);}},RGBPresets:{mount(host,b){bridge=b;return {update(s){snapshots.push(s);}};}}};
  const {elements,calls}=harness(true,{window:W,events,idle:{timeline_context:{track:"C · AI · Demo",position_s:12,sensitivity:50},preset_track:"C · AI · Demo"}});
  await flush();
  assert.ok(bridge);
  assert.equal(events.at(-1).type,"rgb-terminal-state");
  assert.equal(timeline.at(-1).timeline_context.position_s,12);
  assert.equal(snapshots.at(-1).preset_track,"C · AI · Demo");
  await bridge.apply({settings:{catalog_effect:"riff"},brightness:3},"A · Импакт");
  assert.equal(calls.at(-1).expected_pilot,"A · Импакт");
  assert.equal(calls.at(-1).settings.catalog_effect,"riff");
  assert.equal(calls.at(-1).op,undefined);
  assert.equal(elements["sync-catalog-effect"].value,"riff");
  assert.equal(elements["sync-level"].value,3);
});


test("vocal height remains opt-in and only changes after Stop", async () => {
  const {elements,buttons,calls}=harness(true);
  await flush();
  const pitch=elements["sync-instrument-reaction"];
  assert.equal(pitch.checked,false);
  pitch.checked=true;await pitch.onchange();
  assert.equal(calls.at(-1).settings.instrument_reaction,true);
  await buttons.music.onclick();assert.equal(pitch.disabled,true);
  await buttons.stop.onclick();assert.equal(pitch.disabled,false);
});

test("fixture startup settings appear at launch and first music command without manual toggling", async()=>{
  const cfg={scheduler_v2:true,weak_percussion:true,room_effects:true,catalog_effect:"auto",color_separation:true,instrument_reaction:false,pilot:"A · Импакт",mode:"Авто",scene:"Орбита",genre:"Поп",palette:"Спектр",hue:"Время",blink:"Мягкий ритм",red:80,sensitivity:50,diversity:65,speed:65,saturation:95,offset:0};
  const {elements,buttons,calls}=harness(true,{idle:{settings:cfg,brightness:3}});
  await flush();
  for(const k of ["scheduler-v2","weak-percussion","room-effects","color-separation"])assert.equal(elements["sync-"+k].checked,true);
  assert.equal(elements["sync-catalog-effect"].value,"auto");
  assert.equal(Number(elements["sync-level"].value),3);
  assert.equal(elements["sync-instrument-reaction"].checked,false);
  await buttons.music.onclick();
  const c=calls.find(c=>c.op==="music");
  assert.equal(c.brightness,3);
  assert.equal(c.settings.catalog_effect,"auto");
  assert.equal(c.settings.weak_percussion,true);
  assert.equal(c.settings.room_effects,true);
  assert.equal(c.settings.color_separation,true);
  assert.equal(c.settings.instrument_reaction,false);
});


test("global +5% is an independent live toggle, not a per-track write",async()=>{
  const {elements,buttons,calls}=harness(true);
  await flush();const extra=elements["sync-extra-smoothing"];
  assert.equal(extra.checked,false);
  await buttons.music.onclick();
  extra.checked=true;await extra.onchange();
  assert.equal(calls.at(-1).op,"settings");
  assert.equal(calls.at(-1).settings.extra_smoothing,true);
  assert.ok(!calls.some(x=>x.op==="track-smoothness"));
  extra.checked=false;await extra.onchange();
  assert.equal(calls.at(-1).settings.extra_smoothing,false);
});


test("session ACK statistics remain read-only, report actual count and no optical or preview proof", async()=>{
  const state={schema:1,active:true,session:"fake",dwell_s:{},transport_ack_classes:{
    schema:1,authority:false,grouped_runs:{entry:{"2–3":{n:24,enough_samples:true,p95_ms:208,max_guard_ms:240}},
      return:{"2–3":{n:1,enough_samples:false,p95_ms:null,max_guard_ms:null}}},
    exact_runs:{entry:{"3":{n:24,enough_samples:true,p95_ms:208}}}}};
  const real=harness(false,{idle:{telemetry:state}});
  await flush();
  const report=real.elements["sync-ack-class-stats"].textContent;
  assert.match(report,/Вход в рисунок · 2–3 участков · 24 ACK/);
  assert.match(report,/p95 208/);
  assert.match(report,/Точно: 3: 24 ACK/);
  assert.match(report,/Возврат к заливке.*недостаточно данных/);
  assert.equal(real.calls.filter(x=>typeof x==="object").length,0);
  const preview=harness(true,{idle:{telemetry:state}});
  await flush();
  assert.match(preview.elements["sync-ack-class-stats"].textContent,/Предпросмотр: реальных замеров нет/);
});


test("automatic local archive opt-out is separate from legacy qualification and frozen during music", async()=>{
  const history={authority:false,n:42,recording:true,continuity_blocked:false};
  const h=harness(false,{idle:{telemetry:{schema:1,active:false,historical_ack_timing:history}}});
  await flush();
  const c=h.elements["sync-history-ack-recording"],legacy=h.elements["sync-persistent-ack-timing"];
  assert.equal(c.checked,true);assert.equal(c.disabled,false);assert.equal(legacy.checked,false);
  assert.match(h.elements["sync-history-ack-status"].textContent,/42 ACK/);
  assert.match(h.elements["sync-history-ack-status"].textContent,/новых эффектов не включают/);
  c.checked=false;await c.onchange();
  assert.equal(h.calls.at(-1).settings.history_ack_recording,false);
  assert.equal(h.calls.at(-1).settings.persistent_ack_timing,false);
  await h.buttons.music.onclick();
  assert.equal(c.disabled,true);
  const n=h.calls.length;c.checked=true;await c.onchange();assert.equal(h.calls.length,n);
});

test("rank default off; diagnostic displays planned/eligible/sent/confirmed and no optical proof",async()=>{
  const pipeline={authority:false,counts:{planned:12,eligible:2,sent:7,ack_verified:6,unverified_reply:1},
    planned:{position_s:50},eligible:{position_s:51,rank:"wave",reason:"legacy_bass_priority"},
    sent:{position_s:51,route:"bulk"},ack:{position_s:51,stage:"ack",route:"bulk",elapsed_ms:200},
    blocked:{position_s:52,reason:"missing_recovery_measurement"},timing_state:"cold",
    hold:{route:"bulk",position_s:50,idle_between_requests_ms:500,ack_to_ack_ms:550}};
  const h=harness(false,{idle:{telemetry:{schema:1,pipeline_proof:pipeline}}});
  await flush();
  const c=h.elements["sync-optional-conflict-rank"],d=h.elements["sync-pipeline-proof-status"];
  assert.equal(c.checked,false);assert.equal(h.elements["sync-same-wire-creative"].checked,false);assert.equal(h.elements["sync-strict-c-priority"].checked,false);
  assert.match(d.textContent,/Рассчитано: 12/);assert.match(d.textContent,/Допущено в окно: 2/);
  assert.match(d.textContent,/Отправлено: 7/);assert.match(d.textContent,/ACK: 6/);
  assert.match(d.textContent,/Не хватает измерений передачи/);assert.match(d.textContent,/500.0 мс/);
  assert.match(d.textContent,/Физический цвет и время свечения не доказаны/);
  c.checked=true;await c.onchange();assert.equal(h.calls.at(-1).settings.optional_conflict_rank,true);
  await h.buttons.music.onclick();assert.equal(c.disabled,true);
});

test("same-wire status reports actual ACK count and latest meaningful logged veto, not generic skips",async()=>{
  const telemetry={schema:1,session:"current",active:true,counts:{same_wire_creative_ack:0},last_decisions:[
    {event:"same_wire_creative_summary",scope:"diagnostic_only",session:"old",reasons:{protected_budget_short:9999},plan_status:"ready"},
    {event:"same_wire_creative_summary",scope:"diagnostic_only",session:"current",reasons:{plan_loading:40},plan_status:"loading"},
    {event:"same_wire_creative_summary",scope:"diagnostic_only",session:"current",reasons:{not_approved_existing_optional:800,predicted_overlap_short:7,protected_budget_short:2,same_wire_predicted_advisory:4},plan_status:"ready"}
  ]};
  const h=harness(false,{idle:{settings:{...harnessConfig(),same_wire_creative:true},telemetry}});
  await flush();const text=h.elements["sync-same-wire-status"].textContent;
  assert.match(text,/0 подтверждённых ACK/);assert.match(text,/план готов/);
  assert.match(text,/слишком короткий прогноз окна рисунка \(7\)/);assert.doesNotMatch(text,/800|9999|загрузка плана/);
  assert.match(text,/Физический показ не подтверждён/);
});
function harnessConfig(){
  return {strict_c_priority:false,same_wire_creative:false,optional_conflict_rank:false,history_ack_recording:true,persistent_ack_timing:false,
    extra_smoothing:false,sync_lock_v2:false,instrument_reaction:false,scheduler_v2:true,weak_percussion:false,room_effects:false,catalog_effect:"off",pilot:"A · Импакт",
    mode:"Авто",scene:"Орбита",genre:"Поп",palette:"Спектр",hue:"Время",blink:"Мягкий ритм",red:80,sensitivity:50,diversity:65,speed:65,saturation:95,offset:0};
}
test("same-wire status distinguishes protected deadline from forecast and no data/preview",async()=>{
  const settings={...harnessConfig(),same_wire_creative:true};
  const telemetry={schema:1,session:"s",active:false,counts:{same_wire_creative_ack:2},last_decisions:[
    {event:"same_wire_creative_summary",scope:"diagnostic_only",session:"s",plan_status:"ready",final:true,reasons:{protected_budget_short:11,predicted_overlap_short:1}}]};
  const h=harness(false,{idle:{settings,telemetry}});await flush();
  const text=h.elements["sync-same-wire-status"].textContent;
  assert.match(text,/Последний сеанс: 2 подтверждённых ACK/);assert.match(text,/не хватает запаса до защищённого акцента C/);
  const missing=harness(false,{idle:{settings,telemetry:{schema:1,session:"s",active:true,counts:{},last_decisions:[]}}});await flush();
  assert.match(missing.elements["sync-same-wire-status"].textContent,/Сводка причин пока не поступила/);
  assert.doesNotMatch(missing.elements["sync-same-wire-status"].textContent,/Чаще всего пропуск/);
  const preview=harness(true,{idle:{settings,telemetry}});await flush();
  assert.match(preview.elements["sync-same-wire-status"].textContent,/Предпросмотр: реальных ACK нет/);
  assert.doesNotMatch(preview.elements["sync-same-wire-status"].textContent,/2 подтверждённых ACK/);
});

test("same-wire summary survives ring eviction only in exact same session",async()=>{
  const settings={...harnessConfig(),same_wire_creative:true};
  const row={event:"same_wire_creative_summary",scope:"diagnostic_only",session:"one",mono_s:120,
      plan_status:"loading",reasons:{plan_loading:13}};
  const idle={settings,telemetry:{schema:1,session:"one",active:true,counts:{},last_decisions:[row]}};
  const h=harness(false,{idle});await flush();
  assert.match(h.elements["sync-same-wire-status"].textContent,/загрузка плана \(13\)/);
  idle.telemetry={...idle.telemetry,last_decisions:[]};await h.poll();await flush();
  assert.match(h.elements["sync-same-wire-status"].textContent,/загрузка плана \(13\)/);
  idle.telemetry={...idle.telemetry,session:"two"};await h.poll();await flush();
  assert.match(h.elements["sync-same-wire-status"].textContent,/Сводка причин пока не поступила/);
  assert.doesNotMatch(h.elements["sync-same-wire-status"].textContent,/загрузка плана \(13\)/);
});


test("source status reports metadata from local player without playback request",async()=>{
 const h=harness(true);await flush();const n=h.calls.length;await h.elements["sync-source-status-check"].onclick();
 assert.equal(h.calls.length,n);assert.match(h.elements["sync-source-status"].textContent,/Test track/);assert.match(h.elements["sync-source-status"].textContent,/пауза/);
});
