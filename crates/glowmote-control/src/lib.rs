//! One shared light connection behind the command set the desktop app and the proxy expose.

use std::future::Future;
use std::time::Duration;

use glowmote_core::{Rgb, ideal};
use tokio::sync::{Mutex, MutexGuard};

mod deferred;
pub use deferred::{DeferredMarks, DeferredProbeReceipt, NativeReturnReceipt, NativeAuditionReceipt, PreparedReceipt, MusicAccentReady, MusicAccentReceipt};
use glowmote_core::static_drawing::StaticDrawing;

#[cfg(feature = "ble")]
mod ble;
#[cfg(feature = "ble")]
pub use ble::Ble;

#[derive(Debug, thiserror::Error)]
pub enum Error {
    #[error("{0}")]
    Invalid(String),
    #[error("not connected")]
    NotConnected,
    #[error("{0}")]
    ProbeConflict(String),
    #[error("{0} not found; scan again")]
    NotFound(String),
    #[error("{0}")]
    Device(String),
}

impl From<anyhow::Error> for Error {
    fn from(e: anyhow::Error) -> Self {
        Self::Device(format!("{e:#}"))
    }
}

impl From<Error> for String {
    fn from(e: Error) -> Self {
        e.to_string()
    }
}

pub type Result<T> = std::result::Result<T, Error>;

#[derive(Clone,Debug,serde::Serialize,PartialEq,Eq)]
pub struct TransportReceipt {
    pub device:String, pub link:String, pub generation:u64, pub before:u64, pub after:u64,
}
fn transport_receipt(before:Option<(String,String,u64,u64)>,after:Option<(String,String,u64,u64)>)->Option<TransportReceipt>{
    let (dev,link,g,a)=before?;let (dev2,link2,g2,b)=after?;
    if dev!=dev2||link!=link2||g!=g2||b<=a{return None;}
    Some(TransportReceipt{device:dev,link,generation:g,before:a,after:b})
}

/// Finds and opens lights. The `ble` feature provides `Ble` for desktop and Android; tests
/// and other targets supply their own.
pub trait Radio: Send + Sync + 'static {
    type Found: Clone + Send;
    type Link: Link;

    fn name(found: &Self::Found) -> &str;
    fn scan(
        &self,
        duration: Duration,
    ) -> impl Future<Output = anyhow::Result<Vec<Self::Found>>> + Send;
    fn connect(
        &self,
        found: Self::Found,
    ) -> impl Future<Output = anyhow::Result<Self::Link>> + Send;
}

