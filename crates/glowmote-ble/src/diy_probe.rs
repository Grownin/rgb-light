//! The already-supported TYPE2 drawing operations, without a hardware clock or reconnect path.
use anyhow::{Result, bail};
use glowmote_core::ideal;
use std::{future::Future, time::Duration};
use tokio::time::Instant;

pub(super) type Marks = Vec<(&'static str, Duration)>;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(super) enum Ack {
    Header,
    Frame(u8),
    Close,
    Fill,
    Native,
}

pub(super) trait Wire {
    fn command<'a>(
        &'a mut self,
        p: &'a ideal::Packet,
    ) -> impl Future<Output = Result<()>> + Send + 'a;
    fn frame<'a>(&'a mut self, p: &'a [u8]) -> impl Future<Output = Result<()>> + Send + 'a;
    fn ack(&mut self, ack: Ack) -> impl Future<Output = bool> + Send;
}

pub(super) async fn stage<W: Wire>(
    wire: &mut W,
    upload: &ideal::DiyUpload,
    start: Instant,
    marks: &mut Marks,
) -> Result<()> {
    let expected = ideal::diy_upload(
        &[
            ideal::DiyRun {
                count: 100,
                color: glowmote_core::Rgb::new(1, 1, 2),
                mode: ideal::DiyMode::Static,
                speed: 100,
            },
            ideal::DiyRun {
                count: 100,
                color: glowmote_core::Rgb::new(1, 2, 1),
                mode: ideal::DiyMode::Static,
                speed: 100,
            },
        ],
        200,
    )
    .expect("fixed bounded probe drawing");
    if upload != &expected {
        bail!("only the fixed static 200 LED drawing is permitted by the deferred probe");
    }
    stage_one(wire, upload, start, marks).await
}

pub(super) async fn stage_bound<W: Wire>(
    wire: &mut W,
    drawing: &glowmote_core::static_drawing::StaticDrawing,
    start: Instant,
    marks: &mut Marks,
) -> Result<()> {
    stage_one(wire, drawing.upload(), start, marks).await
}
async fn stage_one<W: Wire>(
    wire: &mut W,
    upload: &ideal::DiyUpload,
    start: Instant,
    marks: &mut Marks,
) -> Result<()> {
    let [frame] = upload.frames.as_slice() else {
        bail!("the deferred drawing must be exactly one bounded frame");
    };
    marks.push(("header_send", start.elapsed()));
    wire.command(&upload.header).await?;
    if !wire.ack(Ack::Header).await {
        bail!("header not acknowledged");
    }
    marks.push(("header_ack", start.elapsed()));

    marks.push(("frame_send", start.elapsed()));
    wire.frame(frame).await?;
    if !wire.ack(Ack::Frame(0)).await {
        bail!("drawing frame not acknowledged");
    }
    marks.push(("frame_ack", start.elapsed()));

    marks.push(("close_send", start.elapsed()));
    wire.command(&ideal::diy_upload_done()).await?;
    if !wire.ack(Ack::Close).await {
        bail!("drawing close not acknowledged");
    }
    marks.push(("close_ack", start.elapsed()));
    Ok(())
}

/// Known old-mode exit path: enter DIY, then just one bounded static fill.
/// DEN has no ACK; DOOD must be ACKed. Wire::command never reconnects.
pub(super) async fn native_return<W: Wire>(
    wire: &mut W, start: Instant, marks: &mut Marks
) -> Result<()> {
    native_return_color(wire, ideal::CueReturn::Base, start, marks).await
}
pub(super) async fn native_return_color<W: Wire>(
    wire: &mut W, color: ideal::CueReturn, start: Instant, marks: &mut Marks
) -> Result<()> {
    marks.push(("enter_request_start", start.elapsed()));
    wire.command(&ideal::diy_enter()).await?;
    marks.push(("enter_write_done", start.elapsed()));
    let fill = ideal::diy_fill(200, color.rgb(), 3)?;
    marks.push(("fill_request_start", start.elapsed()));
    wire.command(&fill).await?;
    if !wire.ack(Ack::Fill).await { bail!("static DIY return not acknowledged"); }
    marks.push(("fill_ack", start.elapsed()));
    Ok(())
}

/// One previously observed native style. No arbitrary colors, speed or mode.
pub(super) async fn audition_native_start<W: Wire>(
    wire: &mut W, start: Instant, marks: &mut Marks
) -> Result<()> {
    let packet = ideal::effect(1, false, 5,
        [glowmote_core::Rgb::new(134, 100, 0), glowmote_core::Rgb::new(134, 0, 100)], 3)?;
    marks.push(("native_request_start", start.elapsed()));
    wire.command(&packet).await?;
    if !wire.ack(Ack::Native).await { bail!("native entry not confirmed"); }
    marks.push(("native_ack", start.elapsed()));
    Ok(())
}

pub(super) async fn reveal<W: Wire>(wire: &mut W) -> Result<()> {
    // The controller supplies no display acknowledgement for this write.
    wire.command(&ideal::diy_upload_finish(true)).await
}

