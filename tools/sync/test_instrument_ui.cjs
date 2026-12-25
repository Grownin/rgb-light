const {test}=require("node:test");
const assert=require("node:assert/strict");
const vm=require("node:vm");
const {readFileSync}=require("node:fs");
const {join}=require("node:path");
const src=readFileSync(join(__dirname,"../../crates/glowmote-app/ui/instrument-lab.js"),"utf8");
class El{
  constructor(tag="div"){this.tag=tag;this.children=[];this.dataset={};this.listeners={};this.value="";this.open=false;this.textContent="";}
  append(...a){this.children.push(...a);}
  replaceChildren(...a){this.children=a;}
  setAttribute(k,v){this[k]=v;}
  addEventListener(k,cb){this.listeners[k]=cb;}
  fire(k,event={}){this.listeners[k]?.(event);}
  get options(){return this.children;}
  get childElementCount(){return this.children.length;}
}
const tick=()=>new Promise(r=>setImmediate(r));
const key="C · AI · Test";
function mount(){
  const nodes=Object.fromEntries(["lab","track","status","data","source","refresh"].map(k=>[k,new El()]));
  const events={},requests=[];
  const doc={getElementById:id=>nodes[id.replace("sync-instrument-","")],createElement:tag=>new El(tag),createElementNS:(_,tag)=>new El(tag),addEventListener:(k,cb)=>events[k]=cb};
  const fetch=async(url,opts)=>{
    assert.equal(url,"/__sync/instruments");
    const body=JSON.parse(opts.body);requests.push(body);
    const j=body.op==="catalog"?{tracks:[key]}:{status:"ready",track:key,coverage:"short-windows",position_s:null,
      windows:[{start_ms:47000,end_ms:51000,voice_present:true,pitch_status:"reliable",median_f0_hz:220,pitch_range_hz:[215,230],reliable_frames:20,total_frames:30,trend:"stable",samples:[{time_ms:47000,f0_hz:220},{time_ms:48000,f0_hz:null},{time_ms:49000,f0_hz:223}]},
        {start_ms:52000,end_ms:53000,voice_present:null,pitch_status:"unknown",median_f0_hz:null,reliable_frames:0,total_frames:10,samples:[]}],
      cues:[{start_ms:51000,end_ms:52000,role:"other",kind:"entry",source:"C"}],annotations:[]};
    return {ok:true,json:async()=>j};
  };
  vm.runInNewContext(src,{document:doc,fetch,Date,Number,Math,String,Array});
  return {nodes,events,requests};
}
test("instrument panel does not query until expanded on the proper tab; reads only the exact chosen C map",async()=>{
  const {nodes,events,requests}=mount();
  events["rgb-terminal-state"]({detail:{timeline_context:{track:key}}});
  await tick();assert.equal(requests.length,0);
  events["rgb-terminal-tab"]({detail:{page:"timeline"}});
  await tick();assert.equal(requests.length,0);
  nodes.lab.open=true;nodes.lab.fire("toggle");await tick();await tick();
  assert.equal(requests[0].op,"catalog");assert.deepEqual(requests[1],{op:"read",track:null});
  nodes.track.value=key;nodes.track.fire("change");await tick();await tick();
  assert.deepEqual(requests.at(-1),{op:"read",track:key});
  assert.match(nodes.status.textContent,/проверенного/);
  const articles=nodes.data.children.filter(x=>x.tag==="article");
  assert.equal(articles.length,2);
  assert.ok(articles[0].children.some(x=>x.tag==="svg"));
  assert.ok(!articles[1].children.some(x=>x.tag==="svg"));
  assert.ok(articles[1].children.some(x=>/Ｆ0|F0 —/.test(x.textContent)));
});
