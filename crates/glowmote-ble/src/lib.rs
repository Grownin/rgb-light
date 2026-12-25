//! BLE transport for iDeal lights: scanning, and a connection that stays open across commands.
//!
//! btleplug drives the radio everywhere except Android, where blec does.

use std::pin::Pin;
use std::time::{Duration, SystemTime, UNIX_EPOCH};
use std::sync::atomic::{AtomicU64, Ordering};

use anyhow::{Result, bail};
use futures::{Stream, StreamExt};
use glowmote_core::ideal;
use tokio::time::Instant;

#[cfg(target_os = "android")]
#[path = "blec.rs"]
mod backend;
#[cfg(not(target_os = "android"))]
#[path = "btleplug.rs"]
mod backend;

mod diy_probe;

#[cfg(not(target_os = "android"))]
pub use backend::characteristic;
pub use backend::{Peripheral, scan};

// Distinct instance for each opened Light within and across proxy processes.
static TRANSPORT_INSTANCE: AtomicU64 = AtomicU64::new(0);
fn transport_instance() -> String {
    let t=SystemTime::now().duration_since(UNIX_EPOCH).unwrap_or_default().as_nanos() as u64;
    format!("{:08x}-{:016x}-{:016x}",std::process::id(),t,TRANSPORT_INSTANCE.fetch_add(1,Ordering::Relaxed))
}

const ACK_TIMEOUT: Duration = Duration::from_secs(2);
/// The vendor app never sends commands closer together than this.
const MIN_SEND_INTERVAL: Duration = Duration::from_millis(50);

#[derive(Clone)]
pub struct Found {
    pub name: String,
    pub peripheral: Peripheral,
}

/// Picks the one light whose name starts with `wanted`, or the only light if `wanted` is `None`.
pub fn pick(found: Vec<Found>, wanted: Option<&str>) -> Result<Found> {
    let mut matches: Vec<_> = found
        .into_iter()
        .filter(|f| wanted.is_none_or(|w| f.name.starts_with(w)))
        .collect();
    match matches.len() {
        0 => bail!("no matching light found (close the vendor app; it holds the connection)"),
        1 => Ok(matches.remove(0)),
        _ => {
            let names: Vec<_> = matches.iter().map(|f| f.name.as_str()).collect();
            bail!(
                "several lights match, pick one with --device: {}",
                names.join(", ")
            )
        }
    }
}

/// Values notified on the light's notify characteristic.
type Notifications = Pin<Box<dyn Stream<Item = Vec<u8>> + Send>>;

/// An open connection. The lights blink 3 times each time one is opened.
pub struct Light {
    pub name: String,
    peripheral: Peripheral,
    link: backend::Link,
    notifications: Notifications,
    last_write: Option<Instant>,
    // A successful ordinary close on this link is evidence of a reset offset.
    diy_probe_ready: bool,
    last_standard_drawing: Option<ideal::DiyUpload>,
    diy_link_generation: u64,
    transport_fingerprint: Option<String>,
    transport_instance: String,
    wire_serial: u64,
    native_return: Option<(u8, Instant)>,
    music_diy_ready: bool,
}

impl Light {
    pub async fn connect(found: Found) -> Result<Self> {
        let Found { name, peripheral } = found;
        let transport_fingerprint=backend::transport_fingerprint(&peripheral);
        let (link, notifications) = backend::Link::open(&peripheral).await?;
        Ok(Self {
            name,
            peripheral,
            link,
            notifications,
            last_write: None,
            diy_probe_ready: false,
            last_standard_drawing: None,
            diy_link_generation: 0,
            transport_fingerprint,
            transport_instance: transport_instance(),
            wire_serial: 0,
            native_return: None,
            music_diy_ready: false,
        })
    }

    /// Opaque transport identity and attempted physical writes. Capture
    /// inside the controller lock before and after one acknowledged request.
    pub fn transport_stamp(&self) -> Option<(String,String,u64,u64)> {
        Some((self.transport_fingerprint.clone()?,self.transport_instance.clone(),self.diy_link_generation,self.wire_serial))
    }

    fn count_wire(&mut self) { self.wire_serial=self.wire_serial.wrapping_add(1); }

    /// Sends a plaintext packet and returns the acknowledged tag, or `None` if no matching
    /// acknowledgement arrived. Reconnects first if the connection is down.
    pub async fn send(&mut self, plain: &ideal::Packet) -> Result<Option<String>> {
        let known = if command_tag(plain) == "SGLS" {
            ideal::native_return_probe_style(plain).filter(|_| {
                glowmote_core::static_drawing::StaticDrawing::groups(2, 1)
                    .is_ok_and(|drawing| self.bounded_ready(&drawing))
            })
        } else { None };
        let generation = self.diy_link_generation;
        self.send_unacked(plain).await?;
        let ack = self.wait_ack(command_tag(plain)).await;
        if ack.as_deref() == Some("SGLS") && generation == self.diy_link_generation {
            if let Some(style) = known {
                self.native_return = Some((style, Instant::now()));
            }
        }
        Ok(ack)
    }

