//! Single-user, one-shot deferred drawing. No transport auto-connect, no timing mode.
use std::sync::{
    Arc, Mutex as StdMutex,
    atomic::{AtomicBool, AtomicU8, AtomicU64, Ordering},
};
use std::time::Duration;

use glowmote_core::static_drawing::StaticDrawing;
use glowmote_core::{Rgb, ideal};
use tokio::sync::{Notify, oneshot, watch};
use tokio::time::{Instant, sleep_until, timeout};

use crate::{Controller, Error, Link, Radio, Result};

pub type DeferredMarks = Vec<(&'static str, Duration)>;
const LEDS: u16 = 200;
const HOLD: Duration = Duration::from_secs(2);
const STAGE_LIMIT: Duration = Duration::from_secs(3);
const WRITE_LIMIT: Duration = Duration::from_millis(800);
const CLEANUP_LIMIT: Duration = Duration::from_millis(900);
const RETIRE_LIMIT: Duration = Duration::from_millis(750);
const NATIVE_RETURN_LIMIT: Duration = Duration::from_millis(2600);

const PENDING: u8 = 0;
const CANCELLED: u8 = 1;
const REVEAL: u8 = 2;

#[derive(Default)]
struct Ticket {
    phase: AtomicU8,
    cancelled: Notify,
    timed: Option<Timed>,
    music: Option<MusicAccent>,
}
struct MusicAccent {
    id:u64,den_due:Instant,dark_due:Instant,ready:AtomicBool,
    den_requested:Notify,den_done:watch::Sender<bool>,fire:Notify,
    result:watch::Sender<Option<MusicAccentReceipt>>,
}
#[derive(Debug,Clone,serde::Serialize)]
pub struct MusicAccentReceipt {pub outcome:&'static str,pub id:u64,pub rgb:&'static str,marks:Vec<DeferredProbeMark>}
#[derive(Debug,serde::Serialize)]
pub struct MusicAccentReady {pub id:u64,pub native_ack:bool,pub remaining_ms:u64}
struct Timed {
    id: u64,
    deadline: Instant,
    ready: AtomicBool,
    commit: Notify,
    result: watch::Sender<Option<DeferredProbeReceipt>>,
}
#[derive(Debug, serde::Serialize)]
pub struct PreparedReceipt {
    pub id: u64,
    pub stage_confirmed: bool,
    pub remaining_ms: u64,
    marks: Vec<DeferredProbeMark>,
}
struct CancelUntilReady(Option<Arc<Ticket>>);
impl Drop for CancelUntilReady {
    fn drop(&mut self) {
        if let Some(t) = self.0.take() {
            t.abort();
        }
    }
}

impl Ticket {
    fn abort(&self) -> &'static str {
        match self
            .phase
            .compare_exchange(PENDING, CANCELLED, Ordering::AcqRel, Ordering::Acquire)
        {
            Ok(_) => {
                self.cancelled.notify_one();
                "abort_requested"
            }
            Err(CANCELLED) => "abort_requested",
            Err(_) => "reveal_already_started",
        }
    }
    fn is_cancelled(&self) -> bool {
        self.phase.load(Ordering::Acquire) == CANCELLED
    }
    async fn wait_cancelled(&self) {
        while !self.is_cancelled() {
            self.cancelled.notified().await;
        }
    }
    fn claim_reveal(&self) -> bool {
        self.phase
            .compare_exchange(PENDING, REVEAL, Ordering::AcqRel, Ordering::Acquire)
            .is_ok()
    }
}

#[derive(Default)]
pub(crate) struct Registry(StdMutex<Option<Arc<Ticket>>>, AtomicU64, StdMutex<Option<Instant>>);
impl Registry {
    fn jobs(&self) -> std::sync::MutexGuard<'_, Option<Arc<Ticket>>> {
        self.0.lock().unwrap_or_else(|err| err.into_inner())
    }
    fn claim(&self) -> Result<Arc<Ticket>> {
        self.claim_ticket(Arc::new(Ticket::default()))
    }
    fn claim_ticket(&self, ticket: Arc<Ticket>) -> Result<Arc<Ticket>> {
        let mut job = self.jobs();
        if job.is_some() {
            return Err(Error::ProbeConflict(
                "the manual drawing probe is busy".into(),
            ));
        }
        if let Some(id) = ticket.timed.as_ref().map(|x|x.id).or_else(||ticket.music.as_ref().map(|x|x.id)) {
            if id <= self.1.load(Ordering::Acquire) {
                return Err(Error::ProbeConflict("timed ticket must advance".into()));
            }
            self.1.store(id, Ordering::Release);
        }
        *job = Some(ticket.clone());
        Ok(ticket)
    }
    fn timed(&self, id: u64) -> Result<Arc<Ticket>> {
        self.jobs()
            .as_ref()
            .filter(|t| t.timed.as_ref().is_some_and(|s| s.id == id))
            .cloned()
            .ok_or_else(|| Error::ProbeConflict("unknown or expired timed ticket".into()))
    }
    fn music(&self,id:u64)->Result<Arc<Ticket>> {
        self.jobs().as_ref().filter(|t|t.music.as_ref().is_some_and(|x|x.id==id)).cloned()
            .ok_or_else(||Error::ProbeConflict("unknown music accent ticket".into()))
    }
    pub(crate) fn active(&self) -> bool {
        self.jobs().is_some()
    }
    fn abort(&self) -> &'static str {
        self.jobs()
            .as_ref()
            .map_or("no_active_probe", |t| t.abort())
    }
    fn release(&self, ticket: &Arc<Ticket>) {
        let mut slot = self.jobs();
        if slot.as_ref().is_some_and(|t| Arc::ptr_eq(t, ticket)) {
            slot.take();
        }
    }
}
struct CancelOnDrop(Arc<Ticket>);
impl Drop for CancelOnDrop {
    fn drop(&mut self) {
        self.0.abort();
    }
}
struct AuditionCooldown<'a>(&'a Registry);
impl Drop for AuditionCooldown<'_> {
    fn drop(&mut self) { *self.0.2.lock().unwrap_or_else(|e|e.into_inner())=Some(Instant::now()); }
}
struct Release<'a>(&'a Registry, Arc<Ticket>);
impl Drop for Release<'_> {
    fn drop(&mut self) {
        self.0.release(&self.1);
    }
}

#[derive(Debug, Clone, serde::Serialize)]
pub struct DeferredProbeMark {
    step: &'static str,
    ms: f64,
}

#[derive(Debug, Clone, serde::Serialize)]
pub struct DeferredProbeReceipt {
    pub outcome: &'static str,
    leds: u16,
    runs: u8,
    hold_ms: u64,
    reveal_ack: bool,
    connection_retired: bool,
    marks: Vec<DeferredProbeMark>,
}
impl DeferredProbeReceipt {
    fn new(outcome: &'static str, marks: DeferredMarks, connection_retired: bool) -> Self {
        Self {
            outcome,
            leds: LEDS,
            runs: 2,
            hold_ms: HOLD.as_millis() as u64,
            reveal_ack: false,
            connection_retired,
            marks: marks
                .into_iter()
                .map(|(step, age)| DeferredProbeMark {
                    step,
                    ms: (age.as_secs_f64() * 1_000_000.).round() / 1000.,
                })
                .collect(),
        }
    }
}