/// An open connection, as `glowmote_ble::Light` provides it.
pub trait Link: Send + 'static {
    // No proof on backends that cannot verify a physical connection.
    fn transport_stamp(&self) -> Option<(String,String,u64,u64)> { None }
    fn name(&self) -> &str;
    fn send(
        &mut self,
        plain: &ideal::Packet,
    ) -> impl Future<Output = anyhow::Result<Option<String>>> + Send;
    fn send_unacked(
        &mut self,
        plain: &ideal::Packet,
    ) -> impl Future<Output = anyhow::Result<()>> + Send;
    fn send_scene(
        &mut self,
        header: &ideal::Packet,
        frame: &[u8],
    ) -> impl Future<Output = anyhow::Result<bool>> + Send;
    fn send_diy_upload(
        &mut self,
        upload: &ideal::DiyUpload,
    ) -> impl Future<Output = anyhow::Result<bool>> + Send;
    // Opt-in support. Existing Link backends that do not know the fixed
    // deferred protocol must fail closed and cannot send an experiment.
    fn bounded_ready(&self, _drawing: &StaticDrawing) -> bool {
        false
    }
    fn bounded_stage<'a>(
        &'a mut self,
        _before: &'a StaticDrawing,
        _after: &'a StaticDrawing,
        _at: tokio::time::Instant,
        _marks: &'a mut DeferredMarks,
    ) -> impl Future<Output = anyhow::Result<()>> + Send + 'a {
        async { Err(anyhow::anyhow!("bounded staging unsupported")) }
    }
    fn audition_ready(&self) -> bool { false }
    fn audition_start<'a>(&'a mut self, _at:tokio::time::Instant,
        _marks:&'a mut DeferredMarks)->impl Future<Output=anyhow::Result<()>>+Send+'a {
        async { Err(anyhow::anyhow!("audition unsupported")) }
    }
    fn audition_finish<'a>(&'a mut self, _color:ideal::CueReturn, _at:tokio::time::Instant,
        _marks:&'a mut DeferredMarks)->impl Future<Output=anyhow::Result<()>>+Send+'a {
        async { Err(anyhow::anyhow!("audition unsupported")) }
    }
    fn music_accent_ready(&self,_before:&glowmote_core::static_drawing::AccentBefore)->bool {false}
    fn music_accent_start<'a>(&'a mut self,_before:&'a glowmote_core::static_drawing::AccentBefore,_at:tokio::time::Instant,
      _marks:&'a mut DeferredMarks)->impl Future<Output=anyhow::Result<()>>+Send+'a {async {Err(anyhow::anyhow!("music accent unsupported"))}}
    fn music_accent_den<'a>(&'a mut self,_at:tokio::time::Instant,_marks:&'a mut DeferredMarks)->impl Future<Output=anyhow::Result<()>>+Send+'a {async {Err(anyhow::anyhow!("music accent unsupported"))}}
    fn music_accent_fill<'a>(&'a mut self,_color:ideal::CueReturn,_deadline:Option<tokio::time::Instant>,_at:tokio::time::Instant,
      _marks:&'a mut DeferredMarks)->impl Future<Output=anyhow::Result<()>>+Send+'a {async {Err(anyhow::anyhow!("music accent unsupported"))}}
    fn audition_short_finish<'a>(&'a mut self, _color:ideal::CueReturn, _at:tokio::time::Instant,
        _marks:&'a mut DeferredMarks)->impl Future<Output=anyhow::Result<()>>+Send+'a {
        async { Err(anyhow::anyhow!("short audition unsupported")) }
    }
    fn native_return_ready(&self, _style: u8) -> bool { false }
    fn native_return_probe<'a>(&'a mut self, _style: u8, _start: tokio::time::Instant,
        _marks: &'a mut DeferredMarks) -> impl Future<Output = anyhow::Result<()>> + Send + 'a {
        async { Err(anyhow::anyhow!("native return unsupported")) }
    }
    fn diy_deferred_ready(&self) -> bool {
        false
    }
    fn diy_deferred_stage<'a>(
        &'a mut self,
        _upload: &'a ideal::DiyUpload,
        _start: tokio::time::Instant,
        _marks: &'a mut DeferredMarks,
    ) -> impl Future<Output = anyhow::Result<()>> + Send + 'a {
        async { Err(anyhow::anyhow!("deferred drawing not supported")) }
    }
    fn diy_deferred_reveal(&mut self) -> impl Future<Output = anyhow::Result<()>> + Send {
        async { Err(anyhow::anyhow!("deferred drawing not supported")) }
    }
    fn diy_deferred_discard<'a>(
        &'a mut self,
        _closed: bool,
        _start: tokio::time::Instant,
        _marks: &'a mut DeferredMarks,
    ) -> impl Future<Output = anyhow::Result<()>> + Send + 'a {
        async { Err(anyhow::anyhow!("deferred drawing not supported")) }
    }
    fn send_rhythm(
        &mut self,
        plain: &ideal::Packet,
    ) -> impl Future<Output = anyhow::Result<()>> + Send;
    fn disconnect(self) -> impl Future<Output = anyhow::Result<()>> + Send;
    fn info(&mut self) -> impl Future<Output = anyhow::Result<LightInfo>> + Send;
}

/// A daily timer: `days` has bit 0 for Monday through bit 6 for Sunday, 0 for once.
#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Deserialize)]
pub struct TimerSetting {
    pub hour: u8,
    pub minute: u8,
    pub days: u8,
}

/// The local time to set on the light; `weekday` is 1 (Monday) to 7 (Sunday).
#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Deserialize)]
pub struct LocalTime {
    pub weekday: u8,
    pub hour: u8,
    pub minute: u8,
    pub second: u8,
}

/// The vendor app version the capture's `TIME` carried.
const APP_VERSION: [u8; 3] = [3, 1, 7];

/// What a light reports about itself: the model string and the two `VE` firmware versions.
#[derive(Debug, Clone, PartialEq, Eq, serde::Serialize)]
pub struct LightInfo {
    pub name: String,
    pub model: Option<String>,
    pub firmware: [Option<String>; 2],
}

