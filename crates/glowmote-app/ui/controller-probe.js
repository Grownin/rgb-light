(() => {
  "use strict";
  if (location.origin !== "http://127.0.0.1:8815") return;
  const el=key=>document.getElementById("sync-controller-"+key);
  const panel=el("probe");
  if (!panel) return;
  const keys=["baseline","deferred","deferred-3","deferred-6","deferred-12","abort","refresh","target","pixel","style","native","static","status",
    "match","same","other","observation","history","seen-baseline","motion-ok","return-motion","native-return","accent-choice","accent-info","accent-consent","accent-run","short-consent","short-run","controls-state"];
  const fields=Object.fromEntries(keys.map(key=>[key,el(key)]));
  if (Object.values(fields).some(x=>!x)) return;
  const url="/__sync/controller-probe";
  let state=null,inflight=false,reading=false,deferring=false,aborting=false,epoch=0,cooldown=0,expiry=0,timer=0,accentCooldown=0;
  let playing=(window.rgbTerminalLastState?.mode||"idle")!=="idle", probeView="accent";
  const probeTabs=Array.from(panel.querySelectorAll?.("[data-probe-tab]")||[]);
  const probePages=Array.from(panel.querySelectorAll?.("[data-probe-page]")||[]);
  function selectProbe(name,reset=true) {
    if (!probePages.some(page=>page.dataset.probePage===name)) return;
    probeView=name;
    if (reset) clearConsent();
    for (const button of probeTabs) button.setAttribute("aria-pressed",String(button.dataset.probeTab===name));
    for (const page of probePages) page.hidden=page.dataset.probePage!==name;
    buttons();
  }
  for(const button of probeTabs) button.addEventListener("click",()=>selectProbe(button.dataset.probeTab));
  const toLabel={baseline:"База 100+100",pixel:"Один LED",native:"Стиль SGLS",deferred:"Проба с паузой",native_return:"Возврат в статический DIY",accent_audition:"Один рассчитанный акцент β",accent_short_audition:"Одна короткая калибровка 500 мс"};
  const observation={as_expected:"как описано",no_change:"без изменений",other:"иначе"};
  const guidance={
    baseline:"Сравни первые 100 LED и вторые 100: видны две разные половины?",
    pixel:"Посмотри на указанный LED: изменился только он?",
    native:"Сравни оттенки на ленте; для стиля 0 ожидается один неподвижный оттенок.",
    accent_audition:"Отметь «Как описано», если завершение заметно и затем лента стала неподвижной. Если был неожиданный рывок, движение осталось или переход неприятен — «Иначе», не повторяй пробу.",
    accent_short_audition:"Отметь «Как описано» только если увидел один ожидаемый тёмный возврат, движение полностью прекратилось и не было неожиданного или неприятного эффекта. Иначе — «Иначе»; не повторяй пробу.",
    native_return:"Отметь «Как описано», если вся лента стала неподвижной и одноцветной без лишнего рывка. «Иначе» — если осталось движение, появился промежуточный резкий переход или что-то не совпало.",
    deferred:"Отметь «Как описано», если старый рисунок оставался около 2 секунд, а затем появилось выбранное количество зон. «Иначе» — если изменился раньше, погас или мигнул.",
  };
  function clearConsent() {
    fields["seen-baseline"].checked=false;
    fields["motion-ok"].checked=false;
    fields["return-motion"].checked=false;
    fields["accent-consent"].checked=false;
    fields["short-consent"].checked=false;
  }
  function selectedAccent() {
    return (state?.audition?.cues||[]).find(c=>c.cue_id===fields["accent-choice"].value);
  }
  function accentInfo() {
    const c=selectedAccent();
    fields["accent-info"].textContent=c ?
      c.track+" · "+(c.position_ms/1000).toFixed(3)+" с · "+c.section+
      " · старый цвет "+c.expected_rgb+" · рассчитанный рисунок "+c.projected_ms+" мс"+
      " · ручная пауза "+c.manual_hold_ms+" мс · модель отправки ±"+c.simulated_selected_send_max_ms+" мс (не оптика).":
      (state?.audition?.warning||"Нет подходящих подтвержденных математических окон в локальном плане.");
  }
  function buttons() {
    const blocked=inflight||reading||playing||state?.preview||!state?.valid_map||!state?.idle;
    const waiting=Date.now()<cooldown;
    const valid=!!state?.supported&&Date.now()<expiry;
    const style=Number(fields.style.value);
    const supportedStyle=Number.isInteger(style)&&style>=0&&style<=7;
    const deferReady=!blocked&&!waiting&&valid&&state?.can_defer&&state?.deferred_available;
    const nativeReady=!blocked&&!waiting&&valid&&supportedStyle;
    const returnReady=!blocked&&!waiting&&valid&&state?.can_native_return&&state?.native_return_available;
    fields["return-motion"].disabled=!returnReady;
    fields["native-return"].disabled=!returnReady||!fields["return-motion"].checked;
    const accent=selectedAccent();
    const accentReady=!blocked&&!waiting&&Date.now()>=accentCooldown&&valid&&state?.can_defer&&
      state?.active?.kind==="baseline"&&state?.audition_available&&!!accent;
    fields["accent-choice"].disabled=!!blocked||!state?.audition?.available;
    fields["accent-consent"].disabled=!accentReady;
    fields["accent-run"].disabled=!accentReady||!fields["accent-consent"].checked;
    fields["short-consent"].disabled=!accentReady;
    fields["short-run"].disabled=!accentReady||!fields["short-consent"].checked;
    accentInfo();
    fields.baseline.disabled=!!blocked||waiting;
    fields["seen-baseline"].disabled=!deferReady;
    fields["motion-ok"].disabled=!nativeReady||style===0;
    if (!valid) clearConsent();
    for (const key of ["deferred","deferred-3","deferred-6","deferred-12"])
      fields[key].disabled=!deferReady||!fields["seen-baseline"].checked;
    fields.abort.disabled=!deferring||aborting;
    fields.pixel.disabled=!!blocked||waiting||!valid||fields.target.value===""||!state?.pixel_available?.includes(Number(fields.target.value));
    fields.native.disabled=!nativeReady||(style>0&&!fields["motion-ok"].checked);
    fields.static.disabled=!!blocked||waiting||!valid;
    fields.refresh.disabled=inflight||reading;
    for (const name of ["match","same","other"]) fields[name].disabled=!!blocked||Date.now()>=expiry||!state?.active?.id;
    let reason;
    if (deferring) reason="Проба идёт. «Отменить пробу» доступна до финальной отправки.";
    else if (inflight) reason="Ждём ответ на одну команду. Остальные кнопки испытания временно недоступны.";
    else if (reading) reason="Получаю состояние. Световых команд нет.";
    else if (!state) reason="Нет свежего состояния. Нажми «Обновить журнал».";
    else if (state.preview) reason="Предпросмотр: проба без контроллера недоступна.";
    else if (playing||!state.idle) reason="Сначала останови музыку.";
    else if (!state.valid_map) reason="Нужна подтверждённая карта на 200 LED.";
    else if (waiting) reason="Пауза 1,25 с после ACK. Кнопки включатся автоматически, команд не будет.";
    else if (!valid) reason=["deferred","native_return","accent_audition","accent_short_audition"].includes(state?.active?.kind) ? "Проба завершена. Отметь наблюдение; перед новым образцом снова нужна база 100/100." : "База отсутствует или истекла (120 с). Нажми «База 100/100».";
    else {
      if (probeView==="accent") {
        if (!state?.audition_available||!state?.audition?.available) reason="Нет подходящего готового акцента в плане.";
        else if (!state?.can_defer||state?.active?.kind!=="baseline") reason="Для пробы удара нужна новая база 100/100.";
        else if (Date.now()<accentCooldown) reason="Подожди окончания безопасной паузы перед следующим акцентом.";
        else if (!accent) reason="Выбери реальный момент трека.";
        else if (!fields["accent-consent"].checked) reason="Подтверди, что видишь базу. Затем нажми кнопку удара.";
        else reason="Готово: один клик покажет один акцент без музыки.";
      } else if (probeView==="zones") {
        reason=!deferReady?"Покажи свежую базу 100/100 для рисунка с паузой.":!fields["seen-baseline"].checked?
          "Подтверди две половины, затем выбери число зон.":"Готово: выбери число зон.";
      } else if (probeView==="pixel") {
        reason=state?.pixel_available?.length?"Выбери диод и нажми «Изменить один LED».":"Для изменения диодов покажи базу заново.";
      } else {
        reason=returnReady&&!fields["return-motion"].checked?"Подтверди движение для измерения перехода в DIY.":
          nativeReady&&style>0&&!fields["motion-ok"].checked?"Подтверди выбранный движущийся стиль.":"Готово. Выбор кнопки отправит одну пробу.";
      }
    }
    if (fields["controls-state"].textContent!==reason) fields["controls-state"].textContent=reason;
  }
  function scheduleButtons() {
    if (timer) clearTimeout(timer);
    const now=Date.now();
    const remaining=[cooldown-now,expiry-now,accentCooldown-now].filter(n=>n>0);
    if (remaining.length===0) return;
    timer=setTimeout(()=>{
      buttons();
      if (state?.active&&Date.now()>=expiry&&panel.open&&!inflight&&!reading) {
        // Only fetch updated state. Never write anything on a timer.
        refresh(true);
      } else scheduleButtons();
    },Math.min(...remaining)+15);
  }
  function describe(trial) {
    const parts=[toLabel[trial.kind]||"Проба",trial.kind==="deferred" ? trial.request_ms+" мс ответ моста" : trial.ack_ms+" мс до ACK"];
    if (trial.kind==="native") parts.push("№"+trial.style,(trial.sent_rgb||[]).join(" / "));
    if (trial.kind==="pixel") parts.push("LED "+trial.led+" (индекс "+trial.index+")",trial.baseline_rgb+" → "+trial.sent_rgb?.[0]);
    if (["accent_audition","accent_short_audition"].includes(trial.kind) && trial.audition) {
      const a=trial.audition;
      parts[1]="ответ моста "+trial.request_ms+" мс";
      parts.push(trial.cue?.track+" · "+(trial.cue?.position_ms/1000).toFixed(3)+" с",
        a.outcome==="dark_fill_acknowledged"?"темный возврат ACK":"отменено: известный статический цвет ACK",
        "фактический код "+a.actual_rgb,"native ACK "+a.native_ms+" мс",
        "пауза "+a.hold_ms+" мс","DEN без ACK + DOOD ACK "+a.return_ms+" мс");
    }
    if (trial.kind==="native_return" && trial.native_return) {
      const r=trial.native_return;
      parts[1]="ответ моста "+trial.request_ms+" мс";
      parts.push("стиль "+r.style+" → "+r.rgb+" · 200 LED · 3%",
        "DEN отправлен без ACK "+r.enter_ms+" мс",
        "DOOD ACK "+r.fill_ms+" мс", "весь возврат до ACK "+r.total_ms+" мс");
    }
    if (trial.kind==="deferred" && trial.deferred) {
      const timing=trial.deferred;
      parts.push("ожидаемо зон: "+(timing.groups||trial.groups||2));
      parts.push(timing.outcome==="reveal_written"?"финал отправлен":"исход: "+timing.outcome);
      if (timing.stage_ms!=null) parts.push("ACK загрузки "+timing.stage_ms+" мс");
      if (timing.pause_ms!=null) parts.push("фактическая пауза "+timing.pause_ms+" мс");
      if (timing.reveal_ms!=null) parts.push("отправка финала "+timing.reveal_ms+" мс");
      if (timing.reveal_confirmed===false&&timing.outcome==="reveal_written") parts.push("финал без отдельного ACK");
      if (timing.connection_retired) parts.push("соединение закрыто, подключи вручную");
    }
    if (trial.observation) parts.push("глазами: "+observation[trial.observation]);
    return parts.join(" · ");
  }
  function update(data) {
    if (state?.active?.id!==data.active?.id) clearConsent();
    state=data;
    const wait=Math.max(0,data.wait_ms||0);
    cooldown=Date.now()+wait;
    expiry=Date.now()+Math.max(0,data.expires_in_ms||0);
    accentCooldown=Date.now()+Math.max(0,data.audition_wait_ms||0);
    const current=fields["accent-choice"].value;
    fields["accent-choice"].replaceChildren();
    const blank=document.createElement("option");blank.value="";blank.textContent="Выбрать момент…";
    fields["accent-choice"].append(blank);
    for(const cue of data.audition?.cues||[]) {
      const option=document.createElement("option");option.value=cue.cue_id;
      option.textContent=cue.track+" · "+(cue.position_ms/1000).toFixed(3)+" с";
      fields["accent-choice"].append(option);
    }
    fields["accent-choice"].value=(data.audition?.cues||[]).some(c=>c.cue_id===current)?current:"";
    scheduleButtons();
    const picked=fields.target.value;
    fields.target.replaceChildren();
    for (const [slot, index] of (data.region||[]).entries()) {
      const option=document.createElement("option");
      option.value=String(slot);
      option.textContent="LED "+(index+1)+" · индекс "+index;
      option.disabled=!data.pixel_available?.includes(slot);
      fields.target.append(option);
    }
    const available=data.pixel_available||[];
    fields.target.value=available.includes(Number(picked))&&picked!==""?picked:available.length?String(available[0]):"";
    const rows=(data.history||[]).slice().reverse().map(trial=>{
      const row=document.createElement("p");row.className="hint";
      row.textContent=describe(trial);return row;
    });
    if (data.warning) {
      const row=document.createElement("p");row.textContent=data.warning;rows.push(row);
    }
    fields.history.replaceChildren(...rows);
    fields.observation.textContent=data.active?(guidance[data.active.kind]||"Отметь реальное наблюдение."):"Отметки не отправляют световых команд.";
    buttons();
  }
  async function request(data) {
    const opts={headers:{"X-Sync":"1"},signal:AbortSignal.timeout(20000)};
    if (data) {
      opts.method="POST";opts.headers["Content-Type"]="application/json";opts.body=JSON.stringify(data);
    }
    const response=await fetch(url,opts);
    const result=await response.json();
    if (!response.ok) throw new Error(result.error||"Проба не состоялась.");
    return result;
  }
  async function refresh(quiet=false) {
    if (inflight||reading) return;
    const local=++epoch;
    reading=true;buttons();
    try {
      const result=await request();
      if (epoch!==local||inflight) return;
      update(result);
      if (!quiet) {
        if (!result.valid_map) fields.status.textContent="Нужна подтверждённая карта на 200 LED.";
        else if (result.preview) fields.status.textContent="Предпросмотр: радио и замеры недоступны.";
        else if (!result.supported) fields.status.textContent="Сначала явно покажи базу 100/100.";
      }
    } catch(err) {
      if (epoch===local&&!inflight) {
        state=null;
        fields.status.textContent=err.message;
      }
    } finally {
      if (epoch===local) {reading=false;buttons();}
    }
  }
  async function send(data,status) {
    if (inflight||reading||playing) return;
    clearConsent();
    ++epoch;inflight=true;deferring=data.op==="deferred"||data.op==="deferred_pattern"||data.op==="accent_audition"||data.op==="accent_short_audition";buttons();
    fields.status.textContent=status||"Жду подтверждение одной команды…";
    let phase=null;
    if (data.op==="deferred"||data.op==="deferred_pattern") phase=setTimeout(()=>{
      if (inflight&&!aborting) fields.status.textContent="Пауза близка к завершению. Смотри, когда сменится рисунок.";
    },1800);
    try {
      const result=await request(data);
      update(result);
      if (result.trial) fields.status.textContent=describe(result.trial);
    } catch(err) {
      state=null;
      fields.status.textContent=err.message+" Обнови журнал и при необходимости покажи базу.";
    } finally {
      if (phase) clearTimeout(phase);
      inflight=false;deferring=false;aborting=false;buttons();
    }
  }
  fields.refresh.onclick=()=>refresh();
  fields.target.onchange=buttons; // changing selection cannot send
  fields.style.onchange=()=>{fields["motion-ok"].checked=false;buttons();};
  fields["seen-baseline"].onchange=buttons;
  fields["motion-ok"].onchange=buttons;
  fields["return-motion"].onchange=buttons;
  fields["accent-choice"].onchange=()=>{fields["accent-consent"].checked=false;fields["short-consent"].checked=false;buttons();};
  fields["accent-consent"].onchange=buttons;
  fields["accent-run"].onclick=()=>{
    const c=selectedAccent();
    if (!fields["accent-run"].disabled&&c&&fields["accent-consent"].checked)
      return send({op:"accent_audition",cue_id:c.cue_id,consent:true},
        "Одна отдельная проба без музыки: стиль 1, затем исходный неподвижный темный цвет. Отмена убирает темный удар.");
  };
  fields["short-consent"].onchange=buttons;
  fields["short-run"].onclick=()=>{
    const c=selectedAccent();
    if (!fields["short-run"].disabled&&c&&fields["short-consent"].checked)
      return send({op:"accent_short_audition",cue_id:c.cue_id,consent:true},
        "Одна короткая проба 500 мс, без музыки и повторов.");
  };
  fields["native-return"].onclick=()=>{
    if (!fields["native-return"].disabled&&fields["return-motion"].checked&&state?.active?.id)
      return send({op:"native_return",id:state.active.id,motion_seen:true},
        "Один возврат: смотри, остановилось ли движение и остался ли один оттенок…");
  };

  fields.baseline.onclick=()=>{if (!fields.baseline.disabled) return send({op:"baseline"});};
  fields.pixel.onclick=()=>{if (!fields.pixel.disabled) return send({op:"pixel",slot:Number(fields.target.value)});};
  fields.deferred.onclick=()=>{
    if (!fields.deferred.disabled && fields["seen-baseline"].checked)
      return send({op:"deferred"},"Смотри на прежний рисунок. Запрошена пауза около 2 секунд…");
  };
  for (const groups of [3,6,12]) {
    const key="deferred-"+groups;
    fields[key].onclick=()=>{
      if (!fields[key].disabled&&fields["seen-baseline"].checked)
        return send({op:"deferred_pattern",groups,baseline_seen:true},
          "Смотри: старые две половины должны удерживаться около 2 с, затем появиться "+groups+" зон…");
    };
  }
  fields.abort.onclick=async()=>{
    if (fields.abort.disabled) return;
    aborting=true;buttons();
    try {
      await request({op:"abort"});
      if (deferring) fields.status.textContent="Запрошена отмена. Жду очистки контроллера…";
    } catch(err) {
      if (deferring) fields.status.textContent=err.message;
      aborting=false;buttons();
    }
  };
  fields.native.onclick=()=>{
    if (fields.native.disabled) return;
    const style=Number(fields.style.value);
    if (!Number.isInteger(style)||style<0||style>7) return;
    if (style===0||fields["motion-ok"].checked)
      return send({op:"native",style,motion_ok:style!==0});
  };
  fields.static.onclick=()=>{if (!fields.static.disabled) return send({op:"native",style:0,motion_ok:false});};
  for (const [key,mark] of [["match","as_expected"],["same","no_change"],["other","other"]]) {
    fields[key].onclick=()=>{if (!fields[key].disabled&&state?.active?.id)
      return send({op:"observe",id:state.active.id,observation:mark},"Сохраняю наблюдение без команды ленте…");};
  }
  panel.addEventListener("toggle",()=>{clearConsent();buttons();if (panel.open) refresh(true);});
  document.addEventListener("rgb-terminal-state",e=>{
    const next=e.detail?.mode!=="idle";
    const changed=next!==playing;
    playing=next;
    if (changed) clearConsent();
    buttons();
    if (changed&&!playing&&panel.open) refresh(true);
  });
  if(probePages.length) selectProbe("accent",false);
  else buttons();
  if (panel.open) refresh(true);
})();
