"use strict";
const test=require("node:test");
const assert=require("node:assert/strict");
const vm=require("node:vm");
const fs=require("node:fs");
const path=require("node:path");
const source=fs.readFileSync(path.join(__dirname,"../../crates/glowmote-app/ui/timeline.js"),"utf8");

class Element {
  constructor(tag) { this.tagName=tag; this.children=[]; this.attrs={}; this.textContent=""; this.hidden=false; }
  setAttribute(k,v) { this.attrs[k]=String(v); }
  appendChild(n) { this.children.push(n); return n; }
  replaceChildren(...n) { this.children=n; }
  closest() { return this.ancestorHidden ? {} : null; }
  getClientRects() { return this.hidden ? [] : [{}]; }
  get firstChild() { return this.children[0]; }
}

function fixture() {
  const host=new Element("div"); host.clientWidth=486;
  const calls=[],listeners={};
  const document={
    hidden:false,
    getElementById:id=>id==="sync-timeline-host"?host:null,
    createElement:tag=>new Element(tag),
    createElementNS:(ns,tag)=>new Element(tag),
    addEventListener:(name,fn)=>{listeners[name]=fn;}
  };
  const window={};
  const fetch=(url,opt)=>new Promise(resolve=>calls.push({url,opt,resolve}));
  vm.runInNewContext(source,{window,document,fetch,Date,AbortController});
  return {host,calls,listeners,document,update:s=>window.rgbTimeline.update(s)};
}
const C="C · AI · ";
const state=(name,pos=null,sensitivity=67)=>({timeline_context:name?{track:C+name,position_s:pos,sensitivity}:null});
const map=(name,sensitivity=67)=>({
  schema:1,status:"ready",track:C+name,sensitivity,duration_s:100,position_s:80,
  sections:[{start_s:0,end_s:40,label:"intro"},{start_s:40,end_s:100,label:"chorus"}],
  drops:[{start_s:35,end_s:41,kind:"curtain"}],beats:[1,2],downbeats:[1],
  mix_kicks:[1,2],confirmed_kicks:[1],accepted_kicks:[{time_s:1,accent:true}],
  beat_source:"ai",truncated:false
});
const flush=()=>new Promise(resolve=>setImmediate(resolve));
const receive=(r,x)=>r.resolve({ok:true,json:async()=>x});
const head=host=>host.children[2].children.at(-1);

test("manual C map draws whole track without pretending to have a playhead",async()=>{
  const f=fixture();
  f.update(state("Test"));
  await flush();
  assert.equal(f.calls.length,1);
  assert.equal(f.calls[0].url,"/__sync/timeline");
  assert.equal(f.calls[0].opt.method,"GET");
  assert.equal(f.calls[0].opt.credentials,"same-origin");
  assert.equal(f.calls[0].opt.headers["X-Sync"],"1");
  receive(f.calls[0],map("Test"));
  await flush();
  assert.equal(f.host.children[0].textContent,"Test");
  assert.equal(f.host.children[2].attrs.viewBox,"0 0 486 155");
  assert.equal(f.host.children[2].children.find(e=>e.textContent==="Части C").attrs["font-size"],"11");
  assert.match(f.host.children[1].textContent,/позиция не подтверждена/);
  assert.equal(head(f.host).attrs.visibility,"hidden");
  f.update(state("Test",17.25));
  await flush();
  assert.match(f.host.children[1].textContent,/0:17.2 \/ 1:40.*Вступление/);
  assert.equal(head(f.host).attrs.visibility,"visible");
  const x=head(f.host).attrs.x1;
  f.update(state("Test",55.));
  assert.match(f.host.children[1].textContent,/Припев/);
  assert.notEqual(head(f.host).attrs.x1,x);
  f.update(state("Test",12.));
  assert.equal(head(f.host).attrs.visibility,"visible");
  assert.match(f.host.children[1].textContent,/Вступление/);
  f.host.clientWidth=515;
  f.update(state("Test",12.));
  assert.equal(f.host.children[2].attrs.viewBox,"0 0 515 155");
  assert.equal(f.calls.length,1);
});

test("stale map response is discarded after track/sensitivity change",async()=>{
  const f=fixture();
  f.update(state("Old",8.));
  await flush();
  f.update(state("New",25.,30));
  await flush();
  assert.equal(f.calls.length,2);
  assert.equal(f.calls[0].opt.signal.aborted,true);
  receive(f.calls[0],map("Old"));
  await flush();
  assert.match(f.host.children[0].textContent,/Читаю/);
  receive(f.calls[1],map("New",30));
  await flush();
  assert.equal(f.host.children[0].textContent,"New");
  assert.match(f.host.children[1].textContent,/0:25.0/);
  f.update(state(null));
  assert.match(f.host.children[0].textContent,/Ожидаю/);
});

test("hidden panels fetch nothing, abort pending updates, and do not seek",async()=>{
  const f=fixture();
  f.document.hidden=true;
  f.update(state("Test",1.));
  await flush();
  assert.equal(f.calls.length,0);
  f.document.hidden=false;
  f.host.ancestorHidden=true;
  f.update(state("Test",1.));
  await flush();
  assert.equal(f.calls.length,0);
  f.host.ancestorHidden=false;
  f.update(state("Test",2.));
  await flush();
  assert.equal(f.calls.length,1);
  f.document.hidden=true;
  f.listeners.visibilitychange();
  assert.equal(f.calls[0].opt.signal.aborted,true);
  assert.ok(f.calls.every(c=>c.opt.method==="GET"));
});
