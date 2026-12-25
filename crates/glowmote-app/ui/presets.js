/* Optional local preset editor. No browser storage writes, BLE calls or automatic application. */
(function(global){
"use strict";
const keys=["instrument_reaction","scheduler_v2","weak_percussion","room_effects","catalog_effect","color_separation","mode","scene","genre","palette","hue","sensitivity","diversity","speed","saturation","offset","blink","red"];
const effectTitles={auto:"Авто · по карте C",off:"Без дополнительного эффекта",riff:"Отпечаток риффа",bar:"След предыдущего такта",wall:"Стена и трещины",duet:"Два независимых голоса",memory:"Память тембра",scale:"Смена масштаба",lock:"Ритмический замок",hinge:"Гармонический шарнир",reply:"Вопрос–ответ",strata:"Археология слоёв"};
const own=(o,k)=>Object.prototype.hasOwnProperty.call(o||{},k);
function sanitized(data) {
  const cfg=data?.settings||{};
  const out=Object.fromEntries(keys.filter(k=>own(cfg,k)).map(k=>[k,cfg[k]]));
  return {settings:out,brightness:data?.brightness};
}
function mount(host,bridge){
  if (!host || !bridge || typeof bridge.call!=="function" || typeof bridge.apply!=="function" || typeof bridge.read!=="function") throw Error("Пресеты: нет подключения к панели.");
  const doc=host.ownerDocument||global.document;
  const node=(tag,txt)=>{const x=doc.createElement(tag);if(txt!=null)x.textContent=txt;return x;};
  const row=(label,ctrl)=>{const l=node("label",label+" ");l.className="row";l.append(ctrl);return l;};
  const button=(id,label)=>{const x=node("button",label);x.type="button";x.dataset.preset=id;return x;};
  const group=(...items)=>{const x=node("div");x.className="row preset-actions";x.append(...items);return x;};
  const effect=node("select"), select=node("select"), name=node("input");
  effect.dataset.preset="effect";select.dataset.preset="list";name.dataset.preset="name";name.maxLength=64;name.placeholder="Например: холодный рок";
  const save=button("save","Сохранить набор"), bind=button("bind","Привязать выбранный"),combo=button("save-track","Сохранить для трека");
  const apply=button("apply","Применить"),del=button("delete","Удалить"),clear=button("clear","Снять привязку"),imp=button("import","Импорт из этого браузера");
  const refresh=button("refresh","Обновить список");
  const yes=button("confirm","Подтвердить"),no=button("cancel","Отмена"),why=node("span"),confirmBox=group(why,yes,no);
  confirmBox.hidden=true;
  const track=node("p"), current=node("p"),status=node("p");track.className=current.className="hint";
  status.setAttribute("role","status");status.setAttribute("aria-live","polite");status.dataset.preset="status";
  const quickRow=row("Быстрый выбор эффекта",effect);
  // The full terminal layout already has this dropdown in Quick FX.
  if(bridge.showQuickEffect===false)quickRow.hidden=true;
  host.replaceChildren(quickRow,row("Сохранённый набор",select),group(apply,del),
    row("Название набора",name),group(save,combo),track,group(bind,clear),current,confirmBox,
    node("p","Привязка запоминает выбор, но сама ничего не запускает. Применение и смена эффекта доступны после Стоп."),group(imp,refresh),status);
  let live=null,snap=null,requested=undefined,seq=0,changing=false,loading=false,pending=null,fxSignature="";
  const option=(value,text)=>{const o=node("option",text);o.value=value;return o;};
  const idle=()=>live?.mode==="idle";
  const validTrack=()=>snap&&typeof live?.preset_track==="string"&&snap.track===live.preset_track?snap.track:null;
  const selected=()=>select.value||"";
  const named=()=>own(snap?.presets,selected());
  const editable=()=>!!(live&&snap&&!snap.error&&!changing&&!loading);
  const tell=t=>{status.textContent=t||"";};
  function cancel(){pending=null;confirmBox.hidden=true;}
  function prompt(message,fn){why.textContent=message;pending=fn;confirmBox.hidden=false;}
  function paint(){
    const ok=editable(),has=named(),tr=validTrack(),same=tr&&snap.assigned===selected();
    effect.disabled=!idle()||!ok;select.disabled=!ok;name.disabled=!ok;
    apply.disabled=!ok||!has||!idle();del.disabled=!ok||!has;
    save.disabled=!ok;combo.disabled=!ok||!tr;bind.disabled=!ok||!has||!tr||same;
    clear.disabled=!ok||!tr||!snap.assigned;imp.disabled=!ok;refresh.disabled=loading||changing;
    track.textContent=tr?("Карта: "+tr.replace(/^C · AI · /,"")+" · набор: "+(snap.assigned||"не привязан")):
      "Подтверждённой карты сейчас нет. Можно сохранить или выбрать обычный набор.";
    const data=live?.settings||{};
    const match=Object.entries(snap?.presets||{}).find(([n,v])=>v.brightness===live?.brightness&&keys.every(k=>v.settings[k]===data[k]));
    current.textContent=match?"Текущие настройки совпадают: "+match[0]:"Текущие настройки: свой вариант.";
    const choices=Array.isArray(live?.choices?.catalog_effect)?live.choices.catalog_effect:[];
    const sig=choices.join("|");
    if(sig!==fxSignature){fxSignature=sig;effect.replaceChildren(...choices.map(k=>option(k,effectTitles[k]||k)));}
    if(choices.length)effect.value=data.catalog_effect||"off";else effect.disabled=true;
  }
  function accept(s,prefer){
    if(!s || !Number.isSafeInteger(s.rev) || !s.presets || typeof s.presets!=="object")throw Error("Некорректный список наборов.");
    if(snap && s.rev<snap.rev)return; // a delayed GET must not undo a confirmed change
    const prev=prefer??selected(),newTrack=snap?.track!==s.track;
    snap=s;
    select.replaceChildren(option("","Выбрать…"),...Object.keys(s.presets).map(n=>option(n,n)));
    select.value=prefer&&own(s.presets,prefer)?prefer:newTrack&&typeof s.assigned==="string"&&own(s.presets,s.assigned)?s.assigned:own(s.presets,prev)?prev:"";
    if(s.error)tell(s.error);
    paint();
  }
  async function reload(){
    const id=++seq;loading=true;paint();
    try{const s=await bridge.call("presets");if(id===seq)accept(s);}
    catch(e){if(id===seq){snap=null;tell(e.message||"Не удалось загрузить наборы.");}}
    finally{if(id===seq){loading=false;paint();}}
  }
  function update(s){
    if(!s)return;
    const old=live;live=s;
    if(old&&(old.settings?.pilot!==s.settings?.pilot||old.preset_track!==s.preset_track||old.mode!==s.mode))cancel();
    const id=typeof s.preset_track==="string"?s.preset_track:null;
    if(requested!==id){requested=id;cancel();reload();}else paint();
  }
  async function write(args,prefer,message){
    if(!editable())return;
    const rev=snap.rev,target=live?.preset_track||null;
    changing=true;cancel();paint();
    try{const result=await bridge.call("presets",{...args,rev});
      if((live?.preset_track||null)===target)accept(result,prefer);
      else await reload();
      tell(typeof message==="function"?message(result):message);
    }catch(e){await reload();tell(e.message||"Изменение не сохранено.");}
    finally{changing=false;paint();}
  }
  async function applySettings(data,label){
    if(!editable()||!idle()||!live.settings?.pilot)return;
    const pilot=live.settings.pilot;
    changing=true;cancel();paint();
    try{await bridge.apply(sanitized(data),pilot);tell(label);}
    catch(e){tell(e.message||"Настройки не применены.");}
    finally{changing=false;paint();}
  }
  function saveSet(forTrack){
    if(!editable())return;
    const n=name.value.trim(),tr=validTrack();if(!n){tell("Введите название набора.");return;}
    if(forTrack&&!tr){tell("Сначала выберите подтверждённую карту.");return;}
    const data=sanitized(bridge.read()),args={op:"save",name:n,...data};
    if(forTrack)args.track=tr;
    const exists=own(snap.presets,n),go=()=>write({...args,replace:exists},n,forTrack?"Набор сохранён и привязан к треку.":"Набор сохранён.");
    if(exists)prompt("Заменить настройки набора «"+n+"» для всех его привязок?",go);else return go();
  }
  select.onchange=()=>{cancel();if(named())name.value=selected();paint();};
  name.oninput=cancel;
  save.onclick=()=>saveSet(false);combo.onclick=()=>saveSet(true);
  apply.onclick=()=>named()&&applySettings(snap.presets[selected()],"Набор применён. Музыка не запускалась.");
  effect.onchange=()=>{const k=effect.value;if(!idle()||!editable()||!live?.choices?.catalog_effect?.includes(k)){paint();return;}
    const d=sanitized(bridge.read());d.settings.catalog_effect=k;
    return applySettings(d,"Эффект выбран. Музыка не запускалась.");};
  bind.onclick=()=>validTrack()&&named()&&write({op:"bind",name:selected(),track:validTrack()},selected(),"Привязка сохранена.");
  clear.onclick=()=>validTrack()&&write({op:"clear",track:validTrack()},selected(),"Привязка снята. Сам набор сохранён.");
  del.onclick=()=>{if(!named()||!editable())return;const n=selected(),count=snap.uses?.[n]||0;
    prompt("Удалить «"+n+"»"+(count?" и снять привязки с треков ("+count+")?":"?"),()=>write({op:"delete",name:n},"","Набор удалён."));};
  yes.onclick=()=>{const fn=pending;cancel();if(fn)return fn();};no.onclick=cancel;
  refresh.onclick=()=>{if(!refresh.disabled)return reload();};
  imp.onclick=()=>{if(!editable())return;
    try{
      const raw=bridge.legacyRead?bridge.legacyRead():global.localStorage.getItem("rgb-light.music.presets.v1");
      if(!raw){tell("На этом адресе старых наборов нет. Другая версия на другом порту хранит их отдельно.");return;}
      if(typeof raw!=="string"||raw.length>200000)throw Error("Слишком большой список старых наборов.");
      const items=JSON.parse(raw);
      if(!Array.isArray(items)||items.length>64)throw Error("Нужен список не более чем из 64 старых наборов.");
      return write({op:"import",items},undefined,s=>"Импортировано: "+s.imported+". Пропущено: "+s.skipped+". Старые наборы не изменены.");
    }catch(e){tell(e.message||"Не удалось прочитать старые наборы.");}
  };
  paint();return {update,reload};
}
global.RGBPresets={mount};
})(typeof window!=="undefined"?window:globalThis);
