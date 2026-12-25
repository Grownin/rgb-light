const assert=require("node:assert/strict");
const {test}=require("node:test");
const fs=require("node:fs");
const path=require("node:path");
const vm=require("node:vm");
const ui=path.join(__dirname,"../../crates/glowmote-app/ui");
const html=fs.readFileSync(path.join(ui,"palette-test.html"),"utf8");
const script=fs.readFileSync(path.join(ui,"controller-probe.js"),"utf8");
const flush=()=>new Promise(ok=>setImmediate(ok));
function mock({preview=false}={}) {
  let epoch=0,timers=new Map(),timerId=0,listener=null,defer=null,sequence=0,reads=0,lastAck=null;
  const calls=[], nodes={};
  const element=()=>({textContent:"",value:"",children:[],disabled:false,checked:false,
    replaceChildren(...args){this.children=args;},append(...args){this.children.push(...args);},
    addEventListener(k,cb){this[k]=cb;}});
  for (const match of html.matchAll(/id="sync-controller-([^"]+)"/g)) nodes[match[1]]=element();
  nodes.style.value="0";
  const tabs=Object.fromEntries(["accent","zones","pixel","native"].map(key=>[key,Object.assign(element(),{
    dataset:{probeTab:key},setAttribute(name,value){this[name]=value;}
  })]));
  const pages=Object.fromEntries(Object.keys(tabs).map(key=>[key,Object.assign(element(),{dataset:{probePage:key}})]));
  nodes.probe.querySelectorAll=selector=>selector==="[data-probe-tab]"?Object.values(tabs):Object.values(pages);
  const ready={preview,idle:true, valid_map:true,supported:false,can_defer:false,deferred_available:true,can_native_return:false,native_return_available:true,
    audition_available:true,audition_wait_ms:0,audition:{available:true,cues:[{
      cue_id:"a".repeat(32),track:"Fixture C",position_ms:27120,section:"verse",expected_rgb:"#000001",
      projected_ms:515,manual_hold_ms:1250,simulated_selected_send_max_ms:25}]},
    history:[],region:[44,45,46],pixel_available:[],wait_ms:0,expires_in_ms:0,active:null};
  const answer=()=>{
    const trial=ready.history.at(-1);
    return {...ready,trial};
  };
  function ack(kind,fields={}) {
    ready.active={kind,id:String(++sequence).padStart(32,"0"),ack_ms:90,...fields};
    ready.history.push(ready.active);
    lastAck=epoch;ready.wait_ms=1250;ready.expires_in_ms=120000;ready.supported=true;
  }
  vm.runInNewContext(script,{
    location:{origin:script.match(/location.origin !== "(http:\/\/127\.0\.0\.1:\d+)"/)[1]},
    document:{getElementById:k=>nodes[k.replace("sync-controller-","")],createElement:element,
      addEventListener:(k,cb)=>{listener=cb;}},
    Date:{now:()=>epoch}, AbortSignal,
    window:{confirm(){throw new Error("No browser modal allowed");}},
    setTimeout(cb,delay){const id=++timerId;timers.set(id,{cb,at:epoch+delay});return id;},
    clearTimeout(id){timers.delete(id);},
    fetch:async (url,opts)=>{
      assert.equal(url,"/__sync/controller-probe");
      assert.equal(opts.headers["X-Sync"],"1");
      assert.equal(Object.hasOwn(opts.headers,"X-Rgb-Probe"),false);
      const data=opts.body?JSON.parse(opts.body):null;
      if (data) {
        calls.push(data);
        switch(data.op) {
          case "baseline": ack("baseline");ready.can_defer=true;ready.can_native_return=false;ready.pixel_available=[0,1,2];break;
          case "pixel": ack("pixel",{index:44,led:45,baseline_rgb:"#010201",sent_rgb:["#010102"]});
            ready.can_defer=false;ready.pixel_available=[1,2];break;
          case "native": {
            const fresh=ready.active?.kind==="baseline"&&ready.can_defer;
            ack("native",{style:data.style,sent_rgb:["#040300","#040003"]});
            ready.can_native_return=fresh&&[1,7].includes(data.style);
            ready.can_defer=false;ready.pixel_available=[];break;
          }
          case "accent_short_audition":
          case "accent_audition":
            assert.deepEqual(data,{op:data.op,cue_id:"a".repeat(32),consent:true});
            return new Promise(ok=>{defer=()=>{
              ack(data.op,{request_ms:1400,cue:ready.audition.cues[0],audition:{
                outcome:"cancelled_static_acknowledged",actual_rgb:"#010201",native_ms:40,hold_ms:1250,return_ms:82}});
              ready.supported=false;ready.can_defer=false;ready.can_native_return=false;ready.pixel_available=[];
              ready.audition_wait_ms=2000;ok({ok:true,json:async()=>answer()});
            };});
          case "native_return":
            assert.equal(data.id,ready.active.id);assert.equal(data.motion_seen,true);
            ack("native_return",{request_ms:112,native_return:{style:ready.active.style,rgb:"#010201",
                enter_ms:12,fill_ms:89,total_ms:101}});
            ready.can_native_return=false;ready.can_defer=false;ready.supported=false;break;
          case "observe": ready.active.observation=data.observation;break;
          case "deferred_pattern":
          case "deferred": return new Promise(ok=>{defer=()=>{ack("deferred",{request_ms:2343,
            deferred:{groups:data.groups||2,outcome:"cancelled",stage_ms:171,reveal_confirmed:false}});
            ready.can_defer=false;ready.pixel_available=[];ready.supported=false;
            ok({ok:true,json:async()=>answer()});};});
          case "abort": defer();return {ok:true,json:async()=>({cancel_requested:true})};
        }
      }
      if (!data) {
        reads++;
        if (lastAck!==null) {
          ready.expires_in_ms=Math.max(0,lastAck+120000-epoch);
          ready.wait_ms=Math.max(0,lastAck+1250-epoch);
          if (ready.expires_in_ms===0) {
            ready.supported=false;ready.pixel_available=[];ready.active=null;ready.can_defer=false;
          }
        }
      }
      return {ok:true,json:async()=>data?answer():ready};
    }
  });
  return {nodes,calls,tabs,pages,get reads(){return reads;},
    state:mode=>{ready.idle=mode==="idle";listener({detail:{mode}});},
    advance(ms){
      epoch+=ms;
      for (const [id,job] of [...timers]) if (job.at<=epoch&&timers.delete(id)) job.cb();
    },
    async open(){nodes.probe.open=true;nodes.probe.toggle();await flush();}};
}