#[derive(Debug, Clone, serde::Serialize)]
pub struct NativeReturnReceipt {
    outcome: &'static str,
    style: u8,
    leds: u16,
    rgb: &'static str,
    brightness: u8,
    enter_ack: bool,
    fill_ack: &'static str,
    marks: Vec<DeferredProbeMark>,
}

#[derive(Debug,Clone,serde::Serialize)]
pub struct NativeAuditionReceipt {
    outcome:&'static str, leds:u16, brightness:u8, style:u8, requested_rgb:&'static str,
    actual_rgb:&'static str, hold_ms:u16, native_ack:&'static str, enter_ack:bool,
    fill_ack:&'static str, marks:Vec<DeferredProbeMark>,
}

fn sample() -> ideal::DiyUpload {
    ideal::diy_upload(
        &[
            ideal::DiyRun {
                count: 100,
                color: Rgb::new(1, 1, 2),
                mode: ideal::DiyMode::Static,
                speed: 100,
            },
            ideal::DiyRun {
                count: 100,
                color: Rgb::new(1, 2, 1),
                mode: ideal::DiyMode::Static,
                speed: 100,
            },
        ],
        LEDS,
    )
    .expect("fixed, exactly 200 LED probe")
}

async fn retire<L: Link>(slot: &mut Option<L>) {
    if let Some(link) = slot.take() {
        // A timed-out backend write may finish later. Retire the old link,
        // don't queue another reset/reveal on it. Never reopen here.
        let _ = timeout(RETIRE_LIMIT, link.disconnect()).await;
    }
}

async fn abort_stage<L: Link>(
    slot: &mut Option<L>,
    closed: bool,
    start: Instant,
    mut marks: DeferredMarks,
    outcome: &'static str,
) -> DeferredProbeReceipt {
    let cleaned = match slot.as_mut() {
        Some(link) => matches!(
            timeout(
                CLEANUP_LIMIT,
                link.diy_deferred_discard(closed, start, &mut marks)
            )
            .await,
            Ok(Ok(()))
        ),
        None => false,
    };
    if !cleaned {
        retire(slot).await;
        DeferredProbeReceipt::new("cleanup_failed", marks, true)
    } else {
        DeferredProbeReceipt::new(outcome, marks, false)
    }
}

