//! The btleplug / blec radio from `glowmote-ble`, used on desktop and Android.

use std::time::Duration;

use glowmote_ble::{Found, Light};
use glowmote_core::ideal;

use crate::{DeferredMarks, LightInfo, Link, Radio};
use tokio::time::Instant;

pub struct Ble;

impl Radio for Ble {
    type Found = Found;
    type Link = Light;

    fn name(found: &Found) -> &str {
        &found.name
    }

    async fn scan(&self, duration: Duration) -> anyhow::Result<Vec<Found>> {
        glowmote_ble::scan(duration).await
    }

    async fn connect(&self, found: Found) -> anyhow::Result<Light> {
        Light::connect(found).await
    }
}

impl Link for Light {
    fn transport_stamp(&self) -> Option<(String,String,u64,u64)> { Light::transport_stamp(self) }
    fn name(&self) -> &str {
        &self.name
    }

    async fn send(&mut self, plain: &ideal::Packet) -> anyhow::Result<Option<String>> {
        Light::send(self, plain).await
    }

    async fn send_unacked(&mut self, plain: &ideal::Packet) -> anyhow::Result<()> {
        Light::send_unacked(self, plain).await
    }

    async fn send_scene(&mut self, header: &ideal::Packet, frame: &[u8]) -> anyhow::Result<bool> {
        Light::send_scene(self, header, frame).await
    }

    async fn send_diy_upload(&mut self, upload: &ideal::DiyUpload) -> anyhow::Result<bool> {
        Light::send_diy_upload(self, upload).await
    }

    fn bounded_ready(&self, drawing: &glowmote_core::static_drawing::StaticDrawing) -> bool {
        Light::bounded_ready(self, drawing)
    }
    async fn bounded_stage<'a>(
        &'a mut self,
        before: &'a glowmote_core::static_drawing::StaticDrawing,
        after: &'a glowmote_core::static_drawing::StaticDrawing,
        at: Instant,
        marks: &'a mut DeferredMarks,
    ) -> anyhow::Result<()> {
        Light::bounded_stage(self, before, after, at, marks).await
    }
    fn audition_ready(&self) -> bool { Light::audition_ready(self) }
    async fn audition_start<'a>(&'a mut self, at:Instant, marks:&'a mut DeferredMarks)->anyhow::Result<()> {
        Light::audition_start(self,at,marks).await
    }
    async fn audition_finish<'a>(&'a mut self, color:ideal::CueReturn, at:Instant,
        marks:&'a mut DeferredMarks)->anyhow::Result<()> {
        Light::audition_finish(self,color,at,marks).await
    }
    fn music_accent_ready(&self,before:&glowmote_core::static_drawing::AccentBefore)->bool {Light::music_accent_ready(self,before)}
    async fn music_accent_start<'a>(&'a mut self,before:&'a glowmote_core::static_drawing::AccentBefore,at:Instant,marks:&'a mut DeferredMarks)->anyhow::Result<()> {
        Light::music_accent_start(self,before,at,marks).await
    }
    async fn music_accent_den<'a>(&'a mut self,at:Instant,marks:&'a mut DeferredMarks)->anyhow::Result<()> {
        Light::music_accent_den(self,at,marks).await
    }
    async fn music_accent_fill<'a>(&'a mut self,color:ideal::CueReturn,deadline:Option<Instant>,at:Instant,marks:&'a mut DeferredMarks)->anyhow::Result<()> {
        Light::music_accent_fill(self,color,deadline,at,marks).await
    }
    async fn audition_short_finish<'a>(&'a mut self,color:ideal::CueReturn,at:Instant,marks:&'a mut DeferredMarks)->anyhow::Result<()> {
        Light::audition_short_finish(self,color,at,marks).await
    }
    fn native_return_ready(&self, style: u8) -> bool {
        Light::native_return_ready(self, style)
    }
    async fn native_return_probe<'a>(&'a mut self, style: u8, at: Instant,
        marks: &'a mut DeferredMarks) -> anyhow::Result<()> {
        Light::native_return_probe(self, style, at, marks).await
    }
    fn diy_deferred_ready(&self) -> bool {
        Light::diy_deferred_ready(self)
    }

    async fn diy_deferred_stage<'a>(
        &'a mut self,
        upload: &'a ideal::DiyUpload,
        start: Instant,
        marks: &'a mut DeferredMarks,
    ) -> anyhow::Result<()> {
        Light::diy_deferred_stage(self, upload, start, marks).await
    }

    async fn diy_deferred_reveal(&mut self) -> anyhow::Result<()> {
        Light::diy_deferred_reveal(self).await
    }

    async fn diy_deferred_discard<'a>(
        &'a mut self,
        closed: bool,
        start: Instant,
        marks: &'a mut DeferredMarks,
    ) -> anyhow::Result<()> {
        Light::diy_deferred_discard(self, closed, start, marks).await
    }

    async fn send_rhythm(&mut self, plain: &ideal::Packet) -> anyhow::Result<()> {
        Light::send_rhythm(self, plain).await
    }

    async fn disconnect(self) -> anyhow::Result<()> {
        Light::disconnect(self).await
    }

    async fn info(&mut self) -> anyhow::Result<LightInfo> {
        Ok(LightInfo {
            name: self.name.clone(),
            model: self.read_model().await?,
            firmware: self.versions().await?,
        })
    }
}
