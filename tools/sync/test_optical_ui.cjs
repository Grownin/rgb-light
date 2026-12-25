const assert=require("node:assert/strict");
const {test}=require("node:test");
const {readFileSync}=require("node:fs");
const {join}=require("node:path");
const vm=require("node:vm");
const ui=join(__dirname,"../../crates/glowmote-app/ui");
const html=readFileSync(join(ui,"palette-test.html"),"utf8");
const script=readFileSync(join(ui,"palette-test.js"),"utf8");
const flush=()=>new Promise(resolve=>setImmediate(resolve));

function harness(preview=false) {
  const posts=[];
  const ids=[...html.matchAll(/id="([^"]+)"/g)].map(m=>m[1]);
  assert.equal(new Set(ids).size,ids.length);
  const element=()=>({value:"",style:{},hidden:true,checked:false,children:[],
    replaceChildren(...rows){this.value="";this.children=rows;},
  });
  const elements=Object.fromEntries(ids.map(id=>[id,element()]));
  const fill={dataset:{paletteView:"a"}}, pair={dataset:{paletteView:"gradient"}};
  const row0={transition:"red-green",route:"diy_fill",view:"a",brightness:2,codes:["#050000"],
    payload:{rgb:"050000",leds:200,brightness:2}};
  const row1={transition:"red-green",route:"diy_upload",view:"gradient",brightness:2,codes:["#050000","#000500"],
    payload:{runs:[[100,"#050000"],[100,"#000500"]]}};
  elements["sync-palette-test"].querySelectorAll=()=>[fill,pair];
  elements["sync-palette-pair"].value="red-green";
  elements["sync-palette-level"].value="2";
  vm.runInNewContext(script,{
    location:{origin:script.match(/location.origin !== "(http:\/\/127\.0\.0\.1:\d+)"/)[1]}, AbortSignal,
    document:{getElementById:id=>elements[id],createElement:element},
    Option:class {constructor(text,value){this.value=value;}},
    setTimeout(){return 1;},clearTimeout(){},window:{confirm(){return true;}},
    async fetch(url,options) {
      const body=options.body?JSON.parse(options.body):null;
      if (body) posts.push([url,body]);
      if (url==="/__sync/palette-test") {
        const sample=body.view==="a"?row0:row1;
        return {ok:true,json:async()=>({sample,expires_in_s:180,preview,
           sample_id:preview?undefined:"token",ends:row1.codes,brightness:2,view:body.view})};
      }
      const record={id:"fixture",sample:row0,seen:body?.seen||[],rating:body?.rating};
      return {ok:true,json:async()=>({records:body?.op==="save"?[record]:[]})};
    },
  });
  return {el:key=>elements["sync-optical-"+key],fill,pair,posts};
}

test("one explicit fill shows nominal left and an initially unobserved right",async()=>{
  const {el,fill,posts}=harness();
  await flush();
  assert.equal(posts.length,0);
  await fill.onclick();
  assert.equal(el("row-b").hidden,true);
  assert.equal(el("nominal-a").style.background,"rgb(255,0,0)");
  assert.match(el("code-a").textContent,/#050000.*diy_fill/);
  assert.equal(el("use-a").checked,false);
  el("color-a").value="#28a490";el("color-a").oninput();
  el("name-a").value="бирюзовый";
  assert.equal(posts.length,1);
  await el("form").onsubmit({preventDefault(){}});
  assert.deepEqual(posts[1],["/__sync/optical-calibration",{op:"save",sample_id:"token",rating:"unrated",
    seen:[{color:"#28a490",name:"бирюзовый"}]}]);
  assert.match(el("report").value,/#050000.*#28a490.*бирюзовый/);
});

test("preview gradient shows two code endpoints but nothing can be saved",async()=>{
  const {el,pair,posts}=harness(true);
  await flush();
  await pair.onclick();
  assert.equal(el("row-b").hidden,false);
  assert.match(el("code-b").textContent,/#000500.*diy_upload/);
  assert.equal(el("save").disabled,true);
  await el("form").onsubmit({preventDefault(){}});
  assert.equal(posts.length,1);
});