/// Holds the last scan and at most one open light. Commands queue on the light's lock in
/// arrival order, so writes from concurrent callers never interleave.
#[cfg(feature = "ble")]
pub struct Controller<R: Radio = Ble> {
    radio: R,
    scan_time: Duration,
    found: Mutex<Vec<R::Found>>,
    light: Mutex<Option<R::Link>>,
    deferred: deferred::Registry,
}

/// Holds the last scan and at most one open light. Commands queue on the light's lock in
/// arrival order, so writes from concurrent callers never interleave.
#[cfg(not(feature = "ble"))]
pub struct Controller<R: Radio> {
    radio: R,
    scan_time: Duration,
    found: Mutex<Vec<R::Found>>,
    light: Mutex<Option<R::Link>>,
    deferred: deferred::Registry,
}

#[cfg(feature = "ble")]
impl Controller<Ble> {
    pub fn new(scan_time: Duration) -> Self {
        Self::with_radio(Ble, scan_time)
    }
}

impl<R: Radio> Controller<R> {
    pub fn with_radio(radio: R, scan_time: Duration) -> Self {
        Self {
            radio,
            scan_time,
            found: Mutex::default(),
            light: Mutex::default(),
            deferred: deferred::Registry::default(),
        }
    }

    /// The connected light's name.
    pub async fn status(&self) -> Option<String> {
        self.light
            .lock()
            .await
            .as_ref()
            .map(|l| l.name().to_owned())
    }

    /// Same-lock read-only identity accompanying the existing status API.
    pub async fn transport_status(&self)->(Option<String>,Option<String>){
        let slot=self.light.lock().await;
        match slot.as_ref(){
            Some(light)=>(Some(light.name().to_owned()),light.transport_stamp().map(|x|x.0)),
            None=>(None,None),
        }
    }

    pub async fn scan_lights(&self) -> Result<Vec<String>> {
        self.check_deferred_idle()?;
        let mut found = self.found.lock().await;
        self.check_deferred_idle()?;
        *found = self.radio.scan(self.scan_time).await?;
        Ok(found.iter().map(|f| R::name(f).to_owned()).collect())
    }

    /// Scans, then connects to the one light whose name starts with `wanted`, or the only light
    /// if `wanted` is `None`. Returns its name.
    pub async fn connect_matching(&self, wanted: Option<&str>) -> Result<String> {
        let names = self.scan_lights().await?;
        let matches: Vec<_> = names
            .into_iter()
            .filter(|n| wanted.is_none_or(|w| n.starts_with(w)))
            .collect();
        match &matches[..] {
            [] => Err(Error::NotFound(wanted.unwrap_or("a light").to_owned())),
            [name] => {
                self.connect(name).await?;
                Ok(name.clone())
            }
            _ => Err(Error::Invalid(format!(
                "several lights match: {}",
                matches.join(", ")
            ))),
        }
    }

    pub async fn connect(&self, name: &str) -> Result<()> {
        self.abort_deferred_probe();
        let target = self
            .found
            .lock()
            .await
            .iter()
            .find(|f| R::name(f) == name)
            .cloned()
            .ok_or_else(|| Error::NotFound(name.to_owned()))?;
        let mut slot = self.light.lock().await;
        if let Some(old) = slot.take() {
            old.disconnect().await?;
        }
        *slot = Some(self.radio.connect(target).await?);
        Ok(())
    }

    pub async fn disconnect(&self) -> Result<()> {
        self.abort_deferred_probe();
        if let Some(light) = self.light.lock().await.take() {
            light.disconnect().await?;
        }
        Ok(())
    }

    fn check_deferred_idle(&self) -> Result<()> {
        if self.deferred.active() {
            Err(Error::ProbeConflict(
                "manual drawing probe pending: abort or wait".into(),
            ))
        } else {
            Ok(())
        }
    }