pub(super) async fn discard<W: Wire>(
    wire: &mut W,
    closed: bool,
    start: Instant,
    marks: &mut Marks,
) -> Result<()> {
    let closed = if closed {
        true
    } else {
        marks.push(("cleanup_close_send", start.elapsed()));
        wire.command(&ideal::diy_upload_done()).await?;
        let accepted = wire.ack(Ack::Close).await;
        if accepted {
            marks.push(("cleanup_close_ack", start.elapsed()));
        }
        accepted
    };
    marks.push(("discard_write_start", start.elapsed()));
    wire.command(&ideal::diy_upload_finish(false)).await?;
    marks.push(("discard_write_done", start.elapsed()));
    if !closed {
        bail!("drawing offset is not confirmed closed");
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use glowmote_core::Rgb;
    #[derive(Debug, PartialEq, Eq)]
    enum Call {
        Command(ideal::Packet),
        Frame(usize),
        Ack(Ack),
    }
    #[derive(Default)]
    struct Mock {
        log: Vec<Call>,
        drop: Option<Ack>,
    }
    impl Wire for Mock {
        async fn command(&mut self, p: &ideal::Packet) -> Result<()> {
            self.log.push(Call::Command(*p));
            Ok(())
        }
        async fn frame(&mut self, p: &[u8]) -> Result<()> {
            self.log.push(Call::Frame(p.len()));
            Ok(())
        }
        async fn ack(&mut self, ack: Ack) -> bool {
            self.log.push(Call::Ack(ack));
            self.drop != Some(ack)
        }
    }

    fn upload() -> ideal::DiyUpload {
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
            200,
        )
        .unwrap()
    }

    #[tokio::test]
    async fn deferred_stage_orders_distinct_confirmations_before_any_reveal() {
        let mut io = Mock::default();
        let upload = upload();
        let mut marks = Vec::new();
        stage(&mut io, &upload, Instant::now(), &mut marks)
            .await
            .unwrap();
        assert_eq!(
            io.log,
            [
                Call::Command(upload.header),
                Call::Ack(Ack::Header),
                Call::Frame(ideal::DIY_FRAME_LEN),
                Call::Ack(Ack::Frame(0)),
                Call::Command(ideal::diy_upload_done()),
                Call::Ack(Ack::Close),
            ]
        );
        assert_eq!(
            marks.iter().map(|x| x.0).collect::<Vec<_>>(),
            [
                "header_send",
                "header_ack",
                "frame_send",
                "frame_ack",
                "close_send",
                "close_ack"
            ]
        );
        reveal(&mut io).await.unwrap();
        assert_eq!(
            io.log.last(),
            Some(&Call::Command(ideal::diy_upload_finish(true)))
        );
    }

    #[tokio::test]
    async fn audition_only_fixed_native_then_exact_one_dark_or_safe_static() {
        for choice in [ideal::CueReturn::DarkBlue, ideal::CueReturn::DarkGreen, ideal::CueReturn::Base] {
            let mut io=Mock::default(); let mut marks=Vec::new(); let start=Instant::now();
            audition_native_start(&mut io,start,&mut marks).await.unwrap();
            native_return_color(&mut io,choice,start,&mut marks).await.unwrap();
            assert_eq!(io.log, [
                Call::Command(ideal::effect(1,false,5,[Rgb::new(134,100,0),Rgb::new(134,0,100)],3).unwrap()),
                Call::Ack(Ack::Native),Call::Command(ideal::diy_enter()),
                Call::Command(ideal::diy_fill(200,choice.rgb(),3).unwrap()),Call::Ack(Ack::Fill)
            ]);
        }
        let mut io=Mock { drop:Some(Ack::Native),..Default::default() };
        assert!(audition_native_start(&mut io,Instant::now(),&mut Vec::new()).await.is_err());
        assert_eq!(io.log.len(),2);
    }

    #[tokio::test]
    async fn native_return_exact_once_no_retry_no_native() {
        for drop in [None, Some(Ack::Fill)] {
            let mut io = Mock { drop, ..Default::default() };
            let mut marks = Vec::new();
            let result = native_return(&mut io, Instant::now(), &mut marks).await;
            assert_eq!(result.is_ok(), drop.is_none());
            assert_eq!(io.log, [
                Call::Command(ideal::diy_enter()),
                Call::Command(ideal::diy_fill(200, Rgb::new(1, 2, 1), 3).unwrap()),
                Call::Ack(Ack::Fill)
            ]);
            assert_eq!(marks.last().map(|x| x.0),
                Some(if drop.is_none() { "fill_ack" } else { "fill_request_start" }));
        }
    }

    #[tokio::test]
    async fn missing_frame_ack_only_closes_and_discards() {
        let mut io = Mock {
            drop: Some(Ack::Frame(0)),
            ..Default::default()
        };
        let mut marks = Vec::new();
        let start = Instant::now();
        assert!(stage(&mut io, &upload(), start, &mut marks).await.is_err());
        discard(&mut io, false, start, &mut marks).await.unwrap();
        assert_eq!(
            &io.log[4..],
            [
                Call::Command(ideal::diy_upload_done()),
                Call::Ack(Ack::Close),
                Call::Command(ideal::diy_upload_finish(false)),
            ]
        );
    }

    #[tokio::test]
    async fn cancel_after_close_does_not_reclose_completed_drawing() {
        let mut io = Mock::default();
        let mut marks = Vec::new();
        discard(&mut io, true, Instant::now(), &mut marks)
            .await
            .unwrap();
        assert_eq!(io.log, [Call::Command(ideal::diy_upload_finish(false))]);
    }
}
