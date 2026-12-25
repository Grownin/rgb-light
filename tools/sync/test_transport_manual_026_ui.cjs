const assert=require("node:assert/strict");
const {test}=require("node:test");
const fs=require("node:fs");
const path=require("node:path");
const vm=require("node:vm");
const ui=path.join(__dirname,"../../crates/glowmote-app/ui");
const html=fs.readFileSync(path.join(ui,"palette-test.html"),"utf8");
const source=fs.readFileSync(path.join(ui,"palette-test.js"),"utf8");

function mount(preview=false) {
  let now=100000;
  let listeners={}, clicks=[], reads=0, timers=[];
  const node=()=>({value:"",children:[],disabled:false,textContent:"",
    append(...xs){this.children.push(...xs);},replaceChildren(...xs){this.children=xs;},
    addEventListener(name, callback){this[name]=callback;}});
  const ids=Object.fromEntries([...html.matchAll(/id="([^"]+)"/g)].map(([_,k])=>[k,node()]));
  const panel=ids["sync-palette-test"];
  panel.querySelectorAll=()=>[];
  delete ids["sync-optical-form"]; // isolate test controls, no optical inputs needed
  const field=key=>ids["sync-speed-test-"+key];
  field("runs").value="2";
  const data={results:{},preview,remaining_ms:0,recovery_after_runs:null};
  vm.runInNewContext(source,{
    document:{getElementById:k=>ids[k],createElement:node,addEventListener:(k,cb)=>{listeners[k]=cb;}},
    location:{origin:source.match(/location.origin !== "(http:\/\/127\.0\.0\.1:\d+)"/)[1]},
    window:{rgbTerminalLastState:{mode:"idle"}}, AbortSignal, Date:{now:()=>now},
    setTimeout(cb){timers.push(cb);return timers.length;},clearTimeout(){},
    fetch:async (url,opts)=>{
      assert.equal(url,"/__sync/transport-test");assert.equal(opts.headers["X-Sync"],"1");
      const body=opts.body&&JSON.parse(opts.body);
      if (!body) {reads++;return {ok:true,json:async()=>data};}
      clicks.push(body);
      if (preview) return {ok:true,json:async()=>({preview:true,runs:body.runs||1})};
      if (body.op==="bulk") return {ok:true,json:async()=>{
        const k="bulk:"+body.runs;
        data.results[k]={count:1,sessions:1,age_s:0,p50_ms:200,p95_ms:210,max_ms:221};
        data.recovery_after_runs=body.runs;data.remaining_ms=1250;
        return {...data,key:k,ack_ms:221,recorded:true};
      }};
      assert.equal(body.op,"recover");
      return {ok:true,json:async()=>{
        data.results["recovery:2"]={count:1,sessions:1,age_s:0,p50_ms:88,p95_ms:88,max_ms:88,
          gap_from_bulk_ack:{p50_ms:1300,p95_ms:1300,max_ms:1300}};
        data.recovery_after_runs=null;data.remaining_ms=1250;
        return {...data,key:"recovery:2",ack_ms:88,gap_from_bulk_ack_ms:1300,recorded:true};
      }};
    }
  });
  return {field,clicks,get reads(){return reads;},tabs:ids["sync-transport-test"],
          advance(ms){now+=ms;const batch=timers;timers=[];batch.forEach(cb=>cb());},
          state:mode=>listeners["rgb-terminal-state"]?.({detail:{mode}})};
}
test("no automatic writes on open, change, cooldown, refresh or close; exact 100 + 100 and one recovery per click",async()=>{
  const m=mount();
  assert.equal(m.clicks.length,0);
  assert.equal(m.field("recover").disabled,true);
  m.tabs.open=true;await m.tabs.toggle();
  assert.equal(m.reads,1);assert.equal(m.clicks.length,0);
  m.field("runs").value="2";
  await m.field("run").onclick();
  assert.deepEqual(m.clicks,[{op:"bulk",runs:2}]);
  assert.match(m.field("status").textContent,/100 \+ 100 LED.*221 мс/);
  assert.equal(m.field("run").disabled,true);
  assert.equal(m.field("recover").disabled,true);
  m.advance(1300);
  assert.equal(m.field("recover").disabled,false);
  assert.equal(m.clicks.length,1);
  await m.field("recover").onclick();
  assert.deepEqual(m.clicks,[{op:"bulk",runs:2},{op:"recover"}]);
  assert.match(m.field("status").textContent,/ACK 88 мс.*1300 мс/);
  assert.match(m.field("results").children.at(-1).textContent,/после 2 участков.*p95 88.*пауза после bulk.*1300/);
  m.tabs.open=false;await m.tabs.toggle();
  m.advance(3000);assert.equal(m.clicks.length,2);
});
test("playing, preview, option allowlist and reading never start a measurement",async()=>{
  const m=mount(true);
  m.state("music");await m.field("run").onclick();
  assert.deepEqual(m.clicks,[]);
  m.state("idle");
  m.field("runs").value="37";await m.field("run").onclick();
  assert.deepEqual(m.clicks,[]);
  m.field("runs").value="15";await m.field("run").onclick();
  assert.deepEqual(m.clicks,[{op:"bulk",runs:15}]);
  assert.match(m.field("status").textContent,/Предпросмотр: 15 участков.*замера не было/);
  assert.equal(m.field("recover").disabled,true);
  await m.field("refresh").onclick();
  assert.equal(m.reads,1);assert.equal(m.clicks.length,1);
});
