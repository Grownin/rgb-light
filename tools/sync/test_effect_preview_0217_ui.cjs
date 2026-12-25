const assert=require("node:assert/strict");
const {test}=require("node:test");
const fs=require("node:fs"),path=require("node:path"),vm=require("node:vm");
const ui=path.join(__dirname,"../../crates/glowmote-app/ui");
const source=fs.readFileSync(path.join(ui,"effect-preview.js"),"utf8");
const html=fs.readFileSync(path.join(ui,"index.html"),"utf8");
const wait=()=>new Promise(done=>setImmediate(done));
const UID="a".repeat(64)+"-960000",TRACK="C · AI · Test",AUTO="Авто · music CLI";
function live(epoch=1,ledger=1,pos=3) {
  return {mode:"music",settings:{pilot:AUTO},brightness:3,telemetry:{session:"fixture"},
    track_smoothness:{track:TRACK},features:{mapped:true,_diagnostic:{track:TRACK,map_uid:UID,map_epoch:epoch,
      cue_ledger_epoch:[[TRACK,UID],ledger],position_s:pos,generation_s:99.9}}};
}
function response(epoch=1,ledger=1,pos=3){
  return {schema:1,shadow:true,sent:false,active_count:0,status:"ready",count:1,
    binding:{track:TRACK,uid:UID,mode:"music",session:"fixture",epoch,anchor_epoch:null,anchor_generation:null,
      ledger_generation:ledger,requested:AUTO,brightness:3,position_s:pos,frame_generation_s:99.9},
    cue:{id:15,name:"Бас без ударной стены",start_s:2,end_s:6,geometry:[100,100],flip:false},
    blockers:["shadow_only","no_verified_timing","baseline_cadence_unproven","no_verified_pair"],
    palette:{status:"no_verified_pair"},transport:{status:"no_verified_timing",observed:"warm"}};
}
function mount({defer=false}={}) {
  const calls=[],nodes={},handlers={},replies=[],nav={count:0};
  function node(id) {
    const callbacks={};
    return {id,open:false,hidden:false,textContent:"",addEventListener(k,cb){callbacks[k]=cb;},
      click(){callbacks.click?.({});},emit(k){callbacks[k]?.({});},scrollIntoView(){}};
  }
  for(const id of ["sync-effect-preview","sync-effect-preview-status","sync-effect-preview-cue","sync-effect-preview-geometry",
    "sync-effect-preview-blockers","sync-effect-preview-calibrate","terminal-tab-calibration","sync-palette-test",
    "sync-effect-calibration-bulk","terminal-page-diagnostics"]) nodes[id]=node(id);
  nodes["terminal-tab-calibration"].addEventListener("click",()=>{nav.count++;emit("rgb-terminal-tab",{page:"calibration"});});
  nodes["terminal-page-diagnostics"].hidden=true;
  const win={rgbTerminalLastState:live()};
  const emit=(event,detail)=>handlers[event]?.({detail});
  let clock=10000;
  vm.runInNewContext(source,{location:{origin:source.match(/location.origin !== "(http:\/\/127\.0\.0\.1:\d+)"/)[1]},
    document:{getElementById:id=>nodes[id],addEventListener:(e,cb)=>handlers[e]=cb},
    window:win,Date:{now:()=>clock},AbortSignal,
    fetch(url,opts){calls.push([url,opts]);return defer?new Promise(resolve=>replies.push(resolve)):
      Promise.resolve({ok:true,json:async()=>response()});}
  });
  return {calls,nodes,nav,replies,step:s=>{clock+=1000;emit("rgb-terminal-state",s);},
    go:page=>emit("rgb-terminal-tab",{page}),open:()=>{nodes["sync-effect-preview"].open=true;nodes["sync-effect-preview"].emit("toggle");},
    close:()=>{nodes["sync-effect-preview"].open=false;nodes["sync-effect-preview"].emit("toggle");}};
}
test("collapsed card sends nothing, opening only GET, reports shadow and blocked reasons",async()=>{
  assert.match(html,/<details id="sync-effect-preview" class="terminal-frame-card">/);
  const m=mount();m.go("diagnostics");m.step(live());await wait();assert.equal(m.calls.length,0);
  m.open();await wait();assert.equal(m.calls.length,1);
  assert.equal(m.calls[0][0],"/__sync/effect-preview");assert.equal(m.calls[0][1].method,"GET");
  assert.equal(m.calls[0][1].body,undefined);
  assert.match(m.nodes["sync-effect-preview-status"].textContent,/НЕ ОТПРАВЛЕНО.*UID aaaaaaaa/);
  assert.match(m.nodes["sync-effect-preview-cue"].textContent,/№15.*Бас/);
  assert.match(m.nodes["sync-effect-preview-geometry"].textContent,/A 100 \/ B 100.*не последний отправленный кадр/);
  assert.match(m.nodes["sync-effect-preview-blockers"].textContent,/нет двойного цифрового подтверждения пары/);
  assert.match(m.nodes["sync-effect-preview-blockers"].textContent,/не доказано свободное окно исходного C/);
  m.close();m.step(live());await wait();assert.equal(m.calls.length,1);
});
test("seek and new cue generation discard outstanding result",async()=>{
  const m=mount({defer:true});m.go("diagnostics");m.open();assert.equal(m.calls.length,1);
  m.step(live(2,2,4));m.replies.shift()({ok:true,json:async()=>response()});await wait();
  assert.doesNotMatch(m.nodes["sync-effect-preview-cue"].textContent,/№15/);
  m.step(live(2,2,4));assert.equal(m.calls.length,2);
  m.replies.shift()({ok:true,json:async()=>response(2,2,4)});await wait();
  assert.match(m.nodes["sync-effect-preview-cue"].textContent,/№15/);
  m.step(live(2,2,8));assert.doesNotMatch(m.nodes["sync-effect-preview-cue"].textContent,/№15/);
});
test("navigation only opens existing optical controls, never clicks hardware probe",async()=>{
  const m=mount();m.nodes["sync-effect-preview-calibrate"].click();await wait();
  assert.equal(m.nav.count,1);assert.equal(m.nodes["sync-palette-test"].open,true);
  assert.equal(m.nodes["sync-effect-calibration-bulk"].open,true);assert.equal(m.calls.length,0);
});