    async fn command_slot(&self) -> Result<MutexGuard<'_, Option<R::Link>>> {
        self.check_deferred_idle()?;
        let slot = self.light.lock().await;
        self.check_deferred_idle()?;
        Ok(slot)
    }

    pub async fn info(&self) -> Result<LightInfo> {
        let mut slot = self.command_slot().await?;
        let light = slot.as_mut().ok_or(Error::NotConnected)?;
        Ok(light.info().await?)
    }

    pub async fn power(&self, on: bool) -> Result<String> {
        self.send(ideal::power(on)).await
    }

    pub async fn color(&self, rgb: &str, brightness: u8) -> Result<String> {
        self.send(ideal::solid_color(parse(rgb)?, brightness.min(100)))
            .await
    }

    pub async fn scene(
        &self,
        first: &str,
        second: &str,
        speed: u8,
        brightness: u8,
        reverse: bool,
    ) -> Result<()> {
        let frame = ideal::scene_frame([parse(first)?, parse(second)?], brightness);
        let header = ideal::scene(reverse, speed, brightness);
        let mut slot = self.command_slot().await?;
        let light = slot.as_mut().ok_or(Error::NotConnected)?;
        match light.send_scene(&header, &frame).await? {
            true => Ok(()),
            false => Err(Error::Device(
                "the light did not confirm the scene colors".into(),
            )),
        }
    }

    /// A scene with any of the firmware's 12 effects and 1 to 7 colors.
    pub async fn scene_effect(
        &self,
        effect: u8,
        colors: &[String],
        speed: u8,
        brightness: u8,
        reverse: bool,
    ) -> Result<()> {
        let colors = colors
            .iter()
            .map(|c| parse(c))
            .collect::<Result<Vec<_>>>()?;
        let (header, frame) = ideal::multi_color(effect, reverse, speed, &colors, brightness)
            .map_err(|e| Error::Invalid(e.to_string()))?;
        let mut slot = self.command_slot().await?;
        let light = slot.as_mut().ok_or(Error::NotConnected)?;
        match light.send_scene(&header, &frame).await? {
            true => Ok(()),
            false => Err(Error::Device(
                "the light did not confirm the scene colors".into(),
            )),
        }
    }

    /// Sets the light's clock, then both power timers; `None` disables one.
    pub async fn timers(
        &self,
        now: LocalTime,
        on: Option<TimerSetting>,
        off: Option<TimerSetting>,
    ) -> Result<String> {
        let invalid = |e: ideal::OutOfRange| Error::Invalid(e.to_string());
        let clock = ideal::clock(now.weekday, now.hour, now.minute, now.second, APP_VERSION)
            .map_err(invalid)?;
        let timer = |t: TimerSetting| ideal::Timer {
            hour: t.hour,
            minute: t.minute,
            days: t.days,
        };
        let schedule = ideal::timers(on.map(timer), off.map(timer)).map_err(invalid)?;
        {
            let mut slot = self.command_slot().await?;
            let light = slot.as_mut().ok_or(Error::NotConnected)?;
            light.send_unacked(&clock).await?;
        }
        self.send(schedule).await
    }

    /// An `SGLS` effect: `first` is the foreground color and `second` the background.
    pub async fn effect(
        &self,
        mode: u8,
        first: &str,
        second: &str,
        speed: u8,
        brightness: u8,
        reverse: bool,
    ) -> Result<String> {
        let packet = ideal::effect(
            mode,
            reverse,
            speed,
            [parse(first)?, parse(second)?],
            brightness,
        )
        .map_err(|e| Error::Invalid(e.to_string()))?;
        self.send(packet).await
    }

    /// Enters or leaves DIY mode; `keep_drawing` only matters when leaving.
    pub async fn diy(&self, on: bool, keep_drawing: bool) -> Result<()> {
        let packet = if on {
            ideal::diy_enter()
        } else {
            ideal::diy_exit(keep_drawing)
        };
        let mut slot = self.command_slot().await?;
        let light = slot.as_mut().ok_or(Error::NotConnected)?;
        Ok(light.send_unacked(&packet).await?)
    }

    pub async fn diy_pixel(
        &self,
        index: u16,
        leds: u16,
        rgb: &str,
        brightness: u8,
    ) -> Result<String> {
        if index >= leds {
            return Err(Error::Invalid(format!(
                "index {index} is past the last LED"
            )));
        }
        let packet = ideal::diy_pixel(index, parse(rgb)?, brightness)
            .map_err(|e| Error::Invalid(e.to_string()))?;
        self.send(packet).await
    }

    pub async fn diy_fill(&self, leds: u16, rgb: &str, brightness: u8) -> Result<String> {
        Ok(self.diy_fill_with_receipt(leds,rgb,brightness).await?.0)
    }

    pub async fn diy_fill_with_receipt(&self, leds:u16, rgb:&str, brightness:u8)->Result<(String,Option<TransportReceipt>)>{
        let packet=ideal::diy_fill(leds,parse(rgb)?,brightness).map_err(|e|Error::Invalid(e.to_string()))?;
        let mut slot=self.command_slot().await?;
        let light=slot.as_mut().ok_or(Error::NotConnected)?;
        let before=light.transport_stamp();
        let value=light.send(&packet).await?.ok_or_else(||Error::Device("no acknowledgement within 2s".into()))?;
        Ok((value,transport_receipt(before,light.transport_stamp())))
    }

    /// Draws a whole strip in one bulk upload, one color per LED from LED 0.
    pub async fn diy_upload(&self, pixels: &[String]) -> Result<()> {
        Ok(self.diy_upload_with_receipt(pixels).await?.0)
    }
    pub async fn diy_upload_with_receipt(&self,pixels:&[String])->Result<((),Option<TransportReceipt>)>{
        self.diy_animate_with_receipt(pixels,2,&[]).await
    }

    /// Draws a whole strip in one bulk upload with a DIY mode (0 flash, 1 breathe, 2 static) and
    /// a speed per LED, 1–100; an empty `speeds` means 100. LEDs with different speeds animate
    /// out of step.
    pub async fn diy_animate(&self, pixels: &[String], mode: u8, speeds: &[u8]) -> Result<()> {
        Ok(self.diy_animate_with_receipt(pixels,mode,speeds).await?.0)
    }
    async fn diy_animate_with_receipt(&self,pixels:&[String],mode:u8,speeds:&[u8])->Result<((),Option<TransportReceipt>)>{
        let leds = u16::try_from(pixels.len())
            .map_err(|_| Error::Invalid(format!("{} LEDs is too many", pixels.len())))?;
        let mode = match mode {
            0 => ideal::DiyMode::Flash,
            1 => ideal::DiyMode::Breathe,
            2 => ideal::DiyMode::Static,
            _ => return Err(Error::Invalid(format!("DIY mode {mode} does not exist"))),
        };
        if !speeds.is_empty() && speeds.len() != pixels.len() {
            return Err(Error::Invalid("give one speed per LED".into()));
        }
        let mut runs: Vec<ideal::DiyRun> = Vec::new();
        for (i, pixel) in pixels.iter().enumerate() {
            let color = parse(pixel)?;
            let speed = speeds.get(i).copied().unwrap_or(100);
            match runs.last_mut() {
                Some(run) if run.color == color && run.speed == speed => run.count += 1,
                _ => runs.push(ideal::DiyRun {
                    count: 1,
                    color,
                    mode,
                    speed,
                }),
            }
        }
        let upload = ideal::diy_upload(&runs, leds).map_err(|e| Error::Invalid(e.to_string()))?;
        let mut slot = self.command_slot().await?;
        let light = slot.as_mut().ok_or(Error::NotConnected)?;
        let before=light.transport_stamp();
        match light.send_diy_upload(&upload).await? {
            true => Ok(((),transport_receipt(before,light.transport_stamp()))),
            false => Err(Error::Device(
                "the light did not confirm the drawing".into(),
            )),
        }
    }

    /// Music mode driven by the light's own microphone, with sensitivity 0–100. Turning it off
    /// restores the previous mode.
    pub async fn music(&self, on: bool, effect: u8, sensitivity: u8) -> Result<()> {
        let mut slot = self.command_slot().await?;
        let light = slot.as_mut().ok_or(Error::NotConnected)?;
        if on {
            let mic = ideal::light_microphone(sensitivity, effect)
                .map_err(|e| Error::Invalid(e.to_string()))?;
            light.send_unacked(&mic).await?;
        } else {
            light.send_unacked(&ideal::light_microphone_off()).await?;
            light.send_unacked(&ideal::rhythm_stop()).await?;
        }
        Ok(())
    }

    /// One music level block, 1–100, for music driven by this computer's microphone. The first
    /// block switches the light to music mode; send one about every 120 ms, as the vendor app does.
    pub async fn music_level(&self, effect: u8, level: u8) -> Result<()> {
        let block = ideal::rhythm(effect, level).map_err(|e| Error::Invalid(e.to_string()))?;
        let mut slot = self.command_slot().await?;
        let light = slot.as_mut().ok_or(Error::NotConnected)?;
        Ok(light.send_rhythm(&block).await?)
    }

    /// Leaves music mode (`RSTOPR`), restoring what was showing before.
    pub async fn music_stop(&self) -> Result<()> {
        let mut slot = self.command_slot().await?;
        let light = slot.as_mut().ok_or(Error::NotConnected)?;
        Ok(light.send_unacked(&ideal::rhythm_stop()).await?)
    }

    async fn send(&self, packet: ideal::Packet) -> Result<String> {
        let mut slot = self.command_slot().await?;
        let light = slot.as_mut().ok_or(Error::NotConnected)?;
        light
            .send(&packet)
            .await?
            .ok_or_else(|| Error::Device("no acknowledgement within 2s".into()))
    }
}