impl<R: Radio> Controller<R> {
    pub fn abort_deferred_probe(&self) -> &'static str {
        self.deferred.abort()
    }

    pub async fn diy_deferred_probe(self: &Arc<Self>) -> Result<DeferredProbeReceipt> {
        let ticket = self.deferred.claim()?;
        // axum may drop the request future on client cancellation. The
        // detached cleanup task still owns the reservation; Drop prevents
        // it from starting the reveal if cancellation won the boundary.
        let _cancel_on_drop = CancelOnDrop(ticket.clone());
        let this = self.clone();
        let job = tokio::spawn(async move {
            let _release = Release(&this.deferred, ticket.clone());
            this.perform_deferred_probe(ticket, None).await
        });
        job.await
            .map_err(|_| Error::Device("deferred drawing task fault".into()))?
    }

    /// Explicit standalone test only; NEVER called by music scheduling.
    /// Optional private music actor. Explicit host commits required before
    /// BOTH mode-entry and dark fill. Expiry/cancel returns known static.
    pub async fn music_accent_begin(self:&Arc<Self>,id:u64,before:glowmote_core::static_drawing::AccentBefore,
        dark:u8,target_ms:u16)->Result<MusicAccentReady>{
        if id==0||!(675..=2000).contains(&target_ms){return Err(Error::Invalid("music cue timing".into()));}
        let color=ideal::CueReturn::from_dark(dark).ok_or_else(||Error::Invalid("music cue color".into()))?;
        let due=Instant::now()+Duration::from_millis(u64::from(target_ms));
        let (den_done,_)=watch::channel(false);let (result,_)=watch::channel(None);
        let ticket=self.deferred.claim_ticket(Arc::new(Ticket{music:Some(MusicAccent{id,
            den_due:due-Duration::from_millis(75),dark_due:due,ready:AtomicBool::new(false),
            den_requested:Notify::new(),den_done,fire:Notify::new(),result}),..Default::default()}))?;
        if self.deferred.2.lock().unwrap_or_else(|e|e.into_inner()).is_some_and(|at|at.elapsed()<Duration::from_secs(2)){
            self.deferred.release(&ticket);return Err(Error::ProbeConflict("accent cooldown".into()));
        }
        let mut cancel=CancelUntilReady(Some(ticket.clone()));
        let (tx,rx)=oneshot::channel();let this=self.clone();
        tokio::spawn(async move {
            let _release=Release(&this.deferred,ticket.clone());let _cooldown=AuditionCooldown(&this.deferred);
            let outcome=this.run_music_accent(ticket.clone(),before,color,tx).await;
            if let Some(t)=ticket.music.as_ref(){
                t.result.send_replace(Some(outcome.unwrap_or(MusicAccentReceipt{outcome:"unknown",id,rgb:"",marks:Vec::new()})));
            }
        });
        let ready=rx.await.map_err(|_|Error::Device("music accent not ready".into()))?;
        cancel.0.take();Ok(ready)
    }
    async fn run_music_accent(&self,ticket:Arc<Ticket>,before:glowmote_core::static_drawing::AccentBefore,
        color:ideal::CueReturn,tx:oneshot::Sender<MusicAccentReady>)->Result<MusicAccentReceipt>{
        let t=ticket.music.as_ref().expect("music ticket");
        let conflict=||Error::ProbeConflict("music accent prior/slot invalid".into());
        let _scan=self.found.try_lock().map_err(|_|conflict())?;
        let mut slot=self.light.try_lock().map_err(|_|conflict())?;
        let link=slot.as_mut().ok_or(Error::NotConnected)?;
        if ticket.is_cancelled()||!link.music_accent_ready(&before)||Instant::now()+Duration::from_millis(600)>t.den_due{return Err(conflict());}
        let start=Instant::now();let mut marks=Vec::new();
        if !matches!(timeout(Duration::from_millis(120),link.music_accent_start(&before,start,&mut marks)).await,Ok(Ok(()))){
            retire(&mut slot).await;return Err(Error::Device("native music entry unknown".into()));
        }
        let minimum=Instant::now()+Duration::from_millis(500);
        let mut entered=false;let mut fired=false;
        if minimum<=t.den_due && !ticket.is_cancelled(){
            t.ready.store(true,Ordering::Release);
            if tx.send(MusicAccentReady{id:t.id,native_ack:true,remaining_ms:t.dark_due.saturating_duration_since(Instant::now()).as_millis() as u64}).is_err(){ticket.abort();}
            let got_den=tokio::select!{biased;
                _=ticket.wait_cancelled()=>false,
                _=sleep_until(t.den_due+Duration::from_millis(25))=>false,
                _=t.den_requested.notified()=>true
            };
            if got_den {
                tokio::select!{biased;_=ticket.wait_cancelled()=>{},_=sleep_until(t.den_due)=>{}}
                if !ticket.is_cancelled()&&Instant::now()<=t.den_due+Duration::from_millis(25){
                    if !matches!(timeout(Duration::from_millis(60),link.music_accent_den(start,&mut marks)).await,Ok(Ok(()))){
                        retire(&mut slot).await;return Err(Error::Device("music DIY entry unknown".into()));
                    }
                    entered=true;t.den_done.send_replace(true);
                    let got_fire=tokio::select!{biased;
                        _=ticket.wait_cancelled()=>false,
                        _=sleep_until(t.dark_due+Duration::from_millis(25))=>false,
                        _=t.fire.notified()=>true
                    };
                    if got_fire {
                        tokio::select!{biased;_=ticket.wait_cancelled()=>{},_=sleep_until(t.dark_due)=>{}}
                        if Instant::now()<=t.dark_due+Duration::from_millis(25)&&ticket.claim_reveal(){
                            fired=true;
                        }
                    }
                }
            }
        }
        let result_color=if fired {color}else{ideal::CueReturn::Base};
        let res=if entered{
            timeout(NATIVE_RETURN_LIMIT,link.music_accent_fill(result_color,
                if fired {Some(t.dark_due+Duration::from_millis(40))}else{None},start,&mut marks)).await
        }else{
            sleep_until(minimum).await;
            timeout(NATIVE_RETURN_LIMIT,link.audition_short_finish(ideal::CueReturn::Base,start,&mut marks)).await
        };
        if !matches!(res,Ok(Ok(()))){
            retire(&mut slot).await;return Err(Error::Device("music return unknown; link retired".into()));
        }
        Ok(MusicAccentReceipt{id:t.id,outcome:if fired{"dark_ack"}else{"cancelled_static"},rgb:result_color.hex(),
            marks:marks.into_iter().map(|(step,age)|DeferredProbeMark{step,ms:age.as_secs_f64()*1000.}).collect()})
    }
    pub async fn music_accent_den(&self,id:u64)->Result<&'static str>{
        let ticket=self.deferred.music(id)?;let t=ticket.music.as_ref().unwrap();let now=Instant::now();
        if !t.ready.load(Ordering::Acquire)||ticket.is_cancelled()||now+Duration::from_millis(35)<t.den_due||now>t.den_due+Duration::from_millis(20){return Err(Error::ProbeConflict("music DEN outside phase".into()));}
        let mut cancel=CancelUntilReady(Some(ticket.clone()));let mut done=t.den_done.subscribe();
        t.den_requested.notify_one();
        timeout(Duration::from_millis(160),async{
            loop{if *done.borrow_and_update(){return Ok::<(),Error>(());}
                done.changed().await.map_err(|_|Error::Device("music DEN unknown".into()))?;}
        }).await.map_err(|_|Error::Device("music DEN confirmation timeout".into()))??;
        cancel.0.take();Ok("den_written")
    }
    pub async fn music_accent_abort_wait(&self,id:u64)->Result<MusicAccentReceipt>{
        let ticket=self.deferred.music(id)?;let t=ticket.music.as_ref().unwrap();
        let mut result=t.result.subscribe();ticket.abort();
        timeout(Duration::from_millis(3600),async{
            loop {if let Some(r)=result.borrow_and_update().as_ref(){return Ok::<MusicAccentReceipt,Error>(r.clone());}
              result.changed().await.map_err(|_|Error::Device("music cancel unknown".into()))?;}
        }).await.map_err(|_|Error::Device("music cancel timeout".into()))?
    }
    pub async fn music_accent_fire(&self,id:u64)->Result<MusicAccentReceipt>{
        let ticket=self.deferred.music(id)?;let t=ticket.music.as_ref().unwrap();let now=Instant::now();
        if !*t.den_done.borrow()||ticket.is_cancelled()||now+Duration::from_millis(35)<t.dark_due||now>t.dark_due+Duration::from_millis(20){return Err(Error::ProbeConflict("music DOOD outside phase".into()));}
        let _cancel=CancelOnDrop(ticket.clone());let mut result=t.result.subscribe();t.fire.notify_one();
        loop{if let Some(r)=result.borrow_and_update().as_ref(){return Ok(r.clone());}
            result.changed().await.map_err(|_|Error::Device("music fill unknown".into()))?;}
    }

    pub async fn accent_audition(self:&Arc<Self>,dark:u8,hold_ms:u16)->Result<NativeAuditionReceipt> {
        if !(1250..=1800).contains(&hold_ms) { return Err(Error::Invalid("hold outside manual 1.25–1.8s window".into())); }
        self.run_audition(dark,hold_ms,false).await
    }
    /// Exact separate manual short calibration, never an automatic music route.
    pub async fn accent_short_audition(self:&Arc<Self>,dark:u8)->Result<NativeAuditionReceipt> {
        self.run_audition(dark,500,true).await
    }
    async fn run_audition(self:&Arc<Self>,dark:u8,hold_ms:u16,short:bool)->Result<NativeAuditionReceipt> {
        let color=ideal::CueReturn::from_dark(dark).ok_or_else(||Error::Invalid("invalid cue color".into()))?;
        let ticket=self.deferred.claim()?;
        if self.deferred.2.lock().unwrap_or_else(|e|e.into_inner()).is_some_and(|at|at.elapsed()<Duration::from_secs(2)) {
            self.deferred.release(&ticket);
            return Err(Error::ProbeConflict("wait two seconds after audition".into()));
        }
        let _cancel=CancelOnDrop(ticket.clone());
        let this=self.clone();
        tokio::spawn(async move {
            let _release=Release(&this.deferred,ticket.clone());
            let _cooldown=AuditionCooldown(&this.deferred);
            let conflict=||Error::ProbeConflict("audition baseline missing or controller busy".into());
            let _scan=this.found.try_lock().map_err(|_|conflict())?;
            let mut slot=this.light.try_lock().map_err(|_|conflict())?;
            let link=slot.as_mut().ok_or(Error::NotConnected)?;
            if ticket.is_cancelled() || !link.audition_ready() { return Err(conflict()); }
            let start=Instant::now();
            let mut marks=Vec::new();
            if !matches!(timeout(NATIVE_RETURN_LIMIT,link.audition_start(start,&mut marks)).await,Ok(Ok(()))) {
                retire(&mut slot).await;
                return Err(Error::Device("native entry unconfirmed; light state unknown; no retry".into()));
            }
            let acked=Instant::now();
            let minimum=acked+Duration::from_millis(if short {500} else {1250});
            let due=acked+Duration::from_millis(u64::from(hold_ms));
            // Abort suppresses the dark accent, then uses one known static
            // return after the established safety floor. No restart/native restore.
            tokio::select! { biased;
                _=ticket.wait_cancelled()=>{ sleep_until(minimum).await; }
                _=sleep_until(due)=>{}
            }
            let timely=Instant::now()<=due+Duration::from_millis(120);
            let requested=timely && ticket.claim_reveal();
            let final_color=if requested {color} else {ideal::CueReturn::Base};
            marks.push(("hold_end",start.elapsed()));
            let result=if short {
                timeout(NATIVE_RETURN_LIMIT,link.audition_short_finish(final_color,start,&mut marks)).await
            } else {
                timeout(NATIVE_RETURN_LIMIT,link.audition_finish(final_color,start,&mut marks)).await
            };
            if !matches!(result,Ok(Ok(()))) {
                retire(&mut slot).await;
                return Err(Error::Device("audition return unconfirmed; light state unknown; no retry".into()));
            }
            Ok(NativeAuditionReceipt {
                outcome:if requested {"dark_fill_acknowledged"} else {"cancelled_static_acknowledged"},
                leds:LEDS,brightness:3,style:1,requested_rgb:color.hex(),actual_rgb:final_color.hex(),
                hold_ms,native_ack:"SGLS",enter_ack:false,fill_ack:"DOOD",
                marks:marks.into_iter().map(|(step,age)|DeferredProbeMark {step,ms:(age.as_secs_f64()*1_000_000.).round()/1000.}).collect()
            })
        }).await.map_err(|_|Error::Device("audition task failed".into()))?
    }

    pub async fn native_return_probe(self: &Arc<Self>, style: u8) -> Result<NativeReturnReceipt> {
        if !matches!(style, 1 | 7) {
            return Err(Error::Invalid("choose native style 1 or 7".into()));
        }
        let ticket = self.deferred.claim()?;
        let _cancel = CancelOnDrop(ticket.clone());
        let this = self.clone();
        tokio::spawn(async move {
            let _release = Release(&this.deferred, ticket.clone());
            let conflict = || Error::ProbeConflict("native return unavailable or controller busy".into());
            let _scan = this.found.try_lock().map_err(|_| conflict())?;
            let mut slot = this.light.try_lock().map_err(|_| conflict())?;
            let link = slot.as_mut().ok_or(Error::NotConnected)?;
            if !link.native_return_ready(style) || !ticket.claim_reveal() { return Err(conflict()); }
            // Finish only this explicitly started static return if HTTP is
            // lost; bounded, no retry and no native resurrection.
            let start = Instant::now();
            let mut marks = Vec::new();
            if !matches!(timeout(NATIVE_RETURN_LIMIT,
                    link.native_return_probe(style, start, &mut marks)).await, Ok(Ok(()))) {
                retire(&mut slot).await;
                return Err(Error::Device("native return unconfirmed; original link retired; light state unknown".into()));
            }
            Ok(NativeReturnReceipt {
                outcome: "fill_acknowledged", style, leds: LEDS, rgb: "#010201", brightness: 3,
                enter_ack: false, fill_ack: "DOOD",
                marks: marks.into_iter().map(|(step, age)| DeferredProbeMark {
                    step, ms: (age.as_secs_f64() * 1_000_000.).round() / 1000.,
                }).collect(),
            })
        }).await.map_err(|_| Error::Device("native return task failed".into()))?
    }

    pub async fn diy_pattern_probe(self: &Arc<Self>, groups: u8) -> Result<DeferredProbeReceipt> {
        if !matches!(groups, 3 | 6 | 12) {
            return Err(Error::Invalid("choose 3, 6 or 12 static groups".into()));
        }
        let before = StaticDrawing::groups(2, 1).map_err(|x| Error::Invalid(x.into()))?;
        let after = StaticDrawing::groups(groups, 0).map_err(|x| Error::Invalid(x.into()))?;
        let ticket = self.deferred.claim()?;
        let _cancel = CancelOnDrop(ticket.clone());
        let this = self.clone();
        tokio::spawn(async move {
            let _release = Release(&this.deferred, ticket.clone());
            let mut r = this
                .perform_deferred_probe(ticket, Some((before, after)))
                .await?;
            r.runs = groups;
            Ok(r)
        })
        .await
        .map_err(|_| Error::Device("pattern probe failed".into()))?
    }

    async fn perform_deferred_probe(
        &self,
        ticket: Arc<Ticket>,
        pattern: Option<(StaticDrawing, StaticDrawing)>,
    ) -> Result<DeferredProbeReceipt> {
        if ticket.is_cancelled() {
            return Ok(DeferredProbeReceipt::new("cancelled", Vec::new(), false));
        }
        // A scan or an in-flight ordinary command is not an idle test slot.
        // Keep the link reservation for the whole 2 s phase; abort itself
        // never waits for either mutex, and regular commands get Conflict.
        let conflict =
            || Error::ProbeConflict("another controller operation is still active".into());
        let _scan_guard = self.found.try_lock().map_err(|_| conflict())?;
        let mut slot = self.light.try_lock().map_err(|_| conflict())?;
        let link = slot.as_mut().ok_or(Error::NotConnected)?;
        if !pattern.as_ref().map_or_else(
            || link.diy_deferred_ready(),
            |(before, _)| link.bounded_ready(before),
        ) {
            return Err(Error::ProbeConflict(
                "first show an acknowledged standard bulk drawing on this connection".into(),
            ));
        }
        let start = Instant::now();
        let mut marks = Vec::with_capacity(12);
        let drawing = sample();
        let loading = async {
            if let Some((before, after)) = &pattern {
                link.bounded_stage(before, after, start, &mut marks).await
            } else {
                link.diy_deferred_stage(&drawing, start, &mut marks).await
            }
        };
        match timeout(STAGE_LIMIT, loading).await {
            Ok(Ok(())) => {}
            Ok(Err(_)) => {
                return Ok(abort_stage(
                    &mut slot,
                    false,
                    start,
                    marks,
                    if ticket.is_cancelled() {
                        "cancelled"
                    } else {
                        "stage_failed"
                    },
                )
                .await);
            }
            Err(_) => {
                retire(&mut slot).await;
                return Ok(DeferredProbeReceipt::new("stage_timeout", marks, true));
            }
        }
        let at = Instant::now() + HOLD;
        marks.push(("reveal_due", at.duration_since(start)));
        tokio::select! {
            biased;
            _ = ticket.wait_cancelled() => {}
            _ = sleep_until(at) => {}
        }
        if !ticket.claim_reveal() {
            return Ok(abort_stage(&mut slot, true, start, marks, "cancelled").await);
        }
        marks.push(("reveal_write_start", start.elapsed()));
        let link = slot.as_mut().ok_or(Error::NotConnected)?;
        if !matches!(
            timeout(WRITE_LIMIT, link.diy_deferred_reveal()).await,
            Ok(Ok(()))
        ) {
            retire(&mut slot).await;
            return Ok(DeferredProbeReceipt::new("reveal_unknown", marks, true));
        }
        marks.push(("reveal_write_done", start.elapsed()));
        Ok(DeferredProbeReceipt::new("reveal_written", marks, false))
    }
}

