//! Checked driver boundary for a future multi-protocol controller. It deliberately
//! does not change or call the existing iDeal Controller/Radio/Link implementation.
use glowmote_core::{
    Rgb,
    capabilities::{Capabilities, Fallback, FramePlan, PlanError, ReplyKind, plan_frame},
};
use std::future::Future;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct DriverSession {
    /// Opaque connection identity, unique to device + link + connection epoch.
    /// The implementing driver must regenerate it after every reconnect.
    pub token: u128,
    pub capabilities: Capabilities,
}
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct DriverReceipt {
    pub session_token: u128,
    pub request_id: u64,
    pub reply: ReplyKind,
    /// False for an unrelated notification, unverified application receipt, or
    /// any response the driver could not correlate to the request/session.
    pub matched_request: bool,
}
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DispatchOutcome {
    pub intent: FramePlan,
    pub receipt: DriverReceipt,
    /// Eligible for transport timing *only*, never proof of physical light.
    pub scheduler_receipt: bool,
}
#[derive(Debug, thiserror::Error)]
pub enum DispatchError {
    #[error("no verified active session")]
    NoSession,
    #[error(transparent)]
    Plan(#[from] PlanError),
    #[error("driver failed: {0}")]
    Driver(#[from] anyhow::Error),
    #[error("session or receipt changed; no timing evidence (do not blindly retry)")]
    StaleReceipt,
}

/// Implementations must do capability verification without speculative output,
/// serialize writes and return application ACK only when actually verified.
/// This trait is intentionally unused by the released transport so far.
pub trait CapabilityDriver: Send {
    fn session(&self) -> Option<DriverSession>;
    fn dispatch(
        &mut self,
        request_id: u64,
        intent: FramePlan,
    ) -> impl Future<Output = anyhow::Result<DriverReceipt>> + Send;
}

/// Validate before any write. This helper never retries or switches protocols.
/// The owner of a driver supplies an increasing request_id for each session.
pub async fn dispatch_checked<D: CapabilityDriver>(
    driver: &mut D,
    request_id: u64,
    pixels: &[Rgb],
    brightness: u8,
    fallback: Fallback,
) -> Result<DispatchOutcome, DispatchError> {
    let session = driver.session().ok_or(DispatchError::NoSession)?;
    let intent = plan_frame(&session.capabilities, pixels, brightness, fallback)?;
    let receipt = driver.dispatch(request_id, intent.clone()).await?;
    if driver.session() != Some(session)
        || receipt.session_token != session.token
        || receipt.request_id != request_id
    {
        return Err(DispatchError::StaleReceipt);
    }
    let scheduler_receipt = session
        .capabilities
        .can_use_reply_for_timing(receipt.reply, receipt.matched_request);
    Ok(DispatchOutcome {
        intent,
        receipt,
        scheduler_receipt,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use glowmote_core::capabilities::{Geometry, Identification, ProtocolFamily};
    struct Fake {
        session: Option<DriverSession>,
        writes: Vec<FramePlan>,
        reply: ReplyKind,
        matched: bool,
        stale: bool,
    }
    impl CapabilityDriver for Fake {
        fn session(&self) -> Option<DriverSession> {
            self.session
        }
        async fn dispatch(&mut self, id: u64, plan: FramePlan) -> anyhow::Result<DriverReceipt> {
            self.writes.push(plan);
            let s = self.session.unwrap();
            if self.stale {
                self.session = Some(DriverSession {
                    token: s.token + 1,
                    ..s
                });
            }
            Ok(DriverReceipt {
                session_token: s.token,
                request_id: id,
                reply: self.reply,
                matched_request: self.matched,
            })
        }
    }
    fn fake(geometry: Geometry, reply: ReplyKind) -> Fake {
        Fake {
            session: Some(DriverSession {
                token: 1,
                capabilities: Capabilities {
                    protocol: ProtocolFamily::GenericRgbBle,
                    identification: Identification::DriverVerified,
                    geometry,
                    power: true,
                    solid_rgb: true,
                    brightness: true,
                    static_pixels: matches!(geometry, Geometry::AddressableStrip { .. }),
                    native_effects: false,
                    reply,
                },
            }),
            writes: vec![],
            reply,
            matched: true,
            stale: false,
        }
    }
    const A: Rgb = Rgb::new(1, 0, 3);
    const B: Rgb = Rgb::new(3, 0, 1);
    #[tokio::test]
    async fn insufficient_capabilities_do_not_dispatch() {
        let mut d = fake(Geometry::WholeStrip, ReplyKind::GattWriteResponse);
        assert!(matches!(
            dispatch_checked(&mut d, 1, &[A, B], 3, Fallback::Reject).await,
            Err(DispatchError::Plan(_))
        ));
        assert!(d.writes.is_empty());
    }
    #[tokio::test]
    async fn degraded_uniform_requires_explicit_consent_and_is_not_application_ack() {
        let mut d = fake(Geometry::WholeStrip, ReplyKind::GattWriteResponse);
        let x = dispatch_checked(&mut d, 1, &[A, B, B], 3, Fallback::DominantUniform)
            .await
            .unwrap();
        assert_eq!(
            x.intent,
            FramePlan::Uniform {
                color: B,
                brightness: 3,
                degraded: true
            }
        );
        assert!(!x.scheduler_receipt);
        assert_eq!(d.writes.len(), 1);
    }
    #[tokio::test]
    async fn verified_addressable_receipt_timing_and_exact_intent() {
        let mut d = fake(
            Geometry::AddressableStrip { leds: 2 },
            ReplyKind::DeviceProtocolAck,
        );
        let x = dispatch_checked(&mut d, 7, &[A, B], 3, Fallback::Reject)
            .await
            .unwrap();
        assert_eq!(
            x.intent,
            FramePlan::Pixels {
                pixels: vec![A, B],
                brightness: 3
            }
        );
        assert!(x.scheduler_receipt);
        d.matched = false;
        assert!(
            !dispatch_checked(&mut d, 8, &[B, A], 3, Fallback::Reject)
                .await
                .unwrap()
                .scheduler_receipt
        );
    }
    #[tokio::test]
    async fn stale_connection_never_retries_or_reports_timing() {
        let mut d = fake(
            Geometry::AddressableStrip { leds: 2 },
            ReplyKind::DeviceProtocolAck,
        );
        d.stale = true;
        assert!(matches!(
            dispatch_checked(&mut d, 1, &[A, B], 3, Fallback::Reject).await,
            Err(DispatchError::StaleReceipt)
        ));
        assert_eq!(d.writes.len(), 1);
    }
    #[tokio::test]
    async fn no_session_cannot_write() {
        let mut d = fake(Geometry::WholeStrip, ReplyKind::Unconfirmed);
        d.session = None;
        assert!(matches!(
            dispatch_checked(&mut d, 1, &[A], 3, Fallback::Reject).await,
            Err(DispatchError::NoSession)
        ));
        assert!(d.writes.is_empty());
    }
}
