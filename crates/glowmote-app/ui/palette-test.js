(() => {
  "use strict";
  if (location.origin !== "http://127.0.0.1:8815") return;
  const panel = document.getElementById("sync-palette-test");
  if (!panel) return;
  const pair = document.getElementById("sync-palette-pair");
  const level = document.getElementById("sync-palette-level");
  const status = document.getElementById("sync-palette-status");
  const buttons = [...panel.querySelectorAll("[data-palette-view]")];
  const byId = key => document.getElementById("sync-optical-"+key);
  const form = byId("form");
  const report = byId("report");
  const opticalStatus = byId("status");
  const observationSelect = byId("records");
  const rgb = /^#[0-9a-f]{6}$/i;
  let current=null, historyWarning="", expiryTimer=0, saving=false, benchRunning=false;
  let playing=Boolean(window.rgbTerminalLastState)&&window.rgbTerminalLastState.mode!=="idle", paletteState=null, candidates=[];
  const probeButtons=[];
  const make=(tag,caption,cls)=>{
    const el=document.createElement(tag);
    if (caption) el.textContent=caption;
    if (cls) el.className=cls;
    return el;
  };
  const probeNames={
    "fill-a-2":"1 · A #010201 · заливка 2%",
    "fill-b-2":"2 · B #010102 · заливка 2%",
    "bulk-aba":"Проба 1 · A/B/A (#010201 / #010102)",
    "bulk-bab":"Проба 2 · B/A/B (поменять местами)",
  };
  let additional=null, palettePanel=null, relative=null, conditions=null, cancelSample=null, pendingDeletion=null, deletionExpiry=0;
  if (form&&typeof panel.insertBefore==="function"&&pair?.parentElement) {
    const box=make("details",null,"terminal-expert-live");
    box.id="sync-effect-calibration-bulk";
    box.append(make("summary","Пара для новых эффектов · две статические пробы"),
      make("p","После «Стоп» и ручного подключения: нажми A/B/A, отметь оба увиденных оттенка, различимость, относительную яркость и условия. Сохрани. Затем нажми B/A/B и повтори с теми же условиями. Если оттенки одинаковы или один ярче, так и отметь.","hint"),
      make("p","A/B/A и B/A/B используют реальные границы комнаты. Каждая кнопка — одна покадровая команда без поля яркости. ACK подтверждает отправку, а не видимый свет. Одобрение пары отдельно, новые эффекты пока только расчёт.","hint"));
    const grid=make("div",null,"sync-pair");
    const fills=make("details"),fillGrid=make("div",null,"sync-pair");
    fills.append(make("summary","Дополнительно · контроль одноцветной заливки"),fillGrid);
    for (const [id,label] of Object.entries(probeNames)) {
      const button=make("button",label);
      button.type="button";
      button.dataset.opticalProbe=id;
      probeButtons.push(button); (id.startsWith("bulk-")?grid:fillGrid).append(button);
    }
    const next=make("details");
    next.append(make("summary","Другие пары одинакового цифрового бюджета"));
    const label=make("label","Коды · сумма / пик ","row");
    additional=make("select");
    additional.setAttribute("aria-label","Дополнительная пара точных RGB");
    for (const [id,caption] of [
      ["53-","#020003 ↔ #020300 · 5 / 3"],["63-","#020103 ↔ #020301 · 6 / 3"],
      ["54-","#010103 ↔ #010301 · 5 / 3"],["43-","#010003 ↔ #010300 · 4 / 3"],
      ["74-","#040003 ↔ #040300 · 7 / 4"],["21-","#010001 ↔ #010100 · 2 / 1"],
    ]) additional.add(new Option(caption,id));
    additional.value="53-";
    label.append(additional); next.append(label);
    const nextGrid=make("div",null,"sync-pair");
    for (const layout of ["aba","bab"]) {
      const btn=make("button",layout==="aba"?"Показать A/B/A":"Показать B/A/B");
      btn.type="button";btn.dataset.opticalLayout=layout;probeButtons.push(btn);nextGrid.append(btn);
    }
    next.append(nextGrid);box.append(grid,fills,next);
    panel.insertBefore(box,pair.parentElement);
    const relativeLabel=make("label","Относительная яркость ","row");
    relative=make("select");
    relative.setAttribute("aria-label","Субъективная относительная яркость двух областей");
    for (const [value,label] of [
      ["unsure","Не уверен"],["same","Кажется одинаковой"],
      ["a_brighter","Первый из показанных оттенков ярче"],["b_brighter","Второй из показанных оттенков ярче"],
    ]) relative.add(new Option(label,value));
    relative.value="unsure";relativeLabel.append(relative);
    const conditionsLabel=make("label","Условия просмотра ","row");
    conditions=make("input");
    conditions.type="text";conditions.maxLength=96;conditions.placeholder="Например: лампа выкл., смотрю от стола";
    conditionsLabel.append(conditions);
    cancelSample=make("button","Отменить отметку");cancelSample.type="button";
    const save=byId("save");
    form.insertBefore(relativeLabel,save);
    form.insertBefore(conditionsLabel,save);
    form.insertBefore(cancelSample,save);
    const request=make("p",null,"hint");
    request.id="sync-optical-request";
    form.insertBefore(request,byId("source"));
    palettePanel=make("details");
    palettePanel.append(make("summary","Подтверждённые пары · экспериментальная палитра"),
      make("p","Повтори A/B/A и B/A/B на той же карте, с одинаковыми условиями (запиши их одинаковыми словами), двумя отмеченными цветами и оценками «Да» и «Кажется одинаковой». Одобрение пары и включение палитры — разные действия после «Стоп». Исходная динамика остаётся.","hint"));
    const paletteBody=make("div");
    palettePanel.append(paletteBody);
    palettePanel.dataBox=paletteBody;panel.append(palettePanel);
  }
  const allButtons=[...buttons,...probeButtons];
  function swatch(hex,level) {
    if (!rgb.test(hex)) return "";
    const gain=255/(level===null?7:Math.max(1,Math.floor(255*level/100)));
    return "rgb("+[1,3,5].map(i=>Math.min(255,Math.round(parseInt(hex.slice(i,i+2),16)*gain))).join(",")+")";
  }
  function reading(sample, seen, rating) {
    const result={yes:"да",weak:"слабо",no:"нет",unrated:"без оценки"}[rating];
    const values=sample.codes.map((code,i)=>{
      const found=seen[i]||{};
      return code+" → "+[found.color,found.name].filter(Boolean).join(" ")||
        code+" → не отмечено";
    });
    return values.map((value,i)=>seen[i]?.color||seen[i]?.name?value:sample.codes[i]+" → не отмечено").join(" / ") +
      " · "+(sample.route==="diy_upload"?"различимость: ":"видимость: ")+result;
  }
  function routeInfo(sample) {
    return sample.route==="diy_upload" ?
      "diy_upload · "+(sample.geometry?.layout==="aba"?"A/B/A":sample.geometry?.layout==="bab"?"B/A/B":"градиент")+
        " · без поля яркости"+(sample.brightness===null?"":" (расчёт "+sample.brightness+"%)")+
        " · RLE "+(sample.payload?.runs||[]).map(([n,code])=>n+"×"+code).join("/") :
      "diy_fill · заливка "+sample.view.toUpperCase()+" · "+sample.brightness+"% в команде";
  }
  function updateOpticalControls() {
    if (!form) return;
    const enabled=Boolean(current?.id)&&Date.now()<current.until&&!historyWarning&&!saving&&!benchRunning&&!playing;
    byId("save").disabled=!enabled;
    for (const side of ["a","b"]) {
      for (const key of ["color","use","name"]) byId(key+"-"+side).disabled=!enabled;
    }
    byId("rating").disabled=!enabled;
    if (relative) {relative.disabled=!enabled||current?.sample.codes.length!==2;relative.parentElement.hidden=current?.sample.codes.length!==2;}
    if (conditions) conditions.disabled=!enabled;
    if (cancelSample) cancelSample.disabled=saving||!current?.id;
    for (const button of probeButtons) button.disabled=playing||saving||benchRunning||sending;
    if (pendingDeletion&&(pendingDeletion!==observationSelect.value||Date.now()>=deletionExpiry)) {
      pendingDeletion=null;byId("clear").textContent="Удалить выбранную запись";
    }
    byId("clear").disabled=saving||!observationSelect.value||Boolean(historyWarning);
  }
  function shadeNote(side) {
    const chosen=byId("use-"+side).checked;
    byId("observed-"+side).textContent=chosen?"Отмечено: "+byId("color-"+side).value.toUpperCase():
      "Цвет ещё не отмечен.";
  }
  function showOptical(data) {
    if (!form) return;
    const sample=data.sample;
    if (!sample || !Array.isArray(sample.codes) || ![1,2].includes(sample.codes.length) ||
        !sample.codes.every(code=>typeof code==="string"&&rgb.test(code))) return;
    const previous=current;
    const id=typeof data.sample_id==="string"&&!data.preview ? data.sample_id : null;
    current={sample,id,until:Date.now()+Math.max(0,Number(data.expires_in_s)||0)*1000};
    form.hidden=false;
    byId("row-b").hidden=sample.codes.length===1;
    if (byId("request")) byId("request").textContent="Запрос · "+(probeNames[sample.transition]||sample.transition);
    byId("source").textContent=(data.preview?"Без отправки · ":id?"ACK · подтверждённая команда · ":"Без свежего ACK · ")+
      routeInfo(sample)+(typeof data.evidence?.ack_ms==="number"?" · "+data.evidence.ack_ms+" мс":"");
    byId("rating-label").textContent=sample.codes.length===2?"Насколько различимы края?":"Насколько виден оттенок?";
    if (!id||id!==previous?.id) {
      byId("rating").value="unrated";
      if (relative) relative.value="unsure";
      for (const side of ["a","b"]) {
        byId("color-"+side).value="#808080";
        byId("use-"+side).checked=false;
        byId("name-"+side).value="";
        shadeNote(side);
      }
    }
    for (const [i,code] of sample.codes.entries()) {
      const side=i===0?"a":"b";
      const layout=sample.geometry?.layout;
      const label=sample.codes.length===1 ? sample.view.toUpperCase() : layout==="bab" ?
        (i===0?"B / края":"A / середина") : layout==="aba" ?
        (i===0?"A / края":"B / середина") : side.toUpperCase();
      byId("left-label-"+side).textContent="Код "+label+(data.preview?" · рассчитано":" · отправлено");
      byId("right-label-"+side).textContent="Оттенок "+label+" · что я вижу";
      byId("code-"+side).textContent=code.toUpperCase()+" · "+sample.route;
      byId("nominal-"+side).style.background=swatch(code,sample.brightness);
    }
    opticalStatus.textContent=id?"Оценить можно в пределах трёх минут с ответа на свежий образец.":
      "Без свежего физического образца наблюдение не сохраняется.";
    clearTimeout(expiryTimer);
    if (id) expiryTimer=setTimeout(()=>{
      if (current?.id===id) {
        opticalStatus.textContent="Время оценки истекло. Покажи образец заново.";
        updateOpticalControls();
      }
    },Math.max(0,current.until-Date.now())+20);
    updateOpticalControls();
  }
  async function opticalRequest(body) {
    const reply=await fetch("/__sync/optical-calibration",{
      method:body?"POST":"GET",headers:{"Content-Type":"application/json","X-Sync":"1"},
      body:body?JSON.stringify(body):undefined,signal:AbortSignal.timeout(20000)});
    const data=await reply.json();
    if (!reply.ok) {
      const err=new Error(data.error||"Наблюдения недоступны");
      err.status=reply.status; throw err;
    }
    return data;
  }
  function drawPalette() {
    if (!palettePanel||!paletteState) return;
    const root=palettePanel.dataBox, isOn=paletteState.enabled===true;
    const toggle=make("button",isOn?"Выключить опытную палитру":"Включить опытную палитру");
    toggle.type="button";toggle.disabled=playing||saving||Boolean(paletteState.warning);
    toggle.onclick=()=>changePalette({op:"enable_palette",enabled:!isOn});
    const approved=new Set(paletteState.approved_ids||[]);
    const label=make("p",(isOn?"Включена":"Выключена")+" · одобрено пар: "+approved.size+
      (paletteState.stale_count?" · устарело: "+paletteState.stale_count:""),"hint");
    const rows=candidates.map(candidate=>{
      const row=make("div",null,"row");
      const enabled=approved.has(candidate.id);
      const button=make("button",enabled?"Снять одобрение":"Одобрить пару");
      button.type="button";button.disabled=playing||saving||Boolean(paletteState.warning);
      button.onclick=()=>changePalette({op:"approve_pair",id:candidate.id,approved:!enabled});
      row.append(make("span",candidate.codes.join(" ↔ ")+" · bulk · "+candidate.conditions,"hint"),button);
      return row;
    });
    const stale=(Array.isArray(paletteState.stale_ids)?paletteState.stale_ids:[]).map(id=>{
      const button=make("button","Снять устаревшее одобрение "+id.slice(0,6));
      button.type="button";button.disabled=playing||saving||Boolean(paletteState.warning);
      button.onclick=()=>changePalette({op:"approve_pair",id,approved:false});
      return button;
    });
    root.replaceChildren(toggle,label,...(rows.length?rows:[make("p","Пока нет повторно подтверждённых пар.","hint")]),...stale);
  }
  async function changePalette(body) {
    if (playing||saving) return;
    saving=true;updateOpticalControls();drawPalette();
    try {updateHistory(await opticalRequest(body));opticalStatus.textContent="Настройка палитры сохранена только для следующих запусков.";}
    catch(err){opticalStatus.textContent=err.message;}
    finally{saving=false;updateOpticalControls();drawPalette();}
  }
  function updateHistory(data) {
    historyWarning=data.warning||"";
    const records=Array.isArray(data.records)?data.records:[];
    paletteState=data.palette||null;
    candidates=Array.isArray(data.candidates)?data.candidates:[];
    const legacy=new Set(data.legacy_ids||[]);
    const old=data.historical;
    const lines=[];
    if (old) {
      lines.push("Предыдущее качественное наблюдение (не новая калибровка): "+old.context+" · "+
        old.descriptions.map(([code,name])=>code+" → "+name).join(" / "));
    }
    for (const row of records) {
      const strength={same:"похожая",a_brighter:"первый ярче",b_brighter:"второй ярче",unsure:"не уверен"};
      lines.push((legacy.has(row.id)?"История · ":"")+routeInfo(row.sample)+" · "+reading(row.sample,row.seen,row.rating)+
        (row.relative&&row.sample.route==="diy_upload"?" · яркость: "+strength[row.relative]:"")+
        (row.conditions?" · "+row.conditions:""));
    }
    if (historyWarning) lines.push(historyWarning);
    report.value=lines.join("\n")||"Пока нет наблюдений.";
    observationSelect.replaceChildren(new Option("Выбрать…",""),...records.filter(row=>!legacy.has(row.id)).map(row=>
      new Option(row.sample.codes.join(" → ")+" · "+row.sample.route+" · "+(row.evidence?.ack_at||"").slice(11,19),row.id)));
    updateOpticalControls();drawPalette();
  }
  if (form) {
    for (const side of ["a","b"]) {
      byId("color-"+side).oninput=()=>{byId("use-"+side).checked=true;shadeNote(side);};
      byId("use-"+side).onchange=()=>shadeNote(side);
    }
    observationSelect.onchange=()=>{
      pendingDeletion=null;byId("clear").textContent="Удалить выбранную запись";updateOpticalControls();
    };
    form.onsubmit=async ev=>{
      ev.preventDefault();
      if (byId("save").disabled) return;
      const previous=current;
      const seen=previous.sample.codes.map((_,i)=>{
        const side=i===0?"a":"b";
        return {color:byId("use-"+side).checked?byId("color-"+side).value:null,name:byId("name-"+side).value};
      });
      saving=true;updateOpticalControls();
      try {
        const body={op:"save",sample_id:previous.id,seen,rating:byId("rating").value};
        if (relative) body.relative=relative.disabled&&previous.sample.codes.length===1?"unsure":relative.value;
        if (conditions) body.conditions=conditions.value;
        const data=await opticalRequest(body);
        updateHistory(data); opticalStatus.textContent="Наблюдение записано. На ленту ничего не отправлялось.";
      } catch (err) {
        if (err.status===409 && current?.id===previous.id) current.id=null;
        opticalStatus.textContent=err.message;
      } finally {saving=false;updateOpticalControls();}
    };
    byId("clear").onclick=async ()=>{
      if (byId("clear").disabled) return;
      const selected=observationSelect.value;
      if (pendingDeletion!==selected||Date.now()>=deletionExpiry) {
        pendingDeletion=selected;deletionExpiry=Date.now()+15000;
        byId("clear").textContent="Подтвердить удаление";
        const caption=observationSelect.selectedOptions?.[0]?.textContent||selected;
        opticalStatus.textContent="Удалить «"+caption+"»? Повтори клик в течение 15 с. Это не отправляет световую команду.";
        return;
      }
      pendingDeletion=null;byId("clear").textContent="Удалить выбранную запись";
      saving=true;updateOpticalControls();
      try {
        updateHistory(await opticalRequest({op:"clear",id:observationSelect.value}));
        opticalStatus.textContent="Наблюдение удалено.";
      } catch (err) {opticalStatus.textContent=err.message;}
      finally {saving=false;updateOpticalControls();}
    };
    byId("copy").onclick=async ()=>{
      try {
        await navigator.clipboard.writeText(report.value);
        opticalStatus.textContent="Список скопирован. Вставь его в чат, когда будешь готов.";
      } catch (_) {
        report.focus(); report.select();
        opticalStatus.textContent="Список выделен. Нажми Ctrl+C.";
      }
    };
    if (cancelSample) cancelSample.onclick=async ()=>{
      if (cancelSample.disabled) return;
      if (current) current.id=null;
      clearTimeout(expiryTimer);
      updateOpticalControls();
      try {updateHistory(await opticalRequest({op:"cancel"}));opticalStatus.textContent="Отметка отменена; рисунок на ленте не менялся.";}
      catch(err){opticalStatus.textContent=err.message;}
    };
    if (typeof document.addEventListener==="function") document.addEventListener("rgb-terminal-state",event=>{
      const next=event.detail?.mode!=="idle";
      if (next===playing) return;
      playing=next;updateOpticalControls();drawPalette();
    });
    opticalRequest().then(updateHistory).catch(err=>{
      historyWarning=err.message;report.value=err.message;updateOpticalControls();
    });
  }
  let sending=false;
  for (const button of allButtons) button.onclick = async () => {
    if (button.disabled||sending||saving||benchRunning) return;
    const probe=button.dataset.opticalProbe||(button.dataset.opticalLayout&&"bulk-"+additional.value+button.dataset.opticalLayout);
    const body=probe?{probe}:{transition:pair.value,brightness:Number(level.value),view:button.dataset.paletteView};
    if (probe&&current) {current.id=null;clearTimeout(expiryTimer);}
    sending=true;
    for (const item of allButtons) item.disabled=true;
    updateOpticalControls();
    status.textContent = "Проверяю один статический образец…";
    try {
      const reply=await fetch("/__sync/palette-test",{
        method:"POST",headers:{"Content-Type":"application/json","X-Sync":"1"},
        body:JSON.stringify(body),signal:AbortSignal.timeout(25000)
      });
      const data=await reply.json();
      if (!reply.ok) throw new Error(data.error||"Тест не подтверждён");
      showOptical(data);
      status.textContent=(data.preview?"Предпросмотр без ленты":
        data.unchanged?"Тот же образец; нового ACK нет":"Команда принята. Оцени свет на ленте глазами")+
        (data.sample?" · "+routeInfo(data.sample):"");
    } catch (err) {status.textContent=err.message||"Тест не подтверждён";}
    finally {
      sending=false;
      for (const item of allButtons) item.disabled=false;
      updateOpticalControls();
    }
  };
  const speed = document.getElementById("sync-transport-test");
  const speedId = key => document.getElementById("sync-speed-test-"+key);
  const runs = speedId("runs");
  const fill = speedId("fill");
  const run = speedId("run");
  const recover = speedId("recover");
  const refresh = speedId("refresh");
  const testStatus = speedId("status");
  const results = speedId("results");
  if (!speed || !runs || !fill || !run || !recover || !refresh || !testStatus || !results) return;
  const options=[2,3,6,12,14,15,28];
  const endpoint="/__sync/transport-test";
  let bench=null, cooldown=0, availableUntil=0, wake=0, readNumber=0;
  const lockButtons=()=>{
    const blocked=benchRunning||playing||Date.now()<cooldown;
    fill.disabled=run.disabled=blocked;
    recover.disabled=blocked||!bench?.recovery_after_runs||Date.now()>=availableUntil;
    runs.disabled=benchRunning;
    refresh.disabled=benchRunning;
  };
  const title=key=>{
    if (key==="fill") return "Заливка";
    const [type,count]=key.split(":");
    if (type==="recovery") return "Заливка после "+count+" участков";
    return count+" участков"+(count==="2"?" · 100 + 100 LED":"")+" · "+Math.ceil(Number(count)/14)+" пак.";
  };
  const pretty=val=>Math.round(val*10)/10;
  const latency=data=>"p50 "+pretty(data.p50_ms)+" · p95 "+pretty(data.p95_ms)+" · макс "+pretty(data.max_ms)+" мс";
  const draw=data=>{
    bench=data;
    const at=Date.now();
    cooldown=at+Math.max(0,data.remaining_ms||0);
    availableUntil=data.recovery_after_runs?at+120000:0;
    if (wake) clearTimeout(wake);
    if (data.remaining_ms>0) wake=setTimeout(lockButtons,data.remaining_ms+20); // UI only, no request
    const keys=["fill",...options.map(n=>"bulk:"+n),...options.map(n=>"recovery:"+n)];
    const rows=data.results||{};
    results.replaceChildren(...keys.filter(key=>!key.startsWith("recovery:")||rows[key]).map(key=>{
      const row=rows[key];
      if (!row) return make("p",title(key)+" · 0/"+(data.target||20)+" ACK","hint");
      const count=row.count+"/"+(data.target||20)+" ACK · запуски "+row.sessions+" · "+Math.round(row.age_s)+" с назад";
      const caveat=row.count<(data.target||20)||row.sessions<2?" · выборка мала":"";
      const gap=row.gap_from_bulk_ack?" · пауза после bulk: "+latency(row.gap_from_bulk_ack):"";
      return make("p",title(key)+" · "+count+" · "+latency(row)+gap+caveat,"hint");
    }));
    if (data.warning) results.append(make("p",data.warning,"hint"));
    lockButtons();
  };
  const transport=async body=>{
    const opts={headers:{"X-Sync":"1"}, signal:AbortSignal.timeout(15000)};
    if (body) {
      opts.method="POST";opts.headers["Content-Type"]="application/json";opts.body=JSON.stringify(body);
    }
    const reply=await fetch(endpoint,opts);
    const data=await reply.json();
    if (!reply.ok) throw new Error(data.error||"Контроллер не ответил");
    return data;
  };
  const read=async()=>{
    const revision=++readNumber;
    try {
      const data=await transport();
      if (!benchRunning&&readNumber===revision) draw(data);
    } catch (err) {
      if (!benchRunning&&readNumber===revision) testStatus.textContent=err.message;
    }
  };
  const send=async body=>{
    if (playing||benchRunning||sending||saving||Date.now()<cooldown) return;
    ++readNumber;
    benchRunning=true;lockButtons();
    if (current) {current.id=null;clearTimeout(expiryTimer);}
    for (const item of allButtons) item.disabled=true;
    updateOpticalControls();
    testStatus.textContent="Жду ACK · отправлен один образец…";
    try {
      const data=await transport(body);
      if (data.preview) {
        testStatus.textContent="Предпросмотр: "+data.runs+" участков. BLE-команды и замера не было.";
      } else {
        draw(data);
        testStatus.textContent=title(data.key)+": ACK "+data.ack_ms+" мс"+
          (data.gap_from_bulk_ack_ms!=null?" · пауза от bulk ACK "+data.gap_from_bulk_ack_ms+" мс":"")+
          (data.recorded?"":" · вне допустимого диапазона, не учтён");
      }
    } catch(err) {
      testStatus.textContent=err.message||"Образец не подтверждён";
    } finally {
      benchRunning=false;
      for (const item of allButtons) item.disabled=false;
      updateOpticalControls();
      lockButtons();
    }
  };
  fill.onclick=()=>{if (!fill.disabled) return send({op:"fill"});};
  run.onclick=()=>{const n=Number(runs.value);if (!run.disabled&&options.includes(n)) return send({op:"bulk",runs:n});};
  recover.onclick=()=>{if (!recover.disabled) return send({op:"recover"});};
  refresh.onclick=read;
  if (speed.addEventListener) speed.addEventListener("toggle",()=>{if (speed.open) read();});
  if (document.addEventListener) document.addEventListener("rgb-terminal-state",event=>{
    playing=event.detail?.mode!=="idle";lockButtons();
  });
  lockButtons();
})();