// Real two-phase transport is inert unless its additional private API is
// explicitly registered by an integrator. No music planner calls it yet.
const TIMED_STAGE: Duration = Duration::from_millis(280);
const TIMED_WRITE: Duration = Duration::from_millis(60);

impl<R: Radio> Controller<R> {
    pub async fn timed_prepare(
        self: &Arc<Self>,
        id: u64,
        deadline_ms: u16,
        before: StaticDrawing,
        after: StaticDrawing,
    ) -> Result<PreparedReceipt> {
        if id == 0
            || !(360..=700).contains(&deadline_ms)
            || before.brightness() != after.brightness()
            || before == after
        {
            return Err(Error::Invalid("invalid bounded timed drawing".into()));
        }
        let (result, _) = watch::channel(None);
        let t = Timed {
            id,
            deadline: Instant::now() + Duration::from_millis(u64::from(deadline_ms)),
            ready: AtomicBool::new(false),
            commit: Notify::new(),
            result,
        };
        let ticket = self.deferred.claim_ticket(Arc::new(Ticket {
            timed: Some(t),
            ..Default::default()
        }))?;
        let mut cancel = CancelUntilReady(Some(ticket.clone()));
        let (tx, rx) = oneshot::channel();
        let this = self.clone();
        tokio::spawn(async move {
            let _release = Release(&this.deferred, ticket.clone());
            let mut response = Some(tx);
            let outcome = this
                .run_timed(ticket.clone(), before, after, &mut response)
                .await;
            if let Some(sender) = response {
                let _ = sender.send(Err(Error::ProbeConflict(
                    "timed drawing did not stage before its deadline".into(),
                )));
            }
            if let Some(timed) = ticket.timed.as_ref() {
                let r = outcome.unwrap_or_else(|_| {
                    DeferredProbeReceipt::new("stage_failed", Vec::new(), false)
                });
                timed.result.send_replace(Some(r));
            }
        });
        let r = rx
            .await
            .map_err(|_| Error::Device("timed prepare task ended".into()))??;
        // The worker retains a bounded lease but cannot show on its own;
        // losing the response merely causes expiry and discard.
        cancel.0.take();
        Ok(r)
    }

