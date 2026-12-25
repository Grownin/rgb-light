(() => {
  "use strict";
  const nav=document.querySelector(".terminal-nav");
  if (!nav) return;
  const tabs=Array.from(nav.querySelectorAll("[data-terminal-tab]"));
  const pages=Array.from(document.querySelectorAll("[data-terminal-page]"));
  const preview=document.body.dataset.preview==="true";
  const visibleTabs=tabs.filter(tab=>{
    const visible=!preview||tab.dataset.terminalTab!=="native";
    tab.hidden=!visible;
    return visible;
  });
  let selected=null;
  const more=document.getElementById("terminal-more-toggle");
  const morePanel=document.getElementById("terminal-more-panel");
  const primaryTabs=visibleTabs.filter(tab=>tab.dataset.terminalExtra!=="true");
  const extraTabs=visibleTabs.filter(tab=>tab.dataset.terminalExtra==="true");
  const extraTitles={room:"Комната",timeline:"Таймлайн",diagnostics:"Диагностика",
    calibration:"Тесты",ab:"A/B",cinema:"Кино",native:"Ручное"};
  let moreOpen=false;
  function showMore(value) {
    moreOpen=Boolean(value);
    if (nav.dataset) nav.dataset.moreOpen=String(moreOpen);
    if (morePanel) morePanel.hidden=!moreOpen;
    for (const tab of primaryTabs) tab.tabIndex=0;
    for (const tab of extraTabs) tab.tabIndex=moreOpen?0:-1;
    if (more) {
      const activeExtra=extraTitles[selected]||"";
      more.tabIndex=0;
      more.dataset.currentExtra=String(Boolean(activeExtra));
      more.setAttribute("aria-expanded",String(moreOpen));
      more.setAttribute("aria-label",(moreOpen?"Свернуть дополнительные разделы":"Дополнительные разделы")+
        (activeExtra?"; открыт раздел "+activeExtra:""));
      const label=more.querySelector?.("strong");
      if (label) label.textContent=moreOpen?"Ещё ▴":"Ещё ▾";
    }
  }
  more?.addEventListener("click",()=>showMore(!moreOpen));
  for (const item of document.querySelectorAll("[data-terminal-go]")) {
    if (item.dataset.terminalGo) item.addEventListener("click",()=>open(item.dataset.terminalGo,true));
  }
  const cards=Array.from(document.querySelectorAll("[data-calibration-card]")).filter(card=>Object.hasOwn(card.dataset,"calibrationCard"));
  const calibrationHost=document.getElementById("sync-calibration-host");
  const calibrationBack=document.getElementById("terminal-calibration-back");
  function calibrationFocus() {
    const focused=cards.some(card=>card.open);
    if (calibrationHost?.dataset) calibrationHost.dataset.cardOpen=String(focused);
    if (calibrationBack) calibrationBack.hidden=!focused;
  }
  for (const card of cards) card.addEventListener("toggle",()=>{
    if (card.open) for (const other of cards) if (other!==card) other.open=false;
    calibrationFocus();
  });
  calibrationBack?.addEventListener("click",()=>{
    for (const card of cards) card.open=false;
    calibrationFocus();
  });
  calibrationFocus();
  function open(page,focus=false) {
    const target=visibleTabs.find(tab=>tab.dataset.terminalTab===page);
    if (!target||!pages.some(view=>view.dataset.terminalPage===page)) return false;
    for (const tab of visibleTabs) tab.setAttribute("aria-pressed",String(tab===target));
    for (const view of pages) view.hidden=view.dataset.terminalPage!==page;
    const changed=selected!==page;
    selected=page;
    showMore(target.dataset.terminalExtra==="true");
    if (focus) target.focus();
    if (changed) document.dispatchEvent(new CustomEvent("rgb-terminal-tab",{detail:{page}}));
    return true;
  }
  // Keyboard traverses only the currently exposed navigation. Collapsed
  // additional pages cannot be focused by arrows; the More button is an
  // ordinary accessible disclosure, not a fake tab or a hardware action.
  function navItems() {
    return [...primaryTabs,...(more?[more]:[]),...(moreOpen?extraTabs:[])];
  }
  function navigate(item,e) {
    if (e.key==="Escape"&&moreOpen) {
      e.preventDefault();showMore(false);more?.focus();return;
    }
    const items=navItems(),i=items.indexOf(item),size=items.length;
    if (i<0||!size) return;
    let next=null;
    if (e.key==="ArrowRight"||e.key==="ArrowDown") next=(i+1)%size;
    else if (e.key==="ArrowLeft"||e.key==="ArrowUp") next=(i+size-1)%size;
    else if (e.key==="Home") next=0;
    else if (e.key==="End") next=size-1;
    if (next===null) return;
    e.preventDefault();
    const target=items[next];
    // Preserve automatic activation for exposed page buttons; the More
    // disclosure itself is only focused, never implicitly expanded.
    if (target.dataset.terminalTab) open(target.dataset.terminalTab,true);
    else target.focus();
  }
  for (const tab of visibleTabs) {
    tab.addEventListener("click",()=>open(tab.dataset.terminalTab));
    tab.addEventListener("keydown",e=>navigate(tab,e));
  }
  more?.addEventListener("keydown",e=>navigate(more,e));
  const put=(id,value)=>{
    const target=document.getElementById(id);
    if (target&&target.textContent!==value) target.textContent=value;
    if (target&&["sync-now-map","sync-now-playing"].includes(id)) target.title=String(value||"");
  };
  const finite=value=>typeof value==="number"&&Number.isFinite(value);
  const percentage=value=>finite(value)&&0<=value&&value<=100;
  const timecode=value=>{
    if (!finite(value)||value<0) return "—:—";
    const ms=Math.floor(value*1000+.001);
    const minutes=Math.floor(ms/60000), seconds=Math.floor(ms/1000)%60;
    return String(minutes).padStart(2,"0")+":"+String(seconds).padStart(2,"0")+"."+
      String(ms%1000).padStart(3,"0");
  };
  function trackTitle(state,key) {
    if (typeof key!=="string"||!key) return "";
    const row=state.pilot_labels?.[key];
    if (Array.isArray(row)) return row.filter(v=>typeof v==="string"&&v.trim()).join(" — ");
    return key.replace(/^AI\s*·\s*/,"").slice(0,160);
  }
  const sliders=["sync-level","sync-track-smoothness"].map(id=>document.getElementById(id));
  function paintSliders() {
    for (const node of sliders) {
      if (!node) continue;
      const lo=Number(node.min), hi=Number(node.max), val=Number(node.value);
      const position=hi>lo&&finite(val)?100*Math.min(1,Math.max(0,(val-lo)/(hi-lo))):0;
      node.style.setProperty("--terminal-progress",position.toFixed(1)+"%");
    }
  }
  for (const node of sliders) node?.addEventListener("input",paintSliders);
  let themeRevision=null;
  const themeKeys=new Set(["--bg","--card","--card-border","--text","--muted","--track","--accent","--accent-text","--error","--ok",
    "--term-header","--term-workspace","--term-panel","--term-low","--term-button","--term-hover","--term-pressed",
    "--term-primary","--term-primary-border","--term-primary-text","--term-active","--term-active-border","--term-active-text",
    "--term-active-caption","--term-danger-border","--term-track","--term-range-border","--term-graph"]);
  function applyTheme(theme) {
    if (!theme || theme.source!=="kitty" || !theme.colors || theme.revision===themeRevision || !document.body.style) return;
    for(const [key,value] of Object.entries(theme.colors)) {
      if(themeKeys.has(key) && typeof value==="string" && /^#[0-9a-f]{6}$/i.test(value))
        document.body.style.setProperty(key,value);
    }
    themeRevision=theme.revision;
    document.body.dataset.theme="kitty";
  }
  function update(state) {
    if (!state||typeof state!=="object") return;
    applyTheme(state.terminal_theme);
    const features=state.features||{}, music=state.mode==="music";
    const context=state.timeline_context, authoritative=Object.hasOwn(state,"timeline_context");
    const selectedTrack=state.track_smoothness?.track;
    const position=authoritative ? context?.position_s : features.position;
    const trackKey=authoritative ? context?.track : (selectedTrack||features.track);
    const mapped=music&&finite(position)&&position>=0&&(authoritative ?
      typeof trackKey==="string"&&Boolean(trackKey)&&(!selectedTrack||selectedTrack===trackKey) : features.mapped===true);
    const intent=state.telemetry?.last_intent;
    paintSliders();
    const title=mapped ? trackTitle(state,trackKey||intent?.track) : "";
    const heading=title||(music?"Ожидаю совпадение с картой C":"Нет активного трека");
    put("sync-now-playing",heading);
    const titleNode=document.getElementById("sync-now-playing");
    if (titleNode&&titleNode.title!==heading) titleNode.title=heading;
    put("sync-now-time",mapped?timecode(position):"—:—");
    const metric=percentage(features.sync_quality) ? " · совпадение "+Math.round(features.sync_quality)+"%" : "";
    const lock=features.sync_lock;
    const lockLabels={locked:"V2 · карта C подтверждена",hold:"V2 · удержание",acquire:"V2 · поиск отпечатка",reacquire:"V2 · повторный поиск",end:"V2 · конец песни",waiting:"V2 · ожидание"};
    put("sync-now-map",lock&&state.settings?.sync_lock_v2?(lockLabels[lock.state]||"V2 · проверка")+metric:
      mapped?"Карта C подтверждена"+metric:"Карта C не подтверждена");
    const ack=state.telemetry?.last_ack;
    put("sync-now-latency",mapped&&!state.preview&&state.telemetry?.active&&finite(ack?.elapsed_ms)&&ack.elapsed_ms>=0
      ? "ACK "+ack.elapsed_ms.toFixed(1)+" мс" : "ACK —");
    const mode=state.preview?"PREVIEW / БЕЗ BLE":state.mode==="music"?
      "MUSIC / "+(state.settings?.scheduler_v2?"SCHED V2":"СИНХР"):
      state.mode==="classic"?"CLASSIC / ЗВУК":state.mode==="cinema"?"SCREEN / КИНО":"IDLE / ОЖИДАНИЕ";
    put("sync-now-mode",mode);
    const badge=document.getElementById("sync-now-mode");
    if (badge) badge.dataset.live=String(!state.preview&&["music","cinema","classic"].includes(state.mode));
    const closeIntent=mapped&&intent?.track&&intent.track===trackKey&&finite(intent.position_s)&&
      Math.abs(intent.position_s-position)<1.2;
    const layers=mapped?(features.instrument_layers||(closeIntent?intent.cues?.instrument_layers:null)):null;
    put("sync-now-stem-source",layers?"Уровни по карте C":"Нет данных по слоям");
    for (const [key,label] of [["voice","Вокал"],["bass","Бас"],["drums","Ударные"],["other","Остальное"]]) {
      const meter=document.getElementById("sync-now-role-"+key);
      const layer=layers?.[key], known=finite(layer?.level)&&layer.level>=0&&layer.level<=1&&typeof layer.active==="boolean";
      const display=known?Math.round(100*layer.level)+"%":"—";
      put("sync-now-role-"+key+"-value",display);
      if (!meter) continue;
      const parent=meter.closest("[data-terminal-stem]");
      if (parent) {
        parent.dataset.known=String(known);
        parent.dataset.active=String(known&&layer.active);
        parent.title=known?label+" · "+(layer.active?"активен":"неактивен")+" · "+display:label+" · нет данных";
      }
      meter.value=known?layer.level:0;
      meter.setAttribute("aria-valuetext",known?display+(layer.active?" · активен":" · неактивен"):"Нет данных");
    }
  }
  document.addEventListener("rgb-terminal-state",e=>update(e.detail));
  // The old firmware UI remains reachable when this same source is served on
  // the private proxy rather than through the PC sync listener.
  if (!open(!preview&&location.port==="8814"?"native":"music")) open(visibleTabs[0]?.dataset.terminalTab);
  paintSliders();
  if (window.rgbTerminalLastState) update(window.rgbTerminalLastState);
})();
