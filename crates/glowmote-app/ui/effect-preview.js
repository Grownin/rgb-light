(() => {
  "use strict";
  if (location.origin !== "http://127.0.0.1:8815") return;
  const byId=id=>document.getElementById(id);
  const panel=byId("sync-effect-preview");
  if (!panel) return;
  const status=byId("sync-effect-preview-status"), cue=byId("sync-effect-preview-cue");
  const geometry=byId("sync-effect-preview-geometry"), blockers=byId("sync-effect-preview-blockers");
  const calibrate=byId("sync-effect-preview-calibrate");
  const statuses={
    loading:"Читаю проверенную карту в фоне", ready:"Подготовленная карта проверена",
    "no-supported-cues":"На карте нет подходящих подсказок",
    "waiting":"Выбери карту C или запусти музыку", unconfirmed_cursor:"Нет подтверждённой позиции карты C",
    stale:"Источник или карта изменились; прежние подсказки скрыты", missing:"Нет подготовленной карты 6s",
    "pending-alignment":"6s не прошла проверку; только C",
    "verified-silent-c-only":"Проверенная тишина; только C",
    invalid:"Карта 6s неподдерживаемая или не прошла проверку",
    stale_generation:"Выбор изменился; жду свежую карту"
  };
  const reasons={
    shadow_only:"режим только просмотра",no_verified_timing:"нет разрешения передачи по актуальным замерам",
    baseline_cadence_unproven:"не доказано свободное окно исходного C",
    no_current_cue:"в этой точке нет нового приёма",protected_c:"исходный рисунок C защищён",
    c_window_too_short:"слишком короткое окно до следующего события C",
    no_verified_pair:"нет двойного цифрового подтверждения пары",
    pair_not_approved:"пара ещё не одобрена",palette_disabled:"палитра выключена",
    palette_invalid:"профиль палитры не прошёл проверку",room_unconfirmed:"границы комнаты не подтверждены",
    no_physical_proof:"предпросмотр без физического доказательства",unconfirmed_cursor:"нет текущей позиции",
  };
  let state=window.rgbTerminalLastState||null, page=null, requested=false, revision=0;
  let key=null,lastRequest=-Infinity;
  const finite=x=>typeof x==="number"&&Number.isFinite(x);
  const uidOK=x=>typeof x==="string"&&/^[a-f0-9]{64}-[0-9]{1,12}$/.test(x);
  function timecode(t) {
    if (!finite(t)||t<0) return "—";
    const ms=Math.floor(t*1000+.001), mins=Math.floor(ms/60000);
    return String(mins).padStart(2,"0")+":"+String(Math.floor(ms/1000)%60).padStart(2,"0")+"."+String(ms%1000).padStart(3,"0");
  }
  function wipe(message) {
    status.textContent=message;cue.textContent="";geometry.textContent="";blockers.textContent="";
  }
  function identity(s) {
    if (!s) return null;
    const d=s.features?._diagnostic||{};
    return JSON.stringify([s.mode,s.settings?.pilot,s.brightness,s.device,s.preview,s.room_profile,s.telemetry?.session,d.track,d.map_uid,
      d.map_epoch,d.sync_anchor_epoch,d.sync_generation,d.cue_ledger_epoch,s.settings]);
  }
  function validBinding(data,s) {
    const b=data.binding;if (!b) return ["waiting","unconfirmed_cursor","stale_generation"].includes(data.status);
    if (!s||b.mode!==s.mode||b.requested!==s.settings?.pilot||b.brightness!==s.brightness) return false;
    if(b.mode==="idle") return b.track===s.settings?.pilot && b.position_s===null;
    const f=s.features||{},d=f._diagnostic||{};
    const epoch=d.map_epoch??null, ae=d.sync_anchor_epoch??null, ag=d.sync_generation??null;
    if(b.mode!=="music"||f.mapped!==true||b.track!==d.track||!uidOK(b.uid)||b.uid!==d.map_uid||
      s.track_smoothness?.track!==b.track||b.session!==s.telemetry?.session||epoch!==b.epoch||
      ae!==b.anchor_epoch||ag!==b.anchor_generation||d.cue_ledger_epoch?.[1]!==b.ledger_generation||
      d.cue_ledger_epoch?.[0]?.[0]!==b.track||d.cue_ledger_epoch?.[0]?.[1]!==b.uid||!finite(b.position_s)||!finite(d.position_s)||
      Math.abs(b.position_s-d.position_s)>.65||!finite(b.frame_generation_s)||!finite(d.generation_s)||
      Math.abs(b.frame_generation_s-d.generation_s)>.8) return false;
    // A just-ended cue must not linger as "current" across the next state poll.
    return !data.cue || (d.position_s>=data.cue.start_s && d.position_s<data.cue.end_s);
  }
  function render(data) {
    if (!data||data.schema!==1||data.shadow!==true||data.sent!==false||data.active_count!==0||
        !validBinding(data,state)) {
      wipe("Выбор или позиция изменились; жду свежий расчёт.");return;
    }
    const b=data.binding;
    status.textContent="РАСЧЁТ · НЕ ОТПРАВЛЕНО · "+(statuses[data.status]||"Проверка недоступна")+
      (b?.track?" · "+b.track.replace(/^C · AI · /,""):"")+
      (uidOK(b?.uid)?" · UID "+b.uid.slice(0,8)+"…":"")+
      (data.count>0?" · окон на карте: "+data.count:"");
    const candidate=data.cue||data.example;
    if (candidate&&typeof candidate.name==="string"&&typeof candidate.id==="number"&&candidate.id>=1&&candidate.id<=25) {
      const prefix=data.cue?"Подсказка в снимке "+timecode(b.position_s)+": ":"Пример с карты (не текущая позиция): ";
      cue.textContent=prefix+"№"+candidate.id+" "+candidate.name+" · "+timecode(candidate.start_s)+"–"+timecode(candidate.end_s)+
        (data.concurrent_count>1?" · ещё "+(data.concurrent_count-1)+" кандидатов":"");
      const runs=candidate.geometry;
      if (Array.isArray(runs)&&runs.length>=2&&runs.length<=6&&runs.every(n=>Number.isInteger(n)&&n>=4)&&
        runs.reduce((a,n)=>a+n,0)===200) {
        geometry.textContent="План геометрии, LED: "+runs.map((n,i)=>((i+Number(candidate.flip===true))%2?"B":"A")+" "+n).join(" / ")+
          " · не подтверждённый цвет и не последний отправленный кадр.";
      } else geometry.textContent="";
    } else {
      cue.textContent=b?.mode==="music"&&data.status==="ready"?"В этом снимке нет подходящего нового эффекта.":"";
      geometry.textContent="";
    }
    const deny=Array.isArray(data.blockers)?data.blockers.map(x=>reasons[x]).filter(Boolean):[];
    const pairStatus=data.palette?.status==="approved_pair_present"?"Оптическая пара подтверждена для профиля; не разрешение кадра. ":
      "";
    const timing=data.transport?.observed==="warm"?"Есть исторические ACK в сессии; не разрешение слота. ":"";
    blockers.textContent=pairStatus+timing+(deny.length?"Почему не отправляется: "+deny.join("; ")+".":"Только просмотр; ничего не отправлено.");
  }
  async function poll(force=false) {
    if (!panel.open||page!=="diagnostics"||requested||(!force&&Date.now()-lastRequest<900)) return;
    const token=revision;
    requested=true;lastRequest=Date.now();
    try {
      // Intentionally GET only, no request body / source selection from UI.
      const res=await fetch("/__sync/effect-preview",{method:"GET",headers:{"X-Sync":"1"},
        cache:"no-store",signal:AbortSignal.timeout(5000)});
      if (!res.ok) throw new Error("Диагностика недоступна");
      const data=await res.json();
      if (token===revision&&panel.open&&page==="diagnostics") {displayed=data;render(data);}
    } catch (_) {
      if (token===revision&&panel.open&&page==="diagnostics") wipe("Диагностика недоступна; свет не менялся.");
    } finally {requested=false;}
  }
  function update(s) {
    state=s;const next=identity(s);
    if (key!==next) {key=next;revision++;displayed=null;wipe("Выбор изменился; жду свежий расчёт.");}
    // Never leave an expired cue on the screen while waiting for a response.
    if (panel.open&&page==="diagnostics"&&lastDisplayedExpiry(s)) wipe("Позиция изменилась; жду свежий расчёт.");
    poll();
  }
  // Rendering uses a timecode snapshot, not claim of future execution; every
  // >.8 sec poll replaces it. On a source change wipe synchronously.
  function lastDisplayedExpiry(s) {
    if(!displayed||!displayed.cue)return false;
    return !validBinding(displayed,s);
  }
  let displayed=null;
  // Use a single asynchronous poll for the visible card. This event stream
  // already comes from the existing state refresh; no background timer.
  document.addEventListener("rgb-terminal-state",ev=>update(ev.detail));
  document.addEventListener("rgb-terminal-tab",ev=>{
    page=ev.detail?.page||null;revision++;
    if(page==="diagnostics"&&panel.open)poll(true);
    else {displayed=null;wipe("Открой раздел для проверки карты.");}
  });
  panel.addEventListener("toggle",()=>{
    revision++;displayed=null;
    if(panel.open&&page==="diagnostics") poll(true);
    else wipe("Открой раздел для проверки карты.");
  });
  // Navigation only. In particular do not click either existing optical
  // sample button automatically, including from preview mode.
  calibrate?.addEventListener("click",()=>{
    byId("terminal-tab-calibration")?.click();
    const card=byId("sync-palette-test");if(card)card.open=true;
    const calibration=byId("sync-effect-calibration-bulk");
    if(calibration){calibration.open=true;calibration.scrollIntoView?.({block:"nearest"});}
  });
  const currentPage=byId("terminal-page-diagnostics");
  page=currentPage&&!currentPage.hidden?"diagnostics":null;
  if(state)key=identity(state);
  if(panel.open&&page==="diagnostics")poll(true);
})();
