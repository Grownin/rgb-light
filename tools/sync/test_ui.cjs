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

function harness(preview) {
  const calls = [];
  const elements = {};
  const ids = [...html.matchAll(/ id="([^"]+)"/g)].map(match => match[1]);
  assert.equal(ids.length, new Set(ids).size, "all IDs must be unique");
  for (const id of ids) elements[id] = {style:{}, dataset:{}, hidden:true, value:"",
      add(option){this.value = option.value;}, replaceChildren(){this.value = "";}};
  const buttons = {};
  for (const [, op] of html.matchAll(/data-op="([^"]+)"/g)) {
    buttons[op] = {dataset:{op}, setAttribute(k,v){this[k] = v;}, getAttribute(k){return this[k];}};
  }
  const root = elements["pc-sync"];
  root.querySelector = q => q.startsWith("#") ? elements[q.slice(1)] : buttons.cinema;
  root.querySelectorAll = () => Object.values(buttons);
  elements["sync-monitor"].add = option => {elements["sync-monitor"].value = option.value;};
  const config = {pilot:"A · Импакт",mode:"Авто",scene:"Орбита",genre:"Поп",palette:"Спектр",hue:"Время",
                  blink:"Мягкий ритм",red:80,sensitivity:50,diversity:65,speed:65,saturation:95,offset:0};
  const choices = Object.fromEntries(Object.entries(config).filter(([,v])=>typeof v==="string").map(([k,v])=>[k,[v]]));
  const ctx = {
    localStorage:{getItem(){return null;}, setItem(key,val){this[key] = val;}},
    location:{origin:"http://127.0.0.1:8485"},
    document:{getElementById: id => elements[id]},
    Option:class {constructor(text,value){this.value=value;}},
    setInterval(){}, AbortSignal,
    showConnected(name){calls.push(name);},
    showPower(on){calls.push(on);},
    async fetch(url,options) {
      if (url === "/__sync/monitors") return {ok:true,json:async()=>["DP-1"]};
      const body = options.body ? JSON.parse(options.body) : null;
      if (body) calls.push(body);
      const state = {device:"ISP-ABC123", color:"00ff00", brightness:2, limit:3,
                     settings:config, choices, zones:["#030200","#000302","#030002"],
                     mode:body?.op || "idle", preview};
      return {ok:true,json:async()=>state};
    }
  };
  vm.runInNewContext(source, ctx);
  return {elements, buttons, calls};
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
  assert.equal(calls[1],"ISP-ABC123");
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