    pub async fn timed_reveal(&self, id: u64) -> Result<DeferredProbeReceipt> {
        let ticket = self.deferred.timed(id)?;
        let t = ticket
            .timed
            .as_ref()
            .ok_or_else(|| Error::ProbeConflict("not a timed drawing".into()))?;
        if !t.ready.load(Ordering::Acquire) || Instant::now() + TIMED_WRITE > t.deadline {
            ticket.abort();
            return Err(Error::ProbeConflict(
                "staging is not ready or reveal deadline elapsed".into(),
            ));
        }
        let mut result = t.result.subscribe();
        if !ticket.claim_reveal() {
            return Err(Error::ProbeConflict(
                "timed drawing already cancelled or resolved".into(),
            ));
        }
        t.commit.notify_one();
        loop {
            if let Some(r) = result.borrow_and_update().as_ref() {
                return Ok(r.clone());
            }
            result
                .changed()
                .await
                .map_err(|_| Error::Device("timed drawing outcome unavailable".into()))?;
        }
    }

    pub fn timed_abort(&self, id: u64) -> Result<&'static str> {
        Ok(self.deferred.timed(id)?.abort())
    }

    async fn run_timed(
        &self,
        ticket: Arc<Ticket>,
        before: StaticDrawing,
        after: StaticDrawing,
        ready: &mut Option<oneshot::Sender<Result<PreparedReceipt>>>,
    ) -> Result<DeferredProbeReceipt> {
        let t = ticket.timed.as_ref().expect("reserved timed transaction");
        let conflict = || Error::ProbeConflict("controller busy".into());
        let _scan = self.found.try_lock().map_err(|_| conflict())?;
        let mut slot = self.light.try_lock().map_err(|_| conflict())?;
        let link = slot.as_mut().ok_or(Error::NotConnected)?;
        if ticket.is_cancelled()
            || !link.bounded_ready(&before)
            || Instant::now() + TIMED_STAGE + TIMED_WRITE > t.deadline
        {
            return Err(conflict());
        }
        let start = Instant::now();
        let mut marks = Vec::new();
        let outcome = timeout(
            TIMED_STAGE,
            link.bounded_stage(&before, &after, start, &mut marks),
        )
        .await;
        let mut r = match outcome {
            Err(_) => {
                retire(&mut slot).await;
                DeferredProbeReceipt::new("stage_timeout", marks, true)
            }
            Ok(Err(_)) => abort_stage(&mut slot, false, start, marks, "stage_failed").await,
            Ok(Ok(())) => {
                if ticket.is_cancelled() || Instant::now() + TIMED_WRITE > t.deadline {
                    abort_stage(&mut slot, true, start, marks, "cancelled").await
                } else {
                    t.ready.store(true, Ordering::Release);
                    let response = PreparedReceipt {
                        id: t.id,
                        stage_confirmed: true,
                        remaining_ms: t
                            .deadline
                            .saturating_duration_since(Instant::now())
                            .as_millis() as u64,
                        marks: DeferredProbeReceipt::new("ready", marks.clone(), false).marks,
                    };
                    let sent = ready.take().is_some_and(|tx| tx.send(Ok(response)).is_ok());
                    if !sent {
                        ticket.abort();
                    }
                    let expire = t.deadline - TIMED_WRITE;
                    tokio::select! {
                        biased;
                        _=ticket.wait_cancelled()=>{}
                        _=sleep_until(expire)=>{}
                        _=t.commit.notified()=>{}
                    }
                    if ticket.phase.load(Ordering::Acquire) != REVEAL
                        || Instant::now() + TIMED_WRITE > t.deadline
                    {
                        ticket.abort();
                        abort_stage(&mut slot, true, start, marks, "expired_or_cancelled").await
                    } else {
                        marks.push(("reveal_write_start", start.elapsed()));
                        let good = match slot.as_mut() {
                            Some(link) => matches!(
                                timeout(
                                    t.deadline.saturating_duration_since(Instant::now()),
                                    link.diy_deferred_reveal()
                                )
                                .await,
                                Ok(Ok(()))
                            ),
                            None => false,
                        };
                        if good {
                            marks.push(("reveal_write_done", start.elapsed()));
                            DeferredProbeReceipt::new("reveal_written", marks, false)
                        } else {
                            retire(&mut slot).await;
                            DeferredProbeReceipt::new("reveal_unknown", marks, true)
                        }
                    }
                }
            }
        };
        r.hold_ms = 0;
        r.runs = after.count();
        Ok(r)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::LightInfo;

    type Log = Arc<StdMutex<Vec<&'static str>>>;
    #[derive(Clone, Copy)]
    enum Mode {
        Fine,
        StageFails,
        StageStalls,
        RevealFails,
    }
    struct RadioImpl {
        log: Log,
        mode: Mode,
    }
    struct LinkImpl {
        log: Log,
        mode: Mode,
        ready: bool,
        native: Option<(u8, Instant)>,
    }
    impl Radio for RadioImpl {
        type Found = &'static str;
        type Link = LinkImpl;
        fn name<'a>(x: &'a &'static str) -> &'a str {
            x
        }
        async fn scan(&self, _: Duration) -> anyhow::Result<Vec<Self::Found>> {
            Ok(vec!["fixture"])
        }
        async fn connect(&self, _: Self::Found) -> anyhow::Result<LinkImpl> {
            Ok(LinkImpl {
                log: self.log.clone(),
                mode: self.mode,
                ready: false,
                native: None,
            })
        }
    }
    impl Link for LinkImpl {
        fn name(&self) -> &str {
            "fixture"
        }
        async fn send(&mut self, p: &ideal::Packet) -> anyhow::Result<Option<String>> {
            self.native = None;
            if self.ready {
                if let Some(style) = ideal::native_return_probe_style(p) {
                    self.ready = false;
                    self.native = Some((style, Instant::now()));
                    self.log.lock().unwrap().push("native_ack");
                    return Ok(Some("SGLS".into()));
                }
            }
            self.log.lock().unwrap().push("unexpected_command");
            Ok(Some("fixture".into()))
        }
        async fn send_unacked(&mut self, _: &ideal::Packet) -> anyhow::Result<()> {
            Ok(())
        }
        async fn send_scene(&mut self, _: &ideal::Packet, _: &[u8]) -> anyhow::Result<bool> {
            Ok(true)
        }
        async fn send_diy_upload(&mut self, _: &ideal::DiyUpload) -> anyhow::Result<bool> {
            self.ready = true;
            self.native = None;
            self.log.lock().unwrap().push("ordinary_baseline");
            Ok(true)
        }
        fn bounded_ready(&self, _: &StaticDrawing) -> bool {
            self.ready
        }
        async fn bounded_stage<'a>(
            &'a mut self,
            _: &'a StaticDrawing,
            _: &'a StaticDrawing,
            at: Instant,
            m: &'a mut DeferredMarks,
        ) -> anyhow::Result<()> {
            self.ready = false;
            self.log.lock().unwrap().push("bounded_stage");
            m.push(("close_ack", at.elapsed()));
            Ok(())
        }
        fn music_accent_ready(&self,_before:&glowmote_core::static_drawing::AccentBefore)->bool {self.ready}
        async fn music_accent_start<'a>(&'a mut self,_before:&'a glowmote_core::static_drawing::AccentBefore,at:Instant,m:&'a mut DeferredMarks)->anyhow::Result<()> {
            assert!(self.ready);self.ready=false;self.native=Some((1,Instant::now()));
            self.log.lock().unwrap().push("music_native");m.push(("native_ack",at.elapsed()));Ok(())
        }
        async fn music_accent_den<'a>(&'a mut self,at:Instant,m:&'a mut DeferredMarks)->anyhow::Result<()> {
            assert!(self.native.take().is_some());self.log.lock().unwrap().push("music_den");
            m.push(("enter_write_done",at.elapsed()));Ok(())
        }
        async fn music_accent_fill<'a>(&'a mut self,color:ideal::CueReturn,_deadline:Option<Instant>,at:Instant,m:&'a mut DeferredMarks)->anyhow::Result<()> {
            self.log.lock().unwrap().push(if color==ideal::CueReturn::Base {"music_base"}else{"music_dark"});
            m.push(("fill_ack",at.elapsed()));Ok(())
        }
        fn audition_ready(&self)->bool { self.ready }
        async fn audition_start<'a>(&'a mut self,at:Instant,m:&'a mut DeferredMarks)->anyhow::Result<()> {
            assert!(self.ready);self.ready=false;
            self.log.lock().unwrap().push("audition_native_once");
            if matches!(self.mode,Mode::StageFails) { anyhow::bail!("mock native entry failed") }
            self.native=Some((1,Instant::now()));
            m.push(("native_request_start",at.elapsed()));m.push(("native_ack",at.elapsed()));
            Ok(())
        }
        async fn audition_finish<'a>(&'a mut self,color:ideal::CueReturn,at:Instant,m:&'a mut DeferredMarks)->anyhow::Result<()> {
            assert!(self.native_return_ready(1));self.native=None;
            self.log.lock().unwrap().push(if color==ideal::CueReturn::Base {"audition_base_once"} else {"audition_dark_once"});
            for step in ["enter_request_start","enter_write_done","fill_request_start","fill_ack"] {
                m.push((step,at.elapsed()));
            }
            Ok(())
        }
        async fn audition_short_finish<'a>(&'a mut self,color:ideal::CueReturn,at:Instant,m:&'a mut DeferredMarks)->anyhow::Result<()> {
            assert!(self.native.is_some_and(|(s,t)|s==1 && t.elapsed()>=Duration::from_millis(500)));
            self.native=None;
            self.log.lock().unwrap().push(if color==ideal::CueReturn::Base {"audition_short_base_once"} else {"audition_short_dark_once"});
            for step in ["enter_request_start","enter_write_done","fill_request_start","fill_ack"] {m.push((step,at.elapsed()));}
            Ok(())
        }
        fn native_return_ready(&self, style: u8) -> bool {
            self.native.is_some_and(|(s, at)| s == style
                && at.elapsed() >= Duration::from_millis(1250)
                && at.elapsed() <= Duration::from_secs(120))
        }
        async fn native_return_probe<'a>(&'a mut self, style: u8, at: Instant,
            m: &'a mut DeferredMarks) -> anyhow::Result<()> {
            assert!(self.native_return_ready(style));
            self.native = None;
            self.log.lock().unwrap().push("return_once");
            if matches!(self.mode, Mode::StageFails) { anyhow::bail!("mock return failed") }
            for step in ["enter_request_start", "enter_write_done", "fill_request_start", "fill_ack"] {
                m.push((step, at.elapsed()));
            }
            Ok(())
        }
        fn diy_deferred_ready(&self) -> bool {
            self.ready
        }
        async fn diy_deferred_stage<'a>(
            &'a mut self,
            s: &'a ideal::DiyUpload,
            at: Instant,
            m: &'a mut DeferredMarks,
        ) -> anyhow::Result<()> {
            assert_eq!(s, &sample());
            self.ready = false;
            self.log.lock().unwrap().push("stage");
            if matches!(self.mode, Mode::StageStalls) {
                return std::future::pending::<anyhow::Result<()>>().await;
            }
            if matches!(self.mode, Mode::StageFails) {
                anyhow::bail!("mock stage rejected")
            }
            m.push(("close_ack", at.elapsed()));
            Ok(())
        }
        async fn diy_deferred_reveal(&mut self) -> anyhow::Result<()> {
            self.log.lock().unwrap().push("reveal_write");
            if matches!(self.mode, Mode::RevealFails) {
                anyhow::bail!("mock reveal result unknown")
            }
            Ok(())
        }
        async fn diy_deferred_discard<'a>(
            &'a mut self,
            closed: bool,
            _: Instant,
            _: &'a mut DeferredMarks,
        ) -> anyhow::Result<()> {
            self.log.lock().unwrap().push(if closed {
                "discard_closed"
            } else {
                "close_and_discard"
            });
            Ok(())
        }
        async fn send_rhythm(&mut self, _: &ideal::Packet) -> anyhow::Result<()> {
            Ok(())
        }
        async fn disconnect(self) -> anyhow::Result<()> {
            self.log.lock().unwrap().push("disconnect");
            Ok(())
        }
        async fn info(&mut self) -> anyhow::Result<LightInfo> {
            Ok(LightInfo {
                name: "fixture".into(),
                model: None,
                firmware: [None, None],
            })
        }
    }

    async fn control(mode: Mode, baseline: bool) -> (Arc<Controller<RadioImpl>>, Log) {
        let log = Log::default();
        let c = Arc::new(Controller::with_radio(
            RadioImpl {
                log: log.clone(),
                mode,
            },
            Duration::ZERO,
        ));
        c.scan_lights().await.unwrap();
        c.connect("fixture").await.unwrap();
        if baseline {
            c.diy_upload(&vec!["010102".into(); 200]).await.unwrap();
        }
        (c, log)
    }

    async fn wait_stage(log: &Log) {
        for _ in 0..32 {
            if log.lock().unwrap().contains(&"stage") {
                return;
            }
            tokio::task::yield_now().await;
        }
        panic!("virtual stage was not reached");
    }

    #[tokio::test(start_paused = true)]
    async fn one_reserved_and_only_writes_reveal_after_hold() {
        let (c, log) = control(Mode::Fine, true).await;
        let other = c.clone();
        let j = tokio::spawn(async move { other.diy_deferred_probe().await });
        wait_stage(&log).await;
        assert!(matches!(
            c.diy_fill(200, "010102", 3).await,
            Err(Error::ProbeConflict(_))
        ));
        assert!(matches!(
            c.diy_deferred_probe().await,
            Err(Error::ProbeConflict(_))
        ));
        tokio::time::advance(HOLD - Duration::from_millis(150)).await;
        assert!(!log.lock().unwrap().contains(&"reveal_write"));
        tokio::time::advance(Duration::from_millis(150)).await;
        let report = j.await.unwrap().unwrap();
        assert_eq!(report.outcome, "reveal_written");
        assert!(!report.reveal_ack);
        assert!(report.marks.last().unwrap().ms >= 2000.);
        assert_eq!(
            log.lock().unwrap().as_slice(),
            ["ordinary_baseline", "stage", "reveal_write"]
        );
    }
    fn music_before()->glowmote_core::static_drawing::AccentBefore {
        glowmote_core::static_drawing::AccentBefore::new(&[(100,[2,1,3]),(100,[2,3,1])]).unwrap()
    }
    #[tokio::test(start_paused=true)]
    async fn music_requires_separate_den_and_dark_commits() {
        let (c,log)=control(Mode::Fine,true).await;
        let r=c.music_accent_begin(9,music_before(),0,750).await.unwrap();
        assert!(r.native_ack);
        assert!(c.music_accent_fire(9).await.is_err());
        assert!(c.music_accent_den(9).await.is_err());
        tokio::time::sleep(Duration::from_millis(675)).await;
        assert_eq!(c.music_accent_den(9).await.unwrap(),"den_written");
        assert_eq!(log.lock().unwrap().as_slice(),["ordinary_baseline","music_native","music_den"]);
        tokio::time::sleep(Duration::from_millis(75)).await;
        let r=c.music_accent_fire(9).await.unwrap();
        assert_eq!(r.outcome,"dark_ack");assert_eq!(r.rgb,"#000001");
        assert_eq!(log.lock().unwrap().as_slice(),["ordinary_baseline","music_native","music_den","music_dark"]);
    }
    #[tokio::test(start_paused=true)]
    async fn music_missing_fire_is_static_not_dark() {
        let (c,log)=control(Mode::Fine,true).await;
        c.music_accent_begin(10,music_before(),0,750).await.unwrap();
        tokio::time::sleep(Duration::from_millis(675)).await;
        c.music_accent_den(10).await.unwrap();
        // Missing final revalidation / pause.
        c.abort_deferred_probe();
        for _ in 0..32{if !c.deferred.active(){break;}tokio::task::yield_now().await;}
        assert_eq!(log.lock().unwrap().as_slice(),["ordinary_baseline","music_native","music_den","music_base"]);
        assert!(c.music_accent_fire(10).await.is_err());
    }
    #[tokio::test(start_paused=true)]
    async fn short_calibration_is_one_fixed_test_and_not_old_shortcut() {
        let (c,log)=control(Mode::Fine,true).await;
        assert!(c.accent_audition(0,500).await.is_err());
        let r=c.accent_short_audition(0).await.unwrap();
        assert_eq!(r.hold_ms,500);
        assert_eq!(r.actual_rgb,"#000001");
        assert!(c.accent_short_audition(0).await.is_err());
        assert_eq!(log.lock().unwrap().as_slice(),["ordinary_baseline","audition_native_once","audition_short_dark_once"]);
    }

    #[tokio::test(start_paused=true)]
    async fn audition_one_shot_cooldown_and_dark_code() {
        let (c,log)=control(Mode::Fine,true).await;
        assert!(c.accent_audition(2,1250).await.is_err());
        assert!(c.accent_audition(0,586).await.is_err());
        let r=c.accent_audition(0,1250).await.unwrap();
        assert_eq!(r.actual_rgb,"#000001");
        assert_eq!(r.requested_rgb,"#000001");
        assert_eq!(r.outcome,"dark_fill_acknowledged");
        assert!(c.accent_audition(0,1250).await.is_err());
        assert_eq!(log.lock().unwrap().as_slice(),["ordinary_baseline","audition_native_once","audition_dark_once"]);
    }

    #[tokio::test(start_paused=true)]
    async fn audition_abort_after_entry_returns_known_static_without_dark() {
        let (c,log)=control(Mode::Fine,true).await;
        let other=c.clone();
        let j=tokio::spawn(async move {other.accent_audition(1,1250).await});
        for _ in 0..32 {
            if log.lock().unwrap().contains(&"audition_native_once") {break;}
            tokio::task::yield_now().await;
        }
        assert_eq!(c.abort_deferred_probe(),"abort_requested");
        let r=j.await.unwrap().unwrap();
        assert_eq!(r.outcome,"cancelled_static_acknowledged");
        assert_eq!(r.actual_rgb,"#010201");
        assert_eq!(log.lock().unwrap().as_slice(),["ordinary_baseline","audition_native_once","audition_base_once"]);
    }

    #[tokio::test(start_paused=true)]
    async fn audition_missing_native_ack_never_sends_dark() {
        let (c,log)=control(Mode::StageFails,true).await;
        assert!(c.accent_audition(0,1250).await.is_err());
        assert_eq!(log.lock().unwrap().as_slice(),["ordinary_baseline","audition_native_once","disconnect"]);
    }

    #[tokio::test(start_paused = true)]
    async fn native_return_same_style_once_and_retirement_on_failure() {
        for mode in [Mode::Fine, Mode::StageFails] {
            let (c, log) = control(mode, true).await;
            assert!(c.native_return_probe(1).await.is_err());
            c.effect(1, "866400", "860064", 5, 3, false).await.unwrap();
            assert!(c.native_return_probe(1).await.is_err());
            tokio::time::sleep(Duration::from_millis(1250)).await;
            assert!(c.native_return_probe(7).await.is_err());
            let result = c.native_return_probe(1).await;
            if matches!(mode, Mode::Fine) {
                let receipt = result.unwrap();
                assert_eq!(receipt.fill_ack, "DOOD");
                assert!(!receipt.enter_ack);
                assert!(c.native_return_probe(1).await.is_err());
                assert_eq!(log.lock().unwrap().as_slice(),
                    ["ordinary_baseline", "native_ack", "return_once"]);
            } else {
                assert!(result.is_err());
                assert!(c.native_return_probe(1).await.is_err());
                assert_eq!(log.lock().unwrap().as_slice(),
                    ["ordinary_baseline", "native_ack", "return_once", "disconnect"]);
            }
        }
    }

    #[tokio::test(start_paused = true)]
    async fn abort_and_disconnect_cannot_show_a_still_pending_picture() {
        let (c, log) = control(Mode::Fine, true).await;
        let other = c.clone();
        let j = tokio::spawn(async move { other.diy_deferred_probe().await });
        wait_stage(&log).await;
        c.disconnect().await.unwrap(); // independent signal, then link teardown
        assert_eq!(j.await.unwrap().unwrap().outcome, "cancelled");
        assert_eq!(
            log.lock().unwrap().as_slice(),
            ["ordinary_baseline", "stage", "discard_closed", "disconnect"]
        );
        assert_eq!(c.abort_deferred_probe(), "no_active_probe");
    }
    #[tokio::test(start_paused = true)]
    async fn lost_http_waiter_cancels_without_orphaning_pending_upload() {
        let (c, log) = control(Mode::Fine, true).await;
        let other = c.clone();
        let j = tokio::spawn(async move { other.diy_deferred_probe().await });
        wait_stage(&log).await;
        j.abort();
        let _ = j.await;
        for _ in 0..32 {
            if !c.deferred.active() {
                break;
            }
            tokio::task::yield_now().await;
        }
        assert!(!c.deferred.active());
        assert_eq!(
            log.lock().unwrap().as_slice(),
            ["ordinary_baseline", "stage", "discard_closed"]
        );
    }
    #[tokio::test(start_paused = true)]
    async fn requires_a_known_clean_ordinary_bulk_on_the_same_link() {
        let (c, log) = control(Mode::Fine, false).await;
        assert!(matches!(
            c.diy_deferred_probe().await,
            Err(Error::ProbeConflict(_))
        ));
        assert!(log.lock().unwrap().is_empty());
    }
    #[tokio::test(start_paused = true)]
    async fn stage_missing_ack_discards_and_hard_timeout_retires() {
        let (a, log) = control(Mode::StageFails, true).await;
        assert_eq!(
            a.diy_deferred_probe().await.unwrap().outcome,
            "stage_failed"
        );
        assert_eq!(
            log.lock().unwrap().as_slice(),
            ["ordinary_baseline", "stage", "close_and_discard"]
        );
        let (b, log) = control(Mode::StageStalls, true).await;
        let permit = b.diy_deferred_probe().await.unwrap();
        assert_eq!(permit.outcome, "stage_timeout");
        assert!(permit.connection_retired);
        assert_eq!(
            log.lock().unwrap().as_slice(),
            ["ordinary_baseline", "stage", "disconnect"]
        );
    }
    #[tokio::test(start_paused = true)]
    async fn reveal_failure_is_unknown_not_an_ack_or_retry() {
        let (a, log) = control(Mode::RevealFails, true).await;
        let r = a.diy_deferred_probe().await.unwrap();
        assert_eq!(r.outcome, "reveal_unknown");
        assert!(!r.reveal_ack && r.connection_retired);
        assert_eq!(
            log.lock().unwrap().as_slice(),
            ["ordinary_baseline", "stage", "reveal_write", "disconnect"]
        );
    }
    #[tokio::test(start_paused = true)]
    async fn timed_is_explicit_and_old_tickets_do_not_reveal_new_jobs() {
        let (c, log) = control(Mode::Fine, true).await;
        let before = StaticDrawing::groups(2, 1).unwrap();
        let after = StaticDrawing::groups(6, 0).unwrap();
        let r = c
            .timed_prepare(1, 500, before.clone(), after.clone())
            .await
            .unwrap();
        assert!(r.stage_confirmed && r.remaining_ms <= 500);
        assert!(!log.lock().unwrap().contains(&"reveal_write"));
        assert!(c.timed_reveal(2).await.is_err());
        tokio::time::advance(Duration::from_millis(150)).await;
        assert_eq!(c.timed_reveal(1).await.unwrap().outcome, "reveal_written");
        assert_eq!(
            log.lock().unwrap().as_slice(),
            ["ordinary_baseline", "bounded_stage", "reveal_write"]
        );
        c.diy_upload(&vec!["010102".into(); 200]).await.unwrap();
        assert!(
            c.timed_prepare(1, 500, before.clone(), after.clone())
                .await
                .is_err()
        );
        c.timed_prepare(2, 500, before, after).await.unwrap();
        assert!(c.timed_abort(1).is_err());
        c.timed_abort(2).unwrap();
        for _ in 0..32 {
            if !c.deferred.active() {
                break;
            }
            tokio::task::yield_now().await;
        }
        assert!(!c.deferred.active());
        assert_eq!(
            log.lock()
                .unwrap()
                .iter()
                .filter(|&&v| v == "reveal_write")
                .count(),
            1
        );
    }
    #[tokio::test(start_paused = true)]
    async fn timed_expiry_cannot_auto_show() {
        let (c, log) = control(Mode::Fine, true).await;
        c.timed_prepare(
            1,
            360,
            StaticDrawing::groups(2, 1).unwrap(),
            StaticDrawing::groups(3, 0).unwrap(),
        )
        .await
        .unwrap();
        tokio::time::advance(Duration::from_millis(500)).await;
        for _ in 0..32 {
            if !c.deferred.active() {
                break;
            }
            tokio::task::yield_now().await;
        }
        assert!(!c.deferred.active());
        assert!(c.timed_reveal(1).await.is_err());
        assert_eq!(
            log.lock().unwrap().as_slice(),
            ["ordinary_baseline", "bounded_stage", "discard_closed"]
        );
    }
    #[tokio::test(start_paused = true)]
    async fn variable_manual_probe_still_has_two_second_hold() {
        let (c, log) = control(Mode::Fine, true).await;
        let r = c.diy_pattern_probe(12).await.unwrap();
        assert_eq!(r.runs, 12);
        assert!(r.marks.last().unwrap().ms >= 2000.);
        assert!(!r.reveal_ack);
        assert!(log.lock().unwrap().contains(&"bounded_stage"));
    }
}