    /// Same-link, one-shot static return; no send() auto-reconnect.
    pub fn native_return_ready(&self, style: u8) -> bool {
        self.native_return.is_some_and(|(s, at)| s == style && matches!(style, 1 | 7)
            && at.elapsed() >= Duration::from_millis(1250)
            && at.elapsed() <= Duration::from_secs(120))
    }

    pub async fn native_return_probe(&mut self, style: u8, start: Instant,
        marks: &mut Vec<(&'static str, Duration)>) -> Result<()> {
        if !self.native_return_ready(style) { bail!("fresh native style on confirmed baseline required"); }
        self.native_return = None;
        self.diy_probe_ready = false;
        self.last_standard_drawing = None;
        diy_probe::native_return(self, start, marks).await
    }

    /// Private audition can only start from the exact acknowledged manual baseline.
    pub fn audition_ready(&self) -> bool {
        glowmote_core::static_drawing::StaticDrawing::groups(2, 1)
            .is_ok_and(|drawing| self.bounded_ready(&drawing))
    }
    pub async fn audition_start(&mut self, start: Instant,
        marks: &mut Vec<(&'static str, Duration)>) -> Result<()> {
        if !self.audition_ready() { bail!("exact fresh ordinary baseline required"); }
        self.diy_probe_ready=false;
        self.last_standard_drawing=None;
        self.native_return=None;
        diy_probe::audition_native_start(self,start,marks).await?;
        self.native_return=Some((1,Instant::now()));
        Ok(())
    }
    pub async fn audition_finish(&mut self, color: ideal::CueReturn, start: Instant,
        marks: &mut Vec<(&'static str, Duration)>) -> Result<()> {
        // Preserve the existing 1.25s lower-level floor even on cancel.
        if !self.native_return_ready(1) { bail!("fresh same-link native audition required"); }
        self.native_return=None;
        self.diy_probe_ready=false;
        self.last_standard_drawing=None;
        diy_probe::native_return_color(self,color,start,marks).await
    }

    /// Separate explicitly consented one-shot 500ms calibration only.
    /// Existing long manual return floor is unchanged.
    pub async fn audition_short_finish(&mut self, color: ideal::CueReturn, start: Instant,
        marks: &mut Vec<(&'static str, Duration)>) -> Result<()> {
        if !self.native_return.is_some_and(|(s,at)|s==1
            && at.elapsed()>=Duration::from_millis(500) && at.elapsed()<=Duration::from_secs(3)) {
            bail!("fresh short audition required");
        }
        self.native_return=None;
        self.diy_probe_ready=false;
        self.last_standard_drawing=None;
        diy_probe::native_return_color(self,color,start,marks).await
    }

    pub fn music_accent_ready(&self,before:&glowmote_core::static_drawing::AccentBefore)->bool {
        self.diy_probe_ready && self.last_standard_drawing.as_ref()==Some(before.upload())
    }
    pub async fn music_accent_start(&mut self,before:&glowmote_core::static_drawing::AccentBefore,
        start:Instant,marks:&mut Vec<(&'static str,Duration)>)->Result<()> {
        if !self.music_accent_ready(before){bail!("same-link prior drawing mismatch");}
        self.diy_probe_ready=false;self.last_standard_drawing=None;self.native_return=None;self.music_diy_ready=false;
        diy_probe::audition_native_start(self,start,marks).await?;
        self.native_return=Some((1,Instant::now()));
        Ok(())
    }
    pub async fn music_accent_den(&mut self,start:Instant,marks:&mut Vec<(&'static str,Duration)>)->Result<()> {
        if !self.native_return.is_some_and(|(s,at)|s==1&&at.elapsed()>=Duration::from_millis(500)&&at.elapsed()<=Duration::from_secs(3)){bail!("music native lease missing");}
        self.native_return=None;self.require_open_link().await?;self.pace_write().await;
        marks.push(("enter_request_start",start.elapsed()));
        self.write_control(&ideal::diy_enter()).await?;
        marks.push(("enter_write_done",start.elapsed()));self.music_diy_ready=true;Ok(())
    }
    pub async fn music_accent_fill(&mut self,color:ideal::CueReturn,deadline:Option<Instant>,start:Instant,
        marks:&mut Vec<(&'static str,Duration)>)->Result<()> {
        if !self.music_diy_ready {bail!("music DIY entry missing");}
        self.require_open_link().await?;self.pace_write().await;
        if deadline.is_some_and(|x|Instant::now()>x){bail!("music accent missed send deadline");}
        self.music_diy_ready=false;
        marks.push(("fill_request_start",start.elapsed()));
        self.write_control(&ideal::diy_fill(200,color.rgb(),3)?).await?;
        if self.wait_ack("DOOD").await.is_none(){bail!("music fill unconfirmed");}
        marks.push(("fill_ack",start.elapsed()));Ok(())
    }

    /// Sends a scene: the `MULT` header, then its color frame on the bulk channel. Returns
    /// `false` if the light did not confirm the colors with `MULTCPOK`.
    pub async fn send_scene(&mut self, header: &ideal::Packet, frame: &[u8]) -> Result<bool> {
        if self.send(header).await?.is_none() {
            return Ok(false);
        }
        self.count_wire();
        self.link.write_bulk(frame).await?;
        Ok(self.wait_ack("MULTCP").await.is_some())
    }

    /// Sends a bulk DIY drawing frame by frame, then shows it. Returns `false` if the light
    /// stopped acknowledging; the upload is then closed and discarded.
    pub async fn send_diy_upload(&mut self, upload: &ideal::DiyUpload) -> Result<bool> {
        self.diy_probe_ready = false;
        // an upload cut off before DOOTCP leaves the firmware's write offset mid-strip
        self.send_unacked(&ideal::diy_upload_done()).await?;
        let generation = self.diy_link_generation;
        if self.send(&upload.header).await?.is_none() {
            return Ok(false);
        }
        let mut complete = true;
        for (i, frame) in upload.frames.iter().enumerate() {
            self.count_wire();
            self.link.write_bulk(frame).await?;
            let acked = self
                .wait_for(|plain| {
                    ideal::parse_frame_ack(plain)
                        .filter(|&(tag, index)| tag == "DOOTRE" && usize::from(index) == i)
                        .map(|(_, index)| index)
                })
                .await;
            if acked.is_none() {
                complete = false;
                break;
            }
        }
        // DOOTCP also resets the firmware's write offset, so send it even after a failed frame
        let closed = self.send(&ideal::diy_upload_done()).await?.is_some();
        let shown = complete && closed;
        self.send_unacked(&ideal::diy_upload_finish(shown)).await?;
        self.diy_probe_ready = shown && generation == self.diy_link_generation;
        self.last_standard_drawing = self.diy_probe_ready.then(|| upload.clone());
        Ok(shown)
    }

    /// Only a successful ordinary bulk on this connection qualifies a deferred probe.
    pub fn diy_deferred_ready(&self) -> bool {
        self.diy_probe_ready
    }

    pub async fn diy_deferred_stage(
        &mut self,
        upload: &ideal::DiyUpload,
        start: Instant,
        marks: &mut Vec<(&'static str, Duration)>,
    ) -> Result<()> {
        if !self.diy_probe_ready {
            bail!("show an acknowledged ordinary bulk on the same connection first");
        }
        self.diy_probe_ready = false;
        self.last_standard_drawing = None;
        diy_probe::stage(self, upload, start, marks).await
    }

    /// The old picture must be the exact already confirmed static bulk.
    pub fn bounded_ready(&self, before: &glowmote_core::static_drawing::StaticDrawing) -> bool {
        self.diy_probe_ready && self.last_standard_drawing.as_ref() == Some(before.upload())
    }
    pub async fn bounded_stage(
        &mut self,
        before: &glowmote_core::static_drawing::StaticDrawing,
        after: &glowmote_core::static_drawing::StaticDrawing,
        start: Instant,
        marks: &mut Vec<(&'static str, Duration)>,
    ) -> Result<()> {
        if !self.bounded_ready(before) || before == after {
            bail!("exact confirmed baseline needed");
        }
        self.diy_probe_ready = false;
        self.last_standard_drawing = None;
        diy_probe::stage_bound(self, after, start, marks).await
    }

    pub async fn diy_deferred_reveal(&mut self) -> Result<()> {
        // A new standard baseline is required before every one-shot experiment.
        diy_probe::reveal(self).await
    }

    pub async fn diy_deferred_discard(
        &mut self,
        closed: bool,
        start: Instant,
        marks: &mut Vec<(&'static str, Duration)>,
    ) -> Result<()> {
        diy_probe::discard(self, closed, start, marks).await?;
        // Require a new ordinary acknowledged picture after any aborted probe.
        self.diy_probe_ready = false;
        Ok(())
    }

    /// The model string, e.g. `TR2411R003-07`, from the write characteristic's user description.
    /// `None` where the platform cannot read GATT descriptors (Android, via blec).
    pub async fn read_model(&mut self) -> Result<Option<String>> {
        self.link.read_model().await
    }

    /// The two `VE` version strings, `None` for any the light did not answer.
    pub async fn versions(&mut self) -> Result<[Option<String>; 2]> {
        let mut out = [None, None];
        for (slot, second) in out.iter_mut().zip([false, true]) {
            self.send_unacked(&ideal::version_query(second)).await?;
            *slot = self
                .wait_for(|plain| ideal::parse_version(plain).map(str::to_owned))
                .await;
        }
        Ok(out)
    }

    async fn wait_ack(&mut self, tag: &str) -> Option<String> {
        self.wait_for(|plain| {
            ideal::parse_ack(plain)
                .filter(|acked| *acked == tag)
                .map(str::to_owned)
        })
        .await
    }

    async fn wait_for<T>(
        &mut self,
        mut matches: impl FnMut(&ideal::Packet) -> Option<T>,
    ) -> Option<T> {
        let found = tokio::time::timeout(ACK_TIMEOUT, async {
            while let Some(value) = self.notifications.next().await {
                if let Ok(block) = <ideal::Packet>::try_from(value.as_slice())
                    && let Some(value) = matches(&ideal::decrypt(&block))
                {
                    return Some(value);
                }
            }
            None
        })
        .await;
        found.ok().flatten()
    }

    /// Sends a packet the light never acknowledges, such as `DEN` or `DSTOP`.
    pub async fn send_unacked(&mut self, plain: &ideal::Packet) -> Result<()> {
        self.last_standard_drawing = None;
        self.native_return = None;
        self.music_diy_ready=false;
        self.ready_to_write().await?;
        self.write_control(plain).await
    }

    async fn write_control(&mut self, plain: &ideal::Packet) -> Result<()> {
        self.native_return = None;
        self.count_wire();
        self.link.write(&ideal::encrypt(plain)).await
    }

    /// Sends one music level sample from [`ideal::rhythm`] on the rhythm characteristic.
    pub async fn send_rhythm(&mut self, plain: &ideal::Packet) -> Result<()> {
        self.last_standard_drawing = None;
        self.native_return = None;
        self.music_diy_ready=false;
        self.ready_to_write().await?;
        self.count_wire();
        self.link.write_rhythm(&ideal::encrypt(plain)).await
    }

    async fn ready_to_write(&mut self) -> Result<()> {
        if !self.link.is_connected().await? {
            self.diy_probe_ready = false;
            self.diy_link_generation = self.diy_link_generation.wrapping_add(1);
            self.last_standard_drawing = None;
            self.native_return = None;
            self.music_diy_ready=false;
            (self.link, self.notifications) = backend::Link::open(&self.peripheral).await?;
        }
        self.pace_write().await;
        Ok(())
    }

    async fn require_open_link(&mut self) -> Result<()> {
        if !self.link.is_connected().await? {
            self.diy_probe_ready = false;
            bail!("the original probe connection ended");
        }
        Ok(())
    }

    async fn pace_write(&mut self) {
        if let Some(last) = self.last_write {
            tokio::time::sleep_until(last + MIN_SEND_INTERVAL).await;
        }
        self.last_write = Some(Instant::now());
    }

    pub async fn disconnect(self) -> Result<()> {
        self.link.disconnect().await
    }
}

impl diy_probe::Wire for Light {
    async fn command(&mut self, p: &ideal::Packet) -> Result<()> {
        self.require_open_link().await?;
        self.pace_write().await;
        self.write_control(p).await
    }

    async fn frame(&mut self, p: &[u8]) -> Result<()> {
        self.require_open_link().await?;
        self.count_wire();
        self.link.write_bulk(p).await
    }

    async fn ack(&mut self, ack: diy_probe::Ack) -> bool {
        match ack {
            diy_probe::Ack::Header => self.wait_ack("DOOT").await.is_some(),
            diy_probe::Ack::Close => self.wait_ack("DOOTCP").await.is_some(),
            diy_probe::Ack::Fill => self.wait_ack("DOOD").await.is_some(),
            diy_probe::Ack::Native => self.wait_ack("SGLS").await.is_some(),
            diy_probe::Ack::Frame(expected) => self
                .wait_for(|plain| {
                    ideal::parse_frame_ack(plain)
                        .filter(|&(tag, index)| tag == "DOOTRE" && index == expected)
                        .map(|(_, index)| index)
                })
                .await
                .is_some(),
        }
    }
}

fn command_tag(plain: &ideal::Packet) -> &str {
    let len = plain[1..]
        .iter()
        .take_while(|b| b.is_ascii_uppercase())
        .count();
    std::str::from_utf8(&plain[1..1 + len]).expect("ASCII")
}

#[cfg(test)]
mod tests {
    use super::*;
    use glowmote_core::Rgb;

    #[test]
    fn command_tag_stops_at_arguments() {
        assert_eq!(command_tag(&ideal::power(true)), "TURN");
        assert_eq!(
            command_tag(&ideal::solid_color(Rgb::new(0xff, 0, 0), 100)),
            "SGLS"
        );
    }
}
