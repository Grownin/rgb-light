const assert=require("node:assert/strict");
const {test}=require("node:test");
const fs=require("node:fs");
const path=require("node:path");
const vm=require("node:vm");
const ui=path.join(__dirname,"../../crates/glowmote-app/ui");
const source=fs.readFileSync(path.join(ui,"palette-test.js"),"utf8");
const html=fs.readFileSync(path.join(ui,"palette-test.html"),"utf8");
const tick=()=>new Promise(done=>setImmediate(done));

function mount(preview=false) {
  const posts=[], roots=[], listeners={};
  function node(text="") {
    return {textContent:text,children:[],dataset:{},style:{},value:"",checked:false,disabled:false,
      append(...items){ for(const item of items){this.children.push(item); if(item&&typeof item==="object") item.parentElement=this;} },
      insertBefore(child,before){child.parentElement=this;const i=this.children.indexOf(before);if(i<0)this.children.push(child);else this.children.splice(i,0,child);},
      replaceChildren(...items){this.children=[];this.append(...items);this.value="";},
      add(item){this.append(item);},
      setAttribute(key,value){this[key]=value;},
    };
  }
  const ids=Object.fromEntries([...html.matchAll(/id="([^"]+)"/g)].map(m=>[m[1],Object.assign(node(),{id:m[1]})]));
  const panel=ids["sync-palette-test"];
  const form=ids["sync-optical-form"];
  const pair=ids["sync-palette-pair"],level=ids["sync-palette-level"];
  const sampleButton=Object.assign(node(),{dataset:{paletteView:"a"}});
  const left=node();
  left.append(pair,level);
  form.append(ids["sync-optical-source"],ids["sync-optical-save"]);
  panel.append(left,form,sampleButton);roots.push(panel);
  panel.querySelectorAll=()=>[sampleButton];
  pair.value="green-blue";level.value="2";
  const locate=(match,scan=roots)=>{
    for(const val of scan) {
      if (match(val)) return val;
      const nested=locate(match,val.children||[]);
      if (nested) return nested;
    }
  };
  const state={mode:"idle"};
  const win={rgbTerminalLastState:state,confirm:()=>true};
  const response={palette:{enabled:false,approved_ids:[],stale_ids:[]},records:[],legacy_ids:[],candidates:[]};
  vm.runInNewContext(source,{
    location:{origin:source.match(/location.origin !== "(http:\/\/127\.0\.0\.1:\d+)"/)[1]},window:win,
    document:{getElementById:id=>ids[id]||locate(n=>n.id===id),createElement:()=>node(),
      addEventListener:(event,cb)=>{(listeners[event]||=[]).push(cb);}},
    Option:class{constructor(text,value){this.value=value;this.textContent=text;}},
    setTimeout(){return 1;},clearTimeout(){},AbortSignal,
    async fetch(url,options) {
      const body=options.body?JSON.parse(options.body):null;
      if (body) posts.push([url,body]);
      if (url==="/__sync/palette-test"){
        const codes=["#010102","#010201"];
        const sample={transition:body.probe,view:"gradient",route:"diy_upload",brightness:null,codes,
          geometry:{layout:"bab",led_count:200,boundaries:[47,111]},
          payload:{runs:[[47,codes[0]],[64,codes[1]],[89,codes[0]]]}};
        return {ok:true,json:async()=>({sample,preview,expires_in_s:180,
          sample_id:preview?undefined:"test-receipt",evidence:preview?null:{ack_ms:162.6}})};
      }
      if (body?.op==="enable_palette") response.palette.enabled=body.enabled;
      return {ok:true,json:async()=>response};
    },
  });
  return {posts,locate,el:name=>ids["sync-optical-"+name],
    state:mode=>(listeners["rgb-terminal-state"]||[]).forEach(cb=>cb({detail:{mode}}))};
}

test("the four probes are separate explicit user clicks and render exact unscaled bulk data",async()=>{
  const {posts,locate,el}=mount();
  await tick();
  assert.equal(posts.length,0);
  for(const id of ["fill-a-2","fill-b-2","bulk-aba","bulk-bab"]) assert.ok(locate(n=>n.dataset.opticalProbe===id));
  await locate(n=>n.dataset.opticalProbe==="bulk-bab").onclick();
  assert.deepEqual(posts,[["/__sync/palette-test",{probe:"bulk-bab"}]]);
  assert.match(el("source").textContent,/ACK.*без поля яркости.*47×#010102.*162.6 мс/);
  assert.doesNotMatch(el("source").textContent,/null%/);
  assert.ok(el("left-label-a").textContent.includes("B / края"));
  const relative=locate(n=>n["aria-label"]==="Субъективная относительная яркость двух областей");
  relative.value="same";
  locate(n=>n.placeholder==="Например: лампа выкл., смотрю от стола").value="без лампы";
  el("color-a").value="#001aff";el("color-a").oninput();
  assert.equal(posts.length,1);
  await el("form").onsubmit({preventDefault(){}});
  assert.equal(posts[1][0],"/__sync/optical-calibration");
  assert.equal(posts[1][1].relative,"same");
  assert.equal(posts[1][1].conditions,"без лампы");
});

test("preview cannot be rated; enabling remains an explicit idle-only profile write",async()=>{
  const {posts,locate,el,state}=mount(true);
  await tick();
  await locate(n=>n.dataset.opticalProbe==="bulk-bab").onclick();
  assert.equal(el("save").disabled,true);
  await el("form").onsubmit({preventDefault(){}});
  assert.equal(posts.length,1);
  state("music");
  assert.equal(locate(n=>n.dataset.opticalProbe==="bulk-bab").disabled,true);
  assert.equal(locate(n=>n.textContent==="Включить опытную палитру").disabled,true);
  state("idle");
  await locate(n=>n.textContent==="Включить опытную палитру").onclick();
  assert.deepEqual(posts[1],["/__sync/optical-calibration",{op:"enable_palette",enabled:true}]);
});

test("deletion is exact-record two-click confirmation, never a modal or first-click write",async()=>{
  const {posts,el}=mount();
  await tick();
  const picker=el("records"),button=el("clear");
  picker.value="record-a";picker.selectedOptions=[{textContent:"Track A, fill 2%"}];picker.onchange();
  await button.onclick();
  assert.deepEqual(posts,[]);
  assert.match(el("status").textContent,/Track A, fill 2%/);
  picker.value="record-b";picker.selectedOptions=[{textContent:"Track B, bulk"}];picker.onchange();
  await button.onclick();
  assert.deepEqual(posts,[]);
  assert.match(el("status").textContent,/Track B, bulk/);
  await button.onclick();
  assert.deepEqual(posts,[["/__sync/optical-calibration",{op:"clear",id:"record-b"}]]);
});