fn parse(rgb: &str) -> Result<Rgb> {
    rgb.parse().map_err(|e| Error::Invalid(format!("{e}")))
}

#[cfg(test)]
mod tests {
    use std::sync::{Arc, Mutex as StdMutex};

    use super::*;

    type Log = Arc<StdMutex<Vec<ideal::Packet>>>;

    struct FakeRadio {
        names: Vec<&'static str>,
        log: Log,
    }

    struct FakeLink {
        name: String,
        log: Log,
    }

    impl Radio for FakeRadio {
        type Found = String;
        type Link = FakeLink;

        fn name(found: &String) -> &str {
            found
        }

        async fn scan(&self, _: Duration) -> anyhow::Result<Vec<String>> {
            Ok(self.names.iter().map(|n| n.to_string()).collect())
        }

        async fn connect(&self, name: String) -> anyhow::Result<FakeLink> {
            Ok(FakeLink {
                name,
                log: self.log.clone(),
            })
        }
    }

    impl Link for FakeLink {
        fn name(&self) -> &str {
            &self.name
        }

        async fn send(&mut self, plain: &ideal::Packet) -> anyhow::Result<Option<String>> {
            self.log.lock().unwrap().push(*plain);
            Ok(Some("OK".into()))
        }

        async fn send_unacked(&mut self, plain: &ideal::Packet) -> anyhow::Result<()> {
            self.log.lock().unwrap().push(*plain);
            Ok(())
        }

