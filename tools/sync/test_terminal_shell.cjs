const assert=require("node:assert/strict");
const {test}=require("node:test");
const {readFileSync}=require("node:fs");
const {join}=require("node:path");
const vm=require("node:vm");
const ui=join(__dirname,"../../crates/glowmote-app/ui");
const html=readFileSync(join(ui,"index.html"),"utf8");
const script=readFileSync(join(ui,"terminal-shell.js"),"utf8");
const css=readFileSync(join(ui,"style.css"),"utf8");
const sections=["music","effects","room","timeline","diagnostics","calibration","ab","cinema","native"];
const roleNames=["voice","bass","drums","other"];
function element(dataset={}) {
  return {dataset,hidden:false,value:0,style:{setProperty(k,v){this[k]=v}},title:"",
    keys:new Map(),setAttribute(k,v){this[k]=v;},addEventListener(k,cb){this.keys.set(k,cb);},
    fire(event,data={}){this.keys.get(event)?.(data);},focus(){this.focused=true;},closest(){return this.parent;}};
}
function mount({preview=false,port="8815",initial}={}) {
  const tabs=sections.map(key=>element({terminalTab:key,terminalExtra:["music","effects"].includes(key)?undefined:"true"}));
  const pages=sections.map(key=>element({terminalPage:key}));
  const elements=Object.fromEntries([...html.matchAll(/\bid="([^"]+)"/g)].map(m=>[m[1],element()]));
  for (const key of roleNames) elements["sync-now-role-"+key].parent=element({terminalStem:key});
  Object.assign(elements["sync-level"],{min:"1",max:"3",value:"2"});
  Object.assign(elements["sync-track-smoothness"],{min:"0",max:"100",value:"37"});
  const nav={dataset:{},querySelectorAll:()=>tabs};
  const roomLink=element({terminalGo:"room"}),back=element({terminalGo:"calibration"});
  const cards=[element({calibrationCard:""}),element({calibrationCard:""})];
  const events=[],listeners=new Map();
  const document={body:{dataset:{preview:String(preview)},style:{setProperty(k,v){this[k]=v}}},
    querySelector:q=>q===".terminal-nav"?nav:null,
    querySelectorAll:q=>q==="[data-terminal-go]"?[roomLink,back]:q==="[data-calibration-card]"?cards:pages,getElementById:id=>elements[id],
    addEventListener(name,f){listeners.set(name,f);},
    dispatchEvent(e){events.push(e);listeners.get(e.type)?.(e);}};
  class CustomEvent {constructor(type,{detail}){this.type=type;this.detail=detail;}}
  vm.runInNewContext(script,{document,CustomEvent,window:{rgbTerminalLastState:initial},location:{port}});
  return {nav,roomLink,back,cards,tabs,pages,elements,events,body:document.body,inject(state){document.dispatchEvent(new CustomEvent("rgb-terminal-state",{detail:state}));}};
}
test("shell keeps original control anchors and distinct feature mounts",()=>{
  const ids=[...html.matchAll(/\bid="([^"]+)"/g)].map(m=>m[1]);
  assert.equal(ids.length,new Set(ids).size);
  assert.ok(ids.length>=193,"old IDs remain as working anchors");
  for (const id of ["sync-level","sync-track-smoothness","sync-settings","sync-legacy-presets","sync-diagnostics",
    "sync-monitor","sync-room-map","sync-swatch","sync-composition-swatch","sync-timeline-host","sync-preset-host",
    "music-on","panel-diy","panel-color","scan","disconnect","controls"]) assert.ok(ids.includes(id),id);
  assert.match(html,/id="sync-calibration-host"><!--TERMINAL_CALIBRATION_PANEL-->/);
  for (const key of ["room-effects","weak-percussion","catalog-effect"])
    assert.ok(html.indexOf('id="sync-'+key+'"')>0&&html.indexOf('id="sync-'+key+'"')<html.indexOf('id="sync-preset-host"'));
  assert.ok(html.indexOf('id="sync-scheduler-v2"')>html.indexOf('id="terminal-lab-settings"'));
  const primary=html.slice(html.indexOf('<nav class="terminal-nav"'),html.indexOf('id="terminal-more-panel"'));
  assert.deepEqual([...primary.matchAll(/data-terminal-tab="([^"]+)"/g)].map(m=>m[1]),["music","effects"]);
  assert.match(primary,/id="terminal-more-toggle"/);
  assert.match(html,/id="terminal-more-panel"[^>]* hidden/);
  for (const key of sections.slice(2)) assert.match(html,new RegExp('id="terminal-tab-'+key+'"[^>]*data-terminal-extra="true"'));
  const settingsPage=html.slice(html.indexOf('id="terminal-page-effects"'),html.indexOf('id="terminal-page-timeline"'));
  assert.ok(settingsPage.includes('id="sync-primary-reaction"'));
  assert.ok(!settingsPage.includes('id="sync-native-accent-beta"')&&!settingsPage.includes('id="sync-scheduler-v2"'));
  assert.ok(!html.includes("sync-demo-hold-preset"));
  const generic=html.slice(html.indexOf('id="terminal-source-check"'),html.indexOf('id="sync-effect-preview"'));
  assert.match(generic,/id="sync-source-status-check"/);
  for (const key of sections) {
    assert.match(html,new RegExp('data-terminal-tab="'+key+'"'));
    assert.match(html,new RegExp('data-terminal-page="'+key+'"'));
  }
  for (const asset of ["/terminal-shell.js","/timeline.js","/presets.js","/ab-lab.js"])
    assert.ok(html.includes('<script src="'+asset+'" defer>'));
  assert.equal(html.match(/data-op="(?:music|stop|connect|off)"/g).length,4);
  assert.ok(!/\bfetch\s*\(|WebSocket|navigator\.bluetooth/.test(script));
  assert.match(css,/max-width:740px/);
  assert.match(css,/not\(\[id\^=sync-room-edge-\]\)/);
  assert.ok(!css.includes("#sync-timeline-host:empty"));
});
test("keyboard navigation stays in the visible group and preview keeps native hidden",()=>{
  const {tabs,pages,events,elements}=mount({preview:true});
  const more=elements["terminal-more-toggle"],panel=elements["terminal-more-panel"];
  assert.deepEqual(pages.filter(p=>!p.hidden).map(p=>p.dataset.terminalPage),["music"]);
  assert.equal(tabs.at(-1).hidden,true);
  assert.equal(panel.hidden,true);
  assert.ok(tabs.slice(2,-1).every(t=>t.tabIndex===-1));
  let prevented=false;
  tabs[0].fire("keydown",{key:"End",preventDefault(){prevented=true;}});
  assert.equal(prevented,true);
  assert.equal(more.focused,true);
  assert.deepEqual(pages.filter(p=>!p.hidden).map(p=>p.dataset.terminalPage),["music"]);
  more.fire("click");
  assert.equal(panel.hidden,false);
  more.fire("keydown",{key:"End",preventDefault(){}});
  assert.equal(tabs[7].focused,true);
  assert.deepEqual(pages.filter(p=>!p.hidden).map(p=>p.dataset.terminalPage),["cinema"]);
  tabs[3].fire("click");
  assert.equal(events.at(-1).detail.page,"timeline");
  assert.equal(tabs[3]["aria-pressed"],"true");
  assert.equal(tabs[7]["aria-pressed"],"false");
  assert.deepEqual(pages.filter(p=>!p.hidden).map(p=>p.dataset.terminalPage),["timeline"]);
  tabs[3].fire("keydown",{key:"Escape",preventDefault(){}});
  assert.equal(panel.hidden,true);
  assert.equal(more.dataset.currentExtra,"true");
  assert.equal(more.focused,true);
  assert.deepEqual(pages.filter(p=>!p.hidden).map(p=>p.dataset.terminalPage),["timeline"]);
  const direct=mount({port:script.match(/location.port==="(\d+)"/)[1]});
  assert.deepEqual(direct.pages.filter(p=>!p.hidden).map(p=>p.dataset.terminalPage),["native"]);
});
test("startup paints a received state and authoritative map loss clears stale track and meters",()=>{
  const initial={mode:"music",timeline_context:{track:"verified",position_s:58.246},
    settings:{scheduler_v2:true},track_smoothness:{track:"verified"},pilot_labels:{verified:["Артист","Трек"]},
    features:{mapped:true,position:4.50,sync_quality:95,instrument_layers:{
      voice:{active:true,level:.63},bass:{active:false,level:.17},
    }},telemetry:{active:true,last_ack:{elapsed_ms:19.234}}};
  const {elements,inject}=mount({initial});
  assert.equal(elements["sync-now-playing"].textContent,"Артист — Трек");
  assert.equal(elements["sync-now-time"].textContent,"00:58.246");
  assert.equal(elements["sync-now-role-voice"].value,.63);
  assert.equal(elements["sync-now-role-bass"].parent.dataset.active,"false");
  assert.equal(elements["sync-now-role-other-value"].textContent,"—");
  assert.equal(elements["sync-now-latency"].textContent,"ACK 19.2 мс");
  assert.equal(elements["sync-level"].style["--terminal-progress"],"50.0%");
  inject({...initial,timeline_context:{track:"verified",position_s:null}});
  assert.match(elements["sync-now-playing"].textContent,/Ожидаю/);
  assert.equal(elements["sync-now-time"].textContent,"—:—");
  assert.equal(elements["sync-now-role-voice"].parent.dataset.known,"false");
  assert.equal(elements["sync-now-latency"].textContent,"ACK —");
});


test("Kitty palette changes update only allowed validated CSS tokens",()=>{
  const {body,inject}=mount();
  inject({terminal_theme:{source:"kitty",revision:1,colors:{"--bg":"#202018","--accent":"#c3cd7c","--bogus":"#123456","--ok":"url(bad)"}}});
  assert.equal(body.style["--bg"],"#202018");
  assert.equal(body.style["--accent"],"#c3cd7c");
  assert.equal(body.style["--bogus"],undefined);
  assert.equal(body.style["--ok"],undefined);
  inject({terminal_theme:{source:"kitty",revision:2,colors:{"--bg":"#111111","--accent":"#abcdef"}}});
  assert.equal(body.style["--bg"],"#111111");
  assert.equal(body.dataset.theme,"kitty");
});

test("More, Room shortcut and calibration accordion change only presentation",()=>{
  const {nav,roomLink,back,cards,pages,elements,events}=mount();
  assert.equal(nav.dataset.moreOpen,"false");
  elements["terminal-more-toggle"].fire("click");
  assert.equal(nav.dataset.moreOpen,"true");
  assert.equal(events.length,1); // opening More never activates a page
  roomLink.fire("click");
  assert.deepEqual(pages.filter(p=>!p.hidden).map(p=>p.dataset.terminalPage),["room"]);
  back.fire("click");
  assert.equal(nav.dataset.moreOpen,"true");
  assert.deepEqual(pages.filter(p=>!p.hidden).map(p=>p.dataset.terminalPage),["calibration"]);
  cards[0].open=true;cards[0].fire("toggle");
  cards[1].open=true;cards[1].fire("toggle");
  assert.equal(cards[0].open,false);
  assert.equal(cards[1].open,true);
  assert.equal(elements["sync-calibration-host"].dataset.cardOpen,"true");
  assert.equal(elements["terminal-calibration-back"].hidden,false);
  elements["terminal-calibration-back"].fire("click");
  assert.equal(cards[1].open,false);
  assert.equal(elements["terminal-calibration-back"].hidden,true);
  assert.equal(elements["sync-calibration-host"].dataset.cardOpen,"false");
  assert.ok(events.every(e=>e.type==="rgb-terminal-tab"));
});