test("no actions on open/preview/change/select; base, exact pixel and user observation are separate clicks",async()=>{
  const {nodes,calls,open,advance,state}=mock();
  await open();assert.deepEqual(calls,[]);
  assert.equal(nodes.pixel.disabled,true);assert.equal(nodes.native.disabled,true);
  state("music");await nodes.baseline.onclick();assert.deepEqual(calls,[]);
  state("idle");await flush();await nodes.baseline.onclick();assert.deepEqual(calls,[{op:"baseline"}]);
  await nodes.pixel.onclick();assert.equal(calls.length,1);
  advance(1280);assert.equal(calls.length,1);
  nodes.target.value="0";nodes.target.onchange();assert.equal(calls.length,1);
  await nodes.pixel.onclick();assert.deepEqual(calls[1],{op:"pixel",slot:0});
  assert.match(nodes.status.textContent,/LED 45.*индекс 44.*#010201 → #010102/);
  await nodes.match.onclick();assert.equal(calls[2].op,"observe");
  assert.equal(calls[2].observation,"as_expected");
  assert.match(nodes.status.textContent,/глазами: как описано/);
  const p=mock({preview:true});await p.open();await p.nodes.baseline.onclick();
  assert.deepEqual(p.calls,[]);assert.match(p.nodes["controls-state"].textContent,/Предпросмотр/);
});

test("inline consent replaces blocking modal, excludes styles 8/9, and is consumed by one manual click",async()=>{
  const m=mock();const n=m.nodes;await m.open();await n.baseline.onclick();m.advance(1300);
  m.tabs.native.click();
  n.style.value="1";n.style.onchange();
  assert.equal(n.native.disabled,true);
  await n.native.onclick();await n.deferred.onclick();
  assert.deepEqual(m.calls,[{op:"baseline"}]);
  assert.match(n["controls-state"].textContent,/Подтверди выбранный движущийся стиль/);
  n["motion-ok"].checked=true;n["motion-ok"].onchange();assert.equal(m.calls.length,1);
  n.style.value="9";n.style.onchange();await n.native.onclick();assert.equal(m.calls.length,1);
  n.style.value="1";n.style.onchange();
  assert.equal(n["motion-ok"].checked,false);
  n["motion-ok"].checked=true;n["motion-ok"].onchange();await n.native.onclick();
  assert.deepEqual(m.calls[1],{op:"native",style:1,motion_ok:true});
  assert.equal(n["motion-ok"].checked,false);
  assert.match(n.status.textContent,/#040300.*#040003/);
  m.advance(1300);
  assert.equal(n.static.disabled,false);
  await n.baseline.onclick();m.advance(1300);
  await n.abort.onclick();assert.equal(m.calls.length,3);
  n["seen-baseline"].checked=true;n["seen-baseline"].onchange();
  assert.equal(m.calls.length,3);
  const pending=n.deferred.onclick();await flush();
  assert.equal(n.abort.disabled,false);
  assert.equal(n["seen-baseline"].checked,false);
  await n.abort.onclick();await pending;
  assert.deepEqual(m.calls.slice(-2),[{op:"deferred"},{op:"abort"}]);
  assert.match(n.status.textContent,/ответ моста.*cancelled.*ACK загрузки 171/);
  assert.doesNotMatch(n.status.textContent,/финал без отдельного ACK/);
});

test("exact 3/6/12 manual zone probes require fresh baseline and explicit consent",async()=>{
  const m=mock(),n=m.nodes;await m.open();
  for (const groups of [3,6,12]) {
    const key="deferred-"+groups;
    await n[key].onclick(); // no fresh baseline
    await n.baseline.onclick();m.advance(1300);
    const before=m.calls.length;
    await n[key].onclick();assert.equal(m.calls.length,before);
    n["seen-baseline"].checked=true;n["seen-baseline"].onchange();
    const pending=n[key].onclick();await flush();
    assert.deepEqual(m.calls.at(-1),{op:"deferred_pattern",groups,baseline_seen:true});
    await n.abort.onclick();await pending;
    assert.match(n.status.textContent,new RegExp("ожидаемо зон: "+groups));
    await n.match.onclick();assert.equal(m.calls.at(-1).op,"observe");
    m.advance(1300);
    for (const check of ["deferred","deferred-3","deferred-6","deferred-12","pixel","native"])
      assert.equal(n[check].disabled,true);
  }
});

test("native return one manual consented click, no repeat, separate observation",async()=>{
  const m=mock(),n=m.nodes;await m.open();
  assert.equal(n["native-return"].disabled,true);await n["native-return"].onclick();
  assert.equal(m.calls.length,0);
  await n.baseline.onclick();m.advance(1300);
  n.style.value="7";n.style.onchange();n["motion-ok"].checked=true;n["motion-ok"].onchange();
  await n.native.onclick();await n["native-return"].onclick();
  assert.equal(m.calls.length,2);
  m.advance(1300);
  assert.equal(n["native-return"].disabled,true);
  n["return-motion"].checked=true;n["return-motion"].onchange();
  assert.equal(m.calls.length,2);assert.equal(n["native-return"].disabled,false);
  await n["native-return"].onclick();
  assert.deepEqual(m.calls[2],{op:"native_return",id:"00000000000000000000000000000002",motion_seen:true});
  assert.match(n.status.textContent,/DEN отправлен без ACK.*DOOD ACK 89.*до ACK 101/);
  assert.equal(n["return-motion"].checked,false);
  await n.match.onclick();assert.equal(m.calls.at(-1).op,"observe");
  m.advance(1300);await n["native-return"].onclick();
  assert.equal(n["native-return"].disabled,true);assert.equal(m.calls.length,4);
});

test("one cue selection consent and one audition; abort suppresses dark, no auto-repeat",async()=>{
  const m=mock(),n=m.nodes;await m.open();
  assert.equal(n["accent-run"].disabled,true);
  n["accent-choice"].value="a".repeat(32);n["accent-choice"].onchange();
  assert.match(n["accent-info"].textContent,/27.120.*515.*1250/);
  await n["accent-run"].onclick();assert.deepEqual(m.calls,[]);
  await n.baseline.onclick();m.advance(1300);
  assert.equal(n["accent-run"].disabled,true);
  n["accent-consent"].checked=true;n["accent-consent"].onchange();
  assert.equal(m.calls.length,1);
  const pending=n["accent-run"].onclick();await flush();
  assert.deepEqual(m.calls[1],{op:"accent_audition",cue_id:"a".repeat(32),consent:true});
  assert.equal(n.abort.disabled,false);
  await n.abort.onclick();await pending;
  assert.match(n.status.textContent,/отменено: известный статический цвет ACK.*#010201/);
  assert.equal(n["accent-consent"].checked,false);
  m.advance(2200);await n["accent-run"].onclick();
  assert.equal(m.calls.length,3);
  await n.match.onclick();assert.equal(m.calls[3].op,"observe");
});

test("expired base, timer and reopen refresh read-only and recover with one new base",async()=>{
  const m=mock(),n=m.nodes;await m.open();
  await n.baseline.onclick();
  assert.match(n["controls-state"].textContent,/Пауза/);
  m.advance(1270);
  n["seen-baseline"].checked=true;n["seen-baseline"].onchange();
  assert.equal(n.deferred.disabled,false);
  const readsBefore=m.reads;
  m.advance(120000);await flush();
  assert.equal(m.reads,readsBefore+1);
  assert.equal(m.calls.length,1);
  assert.equal(n.deferred.disabled,true);
  assert.equal(n["seen-baseline"].checked,false);
  assert.equal(n.baseline.disabled,false);
  assert.match(n["controls-state"].textContent,/истекла/);
  n.probe.open=false;n.probe.toggle();
  await m.open();assert.equal(m.reads,readsBefore+2);
  await n.baseline.onclick();
  assert.equal(m.calls.length,2);
  assert.match(n.status.textContent,/База 100\+100/);
});

test("controller starts at accent and tabs are read-only; switching clears old consent",async()=>{
  const m=mock();await m.open();
  assert.equal(m.pages.accent.hidden,false);
  assert.equal(m.pages.zones.hidden,true);
  m.tabs.zones.click();assert.equal(m.pages.zones.hidden,false);
  assert.deepEqual(m.calls,[]);
  await m.nodes.baseline.onclick();m.advance(1300);
  m.nodes["seen-baseline"].checked=true;m.nodes["seen-baseline"].onchange();
  assert.equal(m.nodes["seen-baseline"].checked,true);
  m.tabs.native.click();m.tabs.zones.click();
  assert.equal(m.nodes["seen-baseline"].checked,false);
  assert.equal(m.nodes.deferred.disabled,true);
  assert.equal(m.calls.length,1);
});

test("short calibration needs its own consent and is one shot",async()=>{
  const m=mock(),n=m.nodes;await m.open();
  n["accent-choice"].value="a".repeat(32);n["accent-choice"].onchange();
  await n.baseline.onclick();m.advance(1300);
  assert.equal(n["short-run"].disabled,true);
  n["short-consent"].checked=true;n["short-consent"].onchange();
  const pending=n["short-run"].onclick();await flush();
  assert.deepEqual(m.calls[1],{op:"accent_short_audition",cue_id:"a".repeat(32),consent:true});
  await n.abort.onclick();await pending;
  assert.equal(n["short-consent"].checked,false);
  assert.equal(n["short-run"].disabled,true);
});
