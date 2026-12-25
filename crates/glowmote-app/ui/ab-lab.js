/* Read-only offline lab. No playback timers or routes to the player/controller. */
(function(g){"use strict";
const titles={current:"Текущие настройки (снимок)",off:"Основа C: все дополнительные слои выкл.","catalog-off":"Отключить только каталог","room-off":"Отключить только комнату","weak-off":"Отключить только тихую перкуссию","primary-on":"Включить только признаки 6s","primary-off":"Отключить только признаки 6s","arrangement-on":"Включить только паузы, партии и бас 6s","arrangement-off":"Отключить только паузы, партии и бас 6s","spatial-on":"Включить только удержание рисунка","spatial-off":"Отключить только удержание рисунка","strict-c-on":"Включить строгий приоритет C","strict-c-off":"Отключить строгий приоритет C","pitch-on":"Включить только высоту вокала","pitch-off":"Отключить только высоту вокала",auto:"Только каталог → Авто по подсказкам C",room:"Карта комнаты",weak:"Тихая перкуссия",riff:"Отпечаток риффа",bar:"След такта",wall:"Стена и трещины",duet:"Два голоса",memory:"Память тембра",scale:"Смена масштаба",lock:"Ритмический замок",hinge:"Гармонический шарнир",reply:"Вопрос–ответ",strata:"Археология слоёв"};
const format=ms=>Math.floor(ms/60000)+":"+String(Math.floor(ms/1000)%60).padStart(2,"0")+"."+String(Math.floor(ms%1000)).padStart(3,"0");
const load=(async body=>{const r=await fetch("/__sync/ab-lab",{method:"POST",headers:{"X-Sync":"1","Content-Type":"application/json"},body:JSON.stringify(body),signal:AbortSignal.timeout(15000)});
 const v=await r.json();if(!r.ok)throw Error(v.error||"Лаборатория недоступна");return v;});
function mount(host,request=load){
 const d=host.ownerDocument||g.document, el=(tag,txt)=>{const e=d.createElement(tag);if(txt!=null)e.textContent=txt;return e;};
 const opt=(v,t)=>{const o=el("option",t);o.value=v;return o;};
 function select(obj,val){const s=el("select");s.append(...Object.entries(obj).map(([k,t])=>opt(k,t)));s.value=val;return s;}
 function row(text,e){const l=el("label",text+" ");l.className="row";l.append(e);return l;}
 const track=el("select"),left=select(titles,"current"),right=select(titles,"pitch-on"),
 model=select({fixed:"Одинаковые разрешённые отправки",sender:"Две независимые виртуальные очереди"},"fixed"),
 radio=select({nominal:"Исторический номинал",conservative:"Медленнее + задержки",fault:"Модель: обрыв ACK после 8 с"},"nominal");
 const run=el("button","Сравнить всю карту"),cancel=el("button","Отменить расчёт"),msg=el("p"),seek=el("input"),secs=el("input"),
 width=select({5000:"5 с",10000:"10 с",15000:"15 с"},"10000"),
 stage=select({held:"Удерживается после модельного ACK",wire:"Последняя отправленная команда",approved:"Основа допущенной команды",intent:"Замысел до поздних эффектов"},"held"),
 led=el("input"),time=el("p"),proof=el("p"),note=el("p"),summary=el("pre"),diff=el("canvas"),details=el("details"),manifest=el("pre");
 run.type=cancel.type="button";msg.setAttribute("role","status");msg.setAttribute("aria-live","polite");
 seek.type="range";seek.min="0";seek.step="40";seek.value="0";seek.max="0";
 secs.type="number";secs.min="0";secs.step=".04";secs.value="0";led.type="number";led.min="1";led.max="200";led.value="1";
 function canvas(){const c=el("canvas");c.width=600;c.height=20;c.style.width="100%";return c;}
 const sides=[0,1].map(i=>({canvas:canvas(),info:el("p"),stats:el("p"),head:el("strong",i?"B":"A")}));
 diff.width=600;diff.height=12;diff.style.width="100%";diff.setAttribute("aria-label","Ненулевые цифровые отличия");
 const group=el("div");group.append(run,cancel);details.append(el("summary","Параметры и проверка воспроизводимости"),manifest);
 host.replaceChildren(el("p","Расчёт без плеера, звука и Bluetooth. Положение на полосе ниже не перематывает музыку."),
   row("Карта C",track),row("A",left),row("B",right),row("Сравнение",model),row("Радиомодель",radio),group,msg,
   row("Позиция просмотра",seek),row("Секунда",secs),row("Окно",width),time,row("Что показать",stage),row("Проверить LED",led),
   ...sides.flatMap(s=>[s.head,s.canvas,s.info,s.stats]),el("span","Разница A/B • подсвечены изменившиеся коды"),diff,proof,summary,note,details);
 let job=null,token=0,reqNo=0,latest=null,pollTimer=null,seekTimer=null,working=false,snapshot=null,pilotsSig="";
 const app=(f,ms)=>g.setTimeout(f,ms),clear=t=>g.clearTimeout(t);
 const handles=[track,left,right,model,radio];
 function lock(){run.disabled=working||!track.value;cancel.disabled=!job&&!working;seek.disabled=secs.disabled=width.disabled=!latest;}
 function status(v){msg.textContent=v;}
 function pixels(r){if(!r||!Array.isArray(r.rle))return null;const p=[];for(const pair of r.rle){if(!Array.isArray(pair)||!Number.isInteger(pair[0])||pair[0]<1||pair[0]>200||!/^#[0-9a-f]{6}$/i.test(pair[1])||p.length+pair[0]>200)return null;for(let i=0;i<pair[0];i++)p.push(pair[1]);}return p.length===200?p:null;}
 function paint(c,p,brightness){const ctx=c.getContext?.("2d");if(!ctx)return;ctx.clearRect(0,0,c.width,c.height);
  for(let i=0;i<200;i++){if(p){const v=p[i],x=[1,3,5].map(j=>Math.min(255,Math.round(parseInt(v.slice(j,j+2),16)*255/Math.max(1,Math.floor(255*brightness/100)))));ctx.fillStyle="rgb("+x.join(",")+")";}
  else ctx.fillStyle=i%4<2?"#484956":"#252630";ctx.fillRect(i*c.width/200,0,c.width/200,c.height);}}
 function draw(){if(!latest)return;const v=latest,period=v.window,px=Math.max(1,Math.min(200,Math.round(Number(led.value)||1)))-1,rows=[];
  time.textContent=format(v.ms)+" • окно "+format(period[0])+"–"+format(period[1]);const br=v.manifest.config.brightness;
  for(let i=0;i<2;i++){const x=v.sides[i],s=sides[i],r=x.now[stage.value],p=pixels(r);
   rows.push(p);paint(s.canvas,p,br);s.head.textContent=(i?"B":"A")+" · "+(titles[x.mode]||x.mode)+" · "+(x.now.section||"—");
   const nat=r?.kind==="native";s.info.textContent=(p?"LED "+(px+1)+": "+p[px]:(nat?"Эффект прошивки: пиксели неизвестны":"Пиксели неизвестны"))+
    (r?.source_ms!=null?" · источник "+format(r.source_ms):"")+(stage.value==="held"&&r?.ack_ms!=null?" · удерживается с "+format(r.ack_ms):"")+
    (r?.failed_ms!=null?" · неизвестно после отказа "+format(r.failed_ms):"")+(r?.kind?" · "+r.kind:"")+(r?.effect?" · "+(titles[r.effect]||r.effect):"");
   s.stats.textContent="Окно: "+x.window.commands+" команд; многоцветно "+((x.window.dwell_ms["multi-lit"]||0)/1000).toFixed(2)+" с; отправка визуальных команд заняла "+(x.window.writer_ms/1000).toFixed(2)+" с.";const reason=Object.entries(x.window.denied||{}).sort((a,b)=>b[1]-a[1])[0];if(x.primary)s.stats.textContent+=" 6s за всю карту: "+x.primary.state+", окон "+x.primary.candidate_windows+", модельных ACK "+x.primary.model_acks+".";if(x.arrangement)s.stats.textContent+=" Партии: "+x.arrangement.state+", окон "+x.arrangement.candidate_windows+", модельных ACK "+x.arrangement.model_acks+".";const block=Object.entries(x.primary?.observed_frame_blocks||{}).sort((a,b)=>b[1]-a[1])[0];if(block)s.stats.textContent+=" Причина хотя бы на одном кадре: "+block[0]+" ("+block[1]+" окон; окно могло позже дойти).";if(reason)s.stats.textContent+=" Частая причина пропуска: "+reason[0]+" ("+reason[1]+").";}
  const dc=diff.getContext?.("2d");if(dc){dc.clearRect(0,0,diff.width,diff.height);for(let i=0;i<200;i++){dc.fillStyle=!rows[0]||!rows[1]?"#555763":rows[0][i]!==rows[1][i]?"#b77bff":"#21252a";dc.fillRect(i*3,0,3,12);}}
  const k=v.proof;proof.textContent=k.data?"Защищённые отправки в окне: совпали "+k.equal+" из "+k.matched+" сопоставленных; только A "+k.a_only+", только B "+k.b_only+".":"В этом окне нет защищённых отправок для сравнения.";
  const b=v.proof_full;summary.textContent="Вся песня: "+(v.invariants_pass?"проверки пройдены":v.sides.some(s=>s.whole.failed)?"модельный ACK оборвался; неполный вывод":"есть цифровые расхождения")+
    "; защищённых A / B: "+b.protected_a+" / "+b.protected_b+"; одинаковых "+b.equal+".\n"+
    "Многоцветно A / B: "+v.sides.map(s=>((s.whole.dwell_ms["multi-lit"]||0)/1000).toFixed(2)+" с").join(" / ")+". Расчётных кадров: "+v.sides.map(s=>s.generated).join(" / ")+".";
  const displayNames={catalog_effect:"каталог",weak_percussion:"тихая перкуссия",room_effects:"эффекты комнаты",spatial_dwell:"удержание рисунка"};
  const diffs=Object.entries(v.manifest.diff||{}).map(([k,p])=>(displayNames[k]||k)+": "+p[0]+" → "+p[1]).join("; ");
  note.textContent=(diffs?"Отличия: "+diffs+". ":"Настройки A и B совпадают. ")+(v.manifest.config.settings.color_separation===false?"Цветовое разделение выключено. ":"")+"Одинаковое экранное усиление для A и B. ACK здесь виртуальный. Это не измерение цвета или момента свечения; архивный журнал не подмешивается.";
  manifest.textContent=JSON.stringify({manifest:v.manifest,manifest_hash:v.manifest_hash,trace_hashes:v.trace_hashes,opportunities_match:v.identical_opportunities,window:v.sides.map(s=>s.window)},null,2);}
 async function getView(t,id){const generation=++reqNo,ms=Math.max(0,Math.min(Number(seek.max),Math.round(Number(seek.value)||0)));
  try{const r=await request({op:"view",job:id,ms,window_ms:Number(width.value)});if(t!==token||id!==job||generation!==reqNo)return;
   if(r.status!=="ready")throw Error(r.error||"Расчёт ещё не готов");
   latest=r;secs.value=(r.ms/1000).toFixed(2);lock();draw();}
  catch(e){if(t===token&&generation===reqNo)status(e.message);}}
 async function poll(t,id){if(t!==token||id!==job)return;
  try{const r=await request({op:"poll",job:id});if(t!==token||id!==job)return;
   if(r.status==="running"){pollTimer=app(()=>poll(t,id),600);return;}
   if(r.status!=="ready")throw Error(r.error||"Расчёт недоступен");
   working=false;seek.max=String(r.duration_ms);secs.max=String(r.duration_ms/1000);seek.value="0";
   status("Расчёт готов. Можно смотреть всю песню, музыка на ПК не меняется.");await getView(t,id);}
  catch(e){if(t===token){working=false;lock();status(e.message);}}}
 async function reset(message="",reserve=false){const t=++token;reqNo++;clear(pollTimer);clear(seekTimer);const old=job;job=null;working=reserve;latest=null;lock();seek.max="0";seek.value="0";secs.value="0";time.textContent=proof.textContent=summary.textContent=note.textContent=manifest.textContent="";for(const s of sides){s.info.textContent=s.stats.textContent="";paint(s.canvas,null,3);}diff.getContext?.("2d")?.clearRect(0,0,600,12);if(old)try{await request({op:"cancel",job:old});}catch{}if(t===token){status(message);lock();}return t;}
 run.onclick=async()=>{if(working||!track.value)return;const t=await reset("",true);if(t!==token)return;status("Считаю с начала песни на виртуальном контроллере…");
  try{const r=await request({op:"start",track:track.value,a:left.value,b:right.value,radio:radio.value,comparison:left.value.startsWith("spatial-")||right.value.startsWith("spatial-")?"sender":model.value});
   if(t!==token){if(r.job)await request({op:"cancel",job:r.job});return;}job=r.job;lock();await poll(t,job);}
  catch(e){if(t===token){working=false;lock();status(e.message);}}};
 for(const h of handles)h.onchange=()=>reset("Выбор изменён. Нажми «Сравнить всю карту».");cancel.onclick=()=>reset("Расчёт закрыт.");
 seek.oninput=()=>{if(!job||!latest)return;secs.value=(Number(seek.value)/1000).toFixed(2);clear(seekTimer);reqNo++;seekTimer=app(()=>getView(token,job),80);};
 secs.onchange=()=>{if(!job||!latest)return;seek.value=String(Math.min(Number(seek.max),Math.max(0,Math.round(Number(secs.value)*1000)||0)));return getView(token,job);};
 width.onchange=()=>job&&latest&&getView(token,job);stage.onchange=led.oninput=draw;
 function update(s){snapshot=s;const choices=s?.choices?.pilot;if(!Array.isArray(choices))return;
  const names=choices.filter(x=>typeof x==="string"&&x.startsWith("C · AI · ")),sig=names.join("\u0000");
  if(sig!==pilotsSig){pilotsSig=sig;const prev=track.value;track.replaceChildren(...names.map(n=>opt(n,n.slice(9))));
   const pick=names.includes(prev)?prev:names.includes(s.preset_track)?s.preset_track:names.includes(s.settings?.pilot)?s.settings.pilot:names[0];track.value=pick||"";lock();}}
 lock();return {update,close:reset};}
let panel;
g.RGBABLab={mount,update(s){if(!panel){const h=g.document?.getElementById("sync-ab-lab");if(!h)return;panel=mount(h);}panel.update(s);}};
})(typeof window!=="undefined"?window:globalThis);