        async fn send_scene(&mut self, header: &ideal::Packet, _: &[u8]) -> anyhow::Result<bool> {
            self.log.lock().unwrap().push(*header);
            Ok(true)
        }

        async fn send_diy_upload(&mut self, upload: &ideal::DiyUpload) -> anyhow::Result<bool> {
            self.log.lock().unwrap().push(upload.header);
            Ok(true)
        }

        async fn send_rhythm(&mut self, plain: &ideal::Packet) -> anyhow::Result<()> {
            self.log.lock().unwrap().push(*plain);
            Ok(())
        }

        async fn disconnect(self) -> anyhow::Result<()> {
            Ok(())
        }

        async fn info(&mut self) -> anyhow::Result<LightInfo> {
            Ok(LightInfo {
                name: self.name.clone(),
                model: Some("TR0000R000-00".into()),
                firmware: [Some("V0".into()), None],
            })
        }
    }

    fn controller(names: Vec<&'static str>) -> (Controller<FakeRadio>, Log) {
        let log = Log::default();
        let radio = FakeRadio {
            names,
            log: log.clone(),
        };
        (Controller::with_radio(radio, Duration::ZERO), log)
    }

    #[tokio::test]
    async fn commands_need_a_connection() {
        let (c, _) = controller(vec![]);
        assert!(matches!(c.info().await, Err(Error::NotConnected)));
        assert!(matches!(c.power(true).await, Err(Error::NotConnected)));
        assert!(matches!(c.diy(true, false).await, Err(Error::NotConnected)));
    }

    #[tokio::test]
    async fn connect_needs_a_scan_first() {
        let (c, _) = controller(vec!["ISP-1"]);
        assert!(matches!(c.connect("ISP-1").await, Err(Error::NotFound(_))));
        c.scan_lights().await.unwrap();
        c.connect("ISP-1").await.unwrap();
        assert_eq!(c.status().await.as_deref(), Some("ISP-1"));
        c.disconnect().await.unwrap();
        assert_eq!(c.status().await, None);
    }

    #[tokio::test]
    async fn connect_matching_needs_exactly_one_match() {
        let (c, _) = controller(vec!["ISP-1", "ISP-2"]);
        assert!(matches!(
            c.connect_matching(None).await,
            Err(Error::Invalid(_))
        ));
        assert!(matches!(
            c.connect_matching(Some("IDL-")).await,
            Err(Error::NotFound(_))
        ));
        assert_eq!(c.connect_matching(Some("ISP-2")).await.unwrap(), "ISP-2");
    }

