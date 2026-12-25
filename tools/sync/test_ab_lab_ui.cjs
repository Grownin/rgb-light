"use strict";
const {test}=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path"),vm=require("node:vm");
const script=fs.readFileSync(path.join(__dirname,"../../crates/glowmote-app/ui/ab-lab.js"),"utf8");
const A="C · AI · Fixture A",B="C · AI · Fixture B";
const flush=()=>new Promise(r=>setImmediate(r));
function harness(){
 const doc={createElement(tag){return {tag,children:[],style:{},textContent:"",value:"",ownerDocument:doc,
 append(...x){this.children.push(...x);},replaceChildren(...x){this.children=x;},setAttribute(k,v){this[k]=v;},
 getContext(){return {clearRect(){},fillRect(){}};}};}},host=doc.createElement("div");
 const ctx={window:{document:doc,setTimeout,clearTimeout}};vm.runInNewContext(script,ctx);
 const calls=[];let next=null;
 function view(ms){const s={mode:"current",now:{held:{kind:"native",ack_ms:18},wire:{kind:"fill",source_ms:0,rle:[[200,"#000201"]]}},
 window:{commands:2,dwell_ms:{"multi-lit":400},writer_ms:45,denied:{hold:2}},whole:{dwell_ms:{}},generated:100};
 return {status:"ready",window:[0,10000],ms,manifest:{config:{brightness:3,settings:{}}},sides:[s,s],proof:{data:false},proof_full:{equal:1,protected_a:1,protected_b:1},invariants_pass:true};}
 const panel=ctx.window.RGBABLab.mount(host,async req=>{calls.push(req);if(next&&req.op===next.op){const n=next;next=null;return new Promise(r=>n.resolve=r);}
 if(req.op==="start")return {status:"running",job:"owned"};if(req.op==="poll")return {status:"ready",duration_ms:30000};if(req.op==="view")return view(req.ms);if(req.op==="cancel")return {status:"cancelled"};throw Error("No playback API permitted");});
 const nodes=function walk(n){return [n,...n.children.flatMap(walk)];}(host);
 const row=t=>nodes.find(n=>n.tag==="label"&&n.textContent===t+" ").children[0],button=t=>nodes.find(n=>n.tag==="button"&&n.textContent===t);
 const run=button("Сравнить всю карту");return {calls,nodes,row,run,panel,view,update:()=>panel.update({choices:{pilot:["A live",A,B]},preset_track:A}),defer(op){return next={op};}};
}
test("initial state never runs; explicit start uses same map, current vs only vocal height; seek and display never touch playback",async()=>{
 const h=harness();h.update();h.update();assert.equal(h.calls.length,0);assert.equal(h.row("Карта C").value,A);
 await h.run.onclick();assert.deepEqual(h.calls.map(x=>x.op),["start","poll","view"]);assert.equal(h.calls[0].a,"current");assert.equal(h.calls[0].b,"pitch-on");
 assert(h.nodes.some(n=>n.textContent.includes("Эффект прошивки: пиксели неизвестны")));assert(h.nodes.some(n=>n.textContent.includes("hold (2)")));
 const s=h.row("Секунда");s.value="12.5";await s.onchange();assert.equal(h.calls.at(-1).ms,12500);const stage=h.row("Что показать");stage.value="wire";stage.onchange();assert(h.nodes.some(n=>n.textContent.includes("LED 1: #000201")));
 assert.equal(h.calls.length,4);
});
test("simultaneous comparison cannot duplicate worker; cancelled in-flight result cannot render",async()=>{
 const h=harness();h.update();const d=h.defer("start"),p=h.run.onclick();const p2=h.run.onclick();await flush();assert.equal(h.calls.length,1);
 await h.row("Карта C").onchange();d.resolve({job:"old",status:"running"});await Promise.all([p,p2]);assert.deepEqual(h.calls.map(x=>x.op),["start","cancel"]);assert.equal(h.calls.at(-1).job,"old");assert.equal(h.run.disabled,false);
});
test("cancel invalidates late seek view and removes all stale projected state",async()=>{
 const h=harness();h.update();await h.run.onclick();const d=h.defer("view"),s=h.row("Секунда");s.value="19";const pending=s.onchange();
 await h.row("Карта C").onchange();d.resolve(h.view(19000));await pending;assert(!h.nodes.some(n=>n.textContent.includes("0:19.000")));assert(h.row("Секунда").disabled);assert.equal(h.calls.at(-1).op,"cancel");
});

test("6s comparison appears independently of original vocal pitch control",async()=>{
 const h=harness();h.update();const a=h.row("A"),b=h.row("B");
 assert(a.children.some(x=>x.value==="primary-off"));assert(b.children.some(x=>x.value==="primary-on"));
 a.value="primary-off";b.value="primary-on";await h.run.onclick();
 assert.equal(h.calls[0].a,"primary-off");assert.equal(h.calls[0].b,"primary-on");
 assert.equal(h.calls.filter(x=>x.op==="start").length,1);
});
