"use strict";
const {test}=require("node:test");
const assert=require("node:assert/strict"),vm=require("node:vm"),fs=require("node:fs"),path=require("node:path");
const script=fs.readFileSync(path.join(__dirname,"../../crates/glowmote-app/ui/presets.js"),"utf8");
const flush=()=>new Promise(r=>setImmediate(r));
const A="C · AI · Fixture A",B="C · AI · Fixture B";
const cfg={pilot:A,color_separation:true,scheduler_v2:true,weak_percussion:false,room_effects:false,catalog_effect:"off",
 mode:"Авто",scene:"Орбита",genre:"Поп",palette:"По сцене",hue:"Тональность",sensitivity:50,diversity:65,speed:65,saturation:95,offset:0,blink:"Мягкий ритм",red:80};
const copy=x=>JSON.parse(JSON.stringify(x));
function harness(){
 const doc={createElement(tag){return {tag,textContent:"",ownerDocument:doc,dataset:{},children:[],value:"",append(...x){this.children.push(...x);},replaceChildren(...x){this.children=x;},setAttribute(k,v){this[k]=v;}};}};
 const element=doc.createElement("div"),by={},ctx={window:{document:doc}};
 vm.runInNewContext(script,ctx);
 const calls=[],applied=[];let rev=0,sets={},links={},legacy=null,legacyReads=0,failGet=false;
 let state={mode:"idle",preset_track:A,settings:{...cfg},brightness:2,choices:{catalog_effect:["off","duet","wall"]}};
 const snapshot=()=>({rev,track:state.preset_track,assigned:links[state.preset_track]||null,presets:copy(sets),uses:Object.fromEntries(Object.keys(sets).map(n=>[n,Object.values(links).filter(a=>a===n).length]))});
 const bridge={read(){return {settings:{...state.settings,monitor:"not to save",smoothness:64},brightness:state.brightness};},
 async call(p,d){assert.equal(p,"presets");calls.push(d?copy(d):"get");
 if(!d){if(failGet)throw Error("offline");return snapshot();}
 if(d.rev!==rev)throw Error("Изменились настройки");
 if(d.track&&d.track!==state.preset_track)throw Error("Карта не совпала");
 if(d.op==="save"){if(sets[d.name]&&!d.replace)throw Error("exists");sets[d.name]={settings:copy(d.settings),brightness:d.brightness};if(d.track)links[d.track]=d.name;}
 if(d.op==="bind")links[d.track]=d.name;
 if(d.op==="clear")delete links[d.track];
 if(d.op==="delete"){delete sets[d.name];for(const t of Object.keys(links))if(links[t]===d.name)delete links[t];}
 if(d.op==="import"){rev++;return {...snapshot(),imported:1,skipped:d.items.length-1};}
 rev++;return snapshot();},
 async apply(data,expectedPilot){assert.equal(state.mode,"idle");assert.equal(expectedPilot,state.settings.pilot);assert(!("pilot" in data.settings));applied.push(copy(data));state={...state,settings:{...state.settings,...data.settings},brightness:data.brightness};},
 legacyRead(){legacyReads++;return legacy;}};
 const panel=ctx.window.RGBPresets.mount(element,bridge),walk=x=>{if(x.dataset?.preset)by[x.dataset.preset]=x;for(const c of x.children)walk(c);};walk(element);
 return {by,calls,applied,panel,start(){panel.update(state);return flush();},state(p){state={...state,...p};panel.update(state);return flush();},
  legacy(v){legacy=v;},reads:()=>legacyReads,setFail(v){failGet=v;},add(name,v,track){sets[name]=v;if(track)links[track]=name;rev++;}};
}
test("save named from controls, pilot and smoothness never persist or get applied",async()=>{
 const h=harness();await h.start();const e=h.by;e.name.value="Ночной";await e.save.onclick();
 const w=h.calls.at(-1);assert.equal(w.op,"save");assert.equal(w.brightness,2);assert.equal(w.settings.scheduler_v2,true);
 for(const key of ["pilot","monitor","smoothness"])assert(!(key in w.settings));
 assert.equal(h.applied.length,0);assert.equal(e.list.value,"Ночной");
 e.list.onchange();assert.equal(h.applied.length,0);await e.apply.onclick();assert.equal(h.applied.length,1);
});
test("save for track, bind and clear never send settings; a track switch does not auto-apply",async()=>{
 const h=harness();await h.start();const e=h.by;e.name.value="Рок";await e["save-track"].onclick();
 assert.equal(h.calls.at(-1).track,A);await h.state({preset_track:B,settings:{...cfg,pilot:B}});
 assert.equal(e.clear.disabled,true);await e.bind.onclick();assert.equal(h.calls.at(-1).track,B);
 await e.clear.onclick();assert.equal(h.calls.at(-1).op,"clear");assert.equal(h.applied.length,0);
});
test("explicit stop required even if click handler is invoked directly",async()=>{
 const h=harness();await h.start();const e=h.by;e.name.value="Рок";await e.save.onclick();
 await h.state({mode:"music"});assert(e.apply.disabled&&e.effect.disabled);
 await e.apply.onclick();e.effect.value="wall";await e.effect.onchange();assert.equal(h.applied.length,0);
 e.name.value="Во время музыки";await e.save.onclick();assert.equal(h.calls.at(-1).op,"save");
 await h.state({mode:"idle"});e.effect.value="duet";await e.effect.onchange();
 assert.equal(h.applied.length,1);assert.equal(h.applied[0].settings.catalog_effect,"duet");
});
test("no confirmed Auto map: association blocked, named sets remain available",async()=>{
 const h=harness();await h.start();await h.state({preset_track:null,settings:{...cfg,pilot:"Авто · music CLI"}});
 const e=h.by;e.name.value="Свободный";await e.save.onclick();assert(e.bind.disabled&&e.clear.disabled&&e["save-track"].disabled);
 await e.apply.onclick();assert.equal(h.applied.length,1);assert.equal(h.applied[0].settings.pilot,undefined);
});
test("delete and overwrite require a separate explicit confirmation; track change cancels old intent",async()=>{
 const h=harness();await h.start();const e=h.by;e.name.value="Рок";await e.save.onclick();
 let n=h.calls.length;await e.save.onclick();assert.equal(h.calls.length,n);await e.cancel.onclick();await e.confirm.onclick();assert.equal(h.calls.length,n);
 await e.save.onclick();await e.confirm.onclick();assert.equal(h.calls.at(-1).replace,true);
 n=h.calls.length;await e.delete.onclick();await h.state({preset_track:B});await e.confirm.onclick();assert(!h.calls.slice(n).some(x=>x.op==="delete"));
 await e.delete.onclick();await e.confirm.onclick();assert.equal(h.calls.at(-1).op,"delete");assert.equal(e.apply.disabled,true);
});
test("legacy data accessed only on explicit import, no navigation/apply or browser writes",async()=>{
 const h=harness();await h.start();assert.equal(h.reads(),0);
 await h.by.import.onclick();assert.equal(h.reads(),1);assert.match(h.by.status.textContent,/нет/);
 h.legacy(JSON.stringify([["Старый",{settings:{pilot:B},brightness:2}]]));await h.by.import.onclick();
 assert.equal(h.calls.at(-1).op,"import");assert.match(h.by.status.textContent,/Импортировано: 1/);assert.equal(h.applied.length,0);
 h.legacy("broken");await h.by.import.onclick();assert(!h.by.status.textContent.includes("Импортировано"));
});
test("initial error can be retried explicitly; repeated state polls do not reload",async()=>{
 const h=harness();h.setFail(true);await h.start();assert(h.by.apply.disabled);assert.equal(h.calls.length,1);
 h.setFail(false);await h.by.refresh.onclick();await h.start();await h.start();assert.equal(h.calls.length,2);
});