    #[tokio::test]
    async fn sends_the_encoded_packets_in_order() {
        let (c, log) = controller(vec!["ISP-1"]);
        c.connect_matching(None).await.unwrap();
        c.power(true).await.unwrap();
        c.color("#ff0000", 250).await.unwrap();
        c.diy(true, false).await.unwrap();
        c.diy_pixel(3, 180, "00ff00", 50).await.unwrap();
        let red = Rgb::new(0xff, 0, 0);
        assert_eq!(
            *log.lock().unwrap(),
            [
                ideal::power(true),
                ideal::solid_color(red, 100),
                ideal::diy_enter(),
                ideal::diy_pixel(3, Rgb::new(0, 0xff, 0), 50).unwrap(),
            ]
        );
    }

    #[tokio::test]
    async fn scene_effects_stay_inside_the_firmware_table() {
        let (c, log) = controller(vec!["ISP-1"]);
        c.connect_matching(None).await.unwrap();
        let colors = ["ff0000".to_string(), "00ff00".to_string()];
        c.scene_effect(8, &colors, 50, 100, false).await.unwrap();
        let red_green = [Rgb::new(0xff, 0, 0), Rgb::new(0, 0xff, 0)];
        let (header, _) = ideal::multi_color(8, false, 50, &red_green, 100).unwrap();
        assert_eq!(*log.lock().unwrap(), [header]);
        for effect in [12, 13, 255] {
            assert!(matches!(
                c.scene_effect(effect, &colors, 50, 100, false).await,
                Err(Error::Invalid(_))
            ));
        }
        assert!(matches!(
            c.scene_effect(0, &[], 50, 100, false).await,
            Err(Error::Invalid(_))
        ));
        assert_eq!(log.lock().unwrap().len(), 1);
    }

    #[tokio::test]
    async fn timers_set_the_clock_first() {
        let (c, log) = controller(vec!["ISP-1"]);
        c.connect_matching(None).await.unwrap();
        let now = LocalTime {
            weekday: 6,
            hour: 19,
            minute: 40,
            second: 5,
        };
        let on = TimerSetting {
            hour: 19,
            minute: 0,
            days: 0x7f,
        };
        c.timers(now, Some(on), None).await.unwrap();
        let schedule = ideal::timers(
            Some(ideal::Timer {
                hour: 19,
                minute: 0,
                days: 0x7f,
            }),
            None,
        )
        .unwrap();
        assert_eq!(
            *log.lock().unwrap(),
            [ideal::clock(6, 19, 40, 5, APP_VERSION).unwrap(), schedule]
        );
        let bad = TimerSetting { hour: 24, ..on };
        assert!(matches!(
            c.timers(now, Some(bad), None).await,
            Err(Error::Invalid(_))
        ));
        assert_eq!(log.lock().unwrap().len(), 2);
    }

    #[tokio::test]
    async fn diy_upload_sends_runs_for_the_whole_strip() {
        let (c, log) = controller(vec!["ISP-1"]);
        c.connect_matching(None).await.unwrap();
        let mut pixels = vec!["ff0000".to_string(); 179];
        pixels.push("0000ff".into());
        c.diy_upload(&pixels).await.unwrap();
        let red = Rgb::new(0xff, 0, 0);
        let mut colors = vec![red; 179];
        colors.push(Rgb::new(0, 0, 0xff));
        let runs = ideal::diy_runs(&colors, ideal::DiyMode::Static, 100);
        assert_eq!(
            *log.lock().unwrap(),
            [ideal::diy_upload(&runs, 180).unwrap().header]
        );
        let too_many = vec!["ff0000".to_string(); 401];
        assert!(matches!(
            c.diy_upload(&too_many).await,
            Err(Error::Invalid(_))
        ));
        assert!(matches!(c.diy_upload(&[]).await, Err(Error::Invalid(_))));
    }

