(() => {
  "use strict";
  const $=id=>document.getElementById("sync-instrument-"+id);
  const panel=$("lab"), select=$("track"), status=$("status"), rows=$("data"), source=$("source");
  if (!panel||!select||!status||!rows||!source) return;
  let opened=false, loaded=false, pending=false, last=0, generation=0, context=null;
  const number=x=>typeof x==="number"&&Number.isFinite(x);
  const seconds=ms=>number(ms)?(ms/1000).toFixed(2)+" с":"—";
  const hz=v=>number(v)?v.toFixed(1)+" Гц":"—";
  const make=(tag,txt)=>{const n=document.createElement(tag);n.textContent=String(txt??"");return n;};
  const request=async data=>{
    const r=await fetch("/__sync/instruments",{method:"POST",headers:{"Content-Type":"application/json","X-Sync":"1"},body:JSON.stringify(data)});
    const j=await r.json();
    if(!r.ok||j.error)throw new Error(j.error||"Нет ответа диагностики");
    return j;
  };
  const statusText={waiting:"Нет точной карты C.",missing:"Для этой записи дополнительный анализ ещё не создан.",stale:"Источник изменился; сохранённые признаки не используются.",invalid:"Данные не прошли проверку.",ready:"Признаки из проверенного локального файла."};
  function pitchGraph(w) {
    const points=Array.isArray(w.samples)?w.samples.slice(0,80):[];
    const valid=points.filter(p=>number(p.time_ms)&&number(p.f0_hz)&&p.f0_hz>0);
    if(valid.length<2||!number(w.start_ms)||!number(w.end_ms)||w.end_ms<=w.start_ms)return null;
    const min=Math.min(...valid.map(p=>Math.log2(p.f0_hz))), max=Math.max(...valid.map(p=>Math.log2(p.f0_hz)));
    const NS="http://www.w3.org/2000/svg", svg=document.createElementNS(NS,"svg");
    svg.setAttribute("viewBox","0 0 300 38");svg.setAttribute("role","img");svg.setAttribute("aria-label","Оценённая высота вокала: пробелы означают неизвестную частоту");
    let d="", connected=false;
    for(const p of points){
      if(!number(p.time_ms)||!number(p.f0_hz)||p.f0_hz<=0){connected=false;continue;}
      const x=300*Math.max(0,Math.min(1,(p.time_ms-w.start_ms)/(w.end_ms-w.start_ms)));
      const y=34-30*(Math.log2(p.f0_hz)-min)/Math.max(.05,max-min);
      d+=(connected?" L":" M")+x.toFixed(2)+" "+y.toFixed(2);connected=true;
    }
    const path=document.createElementNS(NS,"path");path.setAttribute("d",d);path.setAttribute("fill","none");path.setAttribute("stroke","currentColor");path.setAttribute("stroke-width","1.5");svg.append(path);return svg;
  }
  function draw(data){
    rows.replaceChildren();source.textContent="";
    status.textContent=statusText[data.status]||"Нет дополнительных данных.";
    if(data.status!=="ready")return;
    if(data.runtime_source==="sidecar-v2"){
      const why={ "no-confirmed-position":"нет подтверждённой позиции","cached-evidence-only":"только прежние признаки", "candidate-only":"есть кандидат, передача зависит от допустимого кадра", "outside-analyzed-windows":"вне проверенного окна","unknown-pitch":"высота неизвестна","no-current-accent":"нет пригодного акцента"};
      status.textContent="Расширенный локальный анализ V2 · "+(why[data.reason]||"проверенная карта");
    }else if(data.reason==="legacy-diagnostic-only")status.textContent="Старый диагностический V1: реакции не создаются.";
    const info=make("p",data.track+" · "+(data.coverage==="short-windows"?"только короткие проверенные окна":"сохранённые данные")+
      (number(data.position_s)?" · позиция "+data.position_s.toFixed(2)+" с":" · без позиции плеера"));
    info.className="hint";rows.append(info);
    for(const w of (Array.isArray(data.windows)?data.windows.slice(0,32):[])){
      const article=make("article","");
      article.className="terminal-instrument-window";
      const active=number(data.position_s)&&number(w.start_ms)&&number(w.end_ms)&&data.position_s*1000>=w.start_ms&&data.position_s*1000<w.end_ms;
      article.dataset.active=String(active);
      article.append(make("strong",seconds(w.start_ms)+" – "+seconds(w.end_ms)+(active?" · сейчас":"")));
      const presence=w.voice_present===true?"вокал вероятен":w.voice_present===false?"вокал не подтверждён":"вокал неизвестен";
      const quality=({unknown:"неизвестно",limited:"ограниченная оценка, без цветовой реакции",supported:"прошла пороги детектора"})[w.evidence_quality]||
        (w.pitch_status==="reliable"?"оценка по порогу детектора":w.pitch_status==="unknown"?"неизвестно":"");
      article.append(make("p",presence+" · F0 "+hz(w.median_f0_hz)+(quality?" · "+quality:"")));
      if(Array.isArray(w.pitch_range_hz)&&w.pitch_range_hz.length===2)article.append(make("p","Диапазон "+hz(w.pitch_range_hz[0])+" – "+hz(w.pitch_range_hz[1])));
      if(number(w.reliable_frames)&&number(w.total_frames))article.append(make("p","Достоверные кадры: "+w.reliable_frames+" / "+w.total_frames));
      if(typeof w.trend==="string")article.append(make("p","Тренд: "+({up:"вверх",down:"вниз",stable:"стабильный",unknown:"неизвестен"}[w.trend]||w.trend)));
      if(number(w.voiced_fraction))article.append(make("p","Доля надёжных оценок: "+Math.round(w.voiced_fraction*100)+"%"));
      if(number(w.reaction_start_ms)&&number(w.reaction_end_ms)&&number(w.trend_delta_st)){
        article.append(make("p","Кандидат реакции "+seconds(w.reaction_start_ms)+" – "+seconds(w.reaction_end_ms)+
          " · "+(w.trend_delta_st>0?"+":"")+w.trend_delta_st.toFixed(1)+" полутона (только допустимое окно)"));
      }
      const plot=pitchGraph(w);if(plot)article.append(plot);
      rows.append(article);
    }
    if(data.reaction_candidate){
      const c=data.reaction_candidate;
      const labels={"pitch-up":"повышение вокала","pitch-down":"понижение вокала","entry":"вступление слоя","lift":"рост слоя"};
      const msg=make("p","Кандидат V2: "+(labels[c.kind]||String(c.kind))+" · "+String(c.role||"")+
        " · "+seconds(c.start_ms)+" – "+seconds(c.end_ms)+(number(c.trend_delta_st)?" · "+c.trend_delta_st.toFixed(1)+" полутона":"")+
        " · только если разрешён существующий цветовой кадр.");
      rows.append(msg);
    }
    if(Array.isArray(data.cues)&&data.cues.length){
      const heading=make("strong","Независимые слои / признаки из сохранённых карт");
      rows.append(heading);
      const cueList=make("ul","");
      cueList.className="terminal-instrument-cues";
      const pos=number(data.position_s)?data.position_s*1000:null;
      const filtered=pos===null?data.cues:data.cues.filter(c=>number(c.start_ms)&&number(c.end_ms)&&c.end_ms>=pos-5000&&c.start_ms<=pos+5000);
      for(const c of filtered.slice(0,24))cueList.append(make("li",seconds(c.start_ms)+" – "+seconds(c.end_ms)+" · "+String(c.role||"unknown")+" / "+String(c.kind||"cue")+" · "+String(c.source||"map")));
      if(!cueList.childElementCount)cueList.append(make("li","Нет сохранённых признаков рядом с позицией."));
      rows.append(cueList);
    }
    if(Array.isArray(data.annotations)&&data.annotations.length){
      const summary=make("p","Ручные метки (не результат распознавания):");summary.className="hint";rows.append(summary);
      for(const a of data.annotations.slice(0,32)) rows.append(make("p",seconds(a.start_ms)+" · "+String(a.label||a.kind||"метка").slice(0,100)));
    }
    source.textContent="F0 — оценка основной частоты в изолированной дорожке, не доказательство конкретного инструмента. Неподтверждённые кадры остаются неизвестными.";
  }
  async function refresh(force=false){
    if(!opened||!panel.open||pending||(!force&&Date.now()-last<1000))return;
    pending=true;const token=generation, track=select.value||null;
    try{
      if(!loaded||force){
        const listing=await request({op:"catalog"});
        if(token!==generation||!opened||!panel.open)return;
        const selected=select.value;select.replaceChildren();
        const all=document.createElement("option");all.value="";all.textContent="Текущая карта C";select.append(all);
        for(const row of (Array.isArray(listing.tracks)?listing.tracks.slice(0,100):[])){
          const key=typeof row==="string"?row:row?.track;
          if(typeof key!=="string"||!key.startsWith("C · AI · "))continue;
          const op=document.createElement("option");op.value=key;op.textContent=key.replace(/^C · AI · /,"");select.append(op);
        }
        select.value=[...select.options].some(o=>o.value===selected)?selected:"";
        loaded=true;
      }
      const data=await request({op:"read",track:select.value||null});
      if(token===generation&&opened&&panel.open)draw(data);
    }catch(e){if(token===generation)status.textContent="Ошибка: "+String(e.message||e).slice(0,180);}
    finally{pending=false;last=Date.now();if(token!==generation&&opened&&panel.open)refresh(true);}
  }
  panel.addEventListener("toggle",()=>{generation++;if(panel.open)refresh(true);});
  select.addEventListener("change",()=>{generation++;refresh(true);});
  $("refresh")?.addEventListener("click",()=>refresh(true));
  document.addEventListener("rgb-terminal-tab",e=>{opened=e.detail?.page==="timeline";generation++;if(opened&&panel.open)refresh(true);});
  document.addEventListener("rgb-terminal-state",e=>{
    const current=e.detail?.timeline_context;
    const identity=current?.track||null;
    if(identity!==context){context=identity;generation++;last=0;}
    if(opened&&panel.open)refresh(false);
  });
})();