    #[tokio::test]
    async fn diy_animate_keeps_a_speed_per_led() {
        let (c, log) = controller(vec!["ISP-1"]);
        c.connect_matching(None).await.unwrap();
        let pixels = vec!["ff8000".to_string(); 3];
        c.diy_animate(&pixels, 1, &[30, 30, 70]).await.unwrap();
        let run = |count, speed| ideal::DiyRun {
            count,
            color: Rgb::new(0xff, 0x80, 0),
            mode: ideal::DiyMode::Breathe,
            speed,
        };
        let upload = ideal::diy_upload(&[run(2, 30), run(1, 70)], 3).unwrap();
        assert_eq!(*log.lock().unwrap(), [upload.header]);
        for (mode, speeds) in [(3, vec![]), (1, vec![30]), (1, vec![0, 30, 30])] {
            assert!(matches!(
                c.diy_animate(&pixels, mode, &speeds).await,
                Err(Error::Invalid(_))
            ));
        }
    }

    #[tokio::test]
    async fn music_uses_the_light_microphone() {
        let (c, log) = controller(vec!["ISP-1"]);
        c.connect_matching(None).await.unwrap();
        c.music(true, 2, 70).await.unwrap();
        c.music(false, 2, 70).await.unwrap();
        assert_eq!(
            *log.lock().unwrap(),
            [
                ideal::light_microphone(70, 2).unwrap(),
                ideal::light_microphone_off(),
                ideal::rhythm_stop(),
            ]
        );
        assert!(matches!(
            c.music(true, 10, 50).await,
            Err(Error::Invalid(_))
        ));
        assert!(matches!(
            c.music(true, 0, 101).await,
            Err(Error::Invalid(_))
        ));
    }

    #[tokio::test]
    async fn music_levels_stay_inside_the_effect_range() {
        let (c, log) = controller(vec!["ISP-1"]);
        c.connect_matching(None).await.unwrap();
        c.music_level(1, 40).await.unwrap();
        c.music_stop().await.unwrap();
        assert_eq!(
            *log.lock().unwrap(),
            [ideal::rhythm(1, 40).unwrap(), ideal::rhythm_stop()]
        );
        assert!(matches!(
            c.music_level(10, 40).await,
            Err(Error::Invalid(_))
        ));
        assert!(matches!(c.music_level(0, 0).await, Err(Error::Invalid(_))));
    }

    #[tokio::test]
    async fn effects_stay_inside_the_firmware_table() {
        let (c, log) = controller(vec!["ISP-1"]);
        c.connect_matching(None).await.unwrap();
        c.effect(9, "ff0000", "0000ff", 60, 100, false)
            .await
            .unwrap();
        let colors = [Rgb::new(0xff, 0, 0), Rgb::new(0, 0, 0xff)];
        assert_eq!(
            *log.lock().unwrap(),
            [ideal::effect(9, false, 60, colors, 100).unwrap()]
        );
        assert!(matches!(
            c.effect(10, "ff0000", "0000ff", 60, 100, false).await,
            Err(Error::Invalid(_))
        ));
    }

    #[tokio::test]
    async fn rejects_bad_arguments_before_sending() {
        let (c, log) = controller(vec!["ISP-1"]);
        c.connect_matching(None).await.unwrap();
        assert!(matches!(c.color("red", 50).await, Err(Error::Invalid(_))));
        assert!(matches!(
            c.diy_pixel(180, 180, "ffffff", 50).await,
            Err(Error::Invalid(_))
        ));
        assert!(matches!(
            c.diy_pixel(450, 500, "ffffff", 50).await,
            Err(Error::Invalid(_))
        ));
        assert!(matches!(
            c.diy_fill(401, "ffffff", 50).await,
            Err(Error::Invalid(_))
        ));
        assert!(log.lock().unwrap().is_empty());
    }
}

#[cfg(test)]
mod transport_receipt_tests {
    use super::*;
    fn stamp(link:&str,g:u64,n:u64)->Option<(String,String,u64,u64)>{Some(("opaque".into(),link.into(),g,n))}
    #[test]
    fn receipt_only_same_connection_generation_and_increasing_wire_count(){
        let r=transport_receipt(stamp("a",1,10),stamp("a",1,12)).unwrap();
        assert_eq!((r.before,r.after),(10,12));
        assert!(transport_receipt(stamp("a",1,10),stamp("a",2,12)).is_none());
        assert!(transport_receipt(stamp("a",1,10),stamp("b",1,12)).is_none());
        assert!(transport_receipt(stamp("a",1,10),stamp("a",1,10)).is_none());
        assert!(transport_receipt(None,stamp("a",1,12)).is_none());
    }
}

pub mod capability_driver;
