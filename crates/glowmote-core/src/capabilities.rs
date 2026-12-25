//! Protocol-neutral, pure device capability and frame planning foundation.
//! This is not a new BLE driver. No scan, connection, or write occurs here.
use crate::Rgb;
use std::collections::HashMap;

/// The names below denote protocol families, not proven support of any model.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ProtocolFamily {
    Unknown,
    Ideal,
    GenericRgbBle,
    Ipixel,
    Other,
}

/// Advertising metadata is a hint, never authorization for a device write.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Identification {
    Unknown,
    AdvertisementHint,
    DriverVerified,
}

/// Unknown length must not be silently treated as the existing 200-LED strip.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Geometry {
    Unknown,
    WholeStrip,
    AddressableStrip { leds: u16 },
    Matrix { width: u16, height: u16 },
}

/// A GATT write response acknowledges transport, not a vendor command or light output.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ReplyKind {
    Unconfirmed,
    GattWriteResponse,
    DeviceProtocolAck,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Capabilities {
    pub protocol: ProtocolFamily,
    pub identification: Identification,
    pub geometry: Geometry,
    pub power: bool,
    pub solid_rgb: bool,
    pub brightness: bool,
    pub static_pixels: bool,
    pub native_effects: bool,
    pub reply: ReplyKind,
}
impl Capabilities {
    pub const UNKNOWN: Self = Self {
        protocol: ProtocolFamily::Unknown,
        identification: Identification::Unknown,
        geometry: Geometry::Unknown,
        power: false,
        solid_rgb: false,
        brightness: false,
        static_pixels: false,
        native_effects: false,
        reply: ReplyKind::Unconfirmed,
    };
    /// Only a matched application-level acknowledgement can inform the existing music scheduler.
    /// The caller must additionally bind a real receipt to the exact device/link/request.
    pub fn can_use_reply_for_timing(
        &self,
        observed: ReplyKind,
        matched_device_link_request: bool,
    ) -> bool {
        self.identification == Identification::DriverVerified
            && self.reply == ReplyKind::DeviceProtocolAck
            && observed == ReplyKind::DeviceProtocolAck
            && matched_device_link_request
    }
}

/// A deliberate choice by the caller; never automatically collapse spatial effects.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Fallback {
    Reject,
    DominantUniform,
}

/// Logical output, not encoded bytes. Brightness is applied exactly once by the selected driver.
/// Brightness percentages are 1..=100; power-off is a separate operation.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum FramePlan {
    Uniform {
        color: Rgb,
        brightness: u8,
        degraded: bool,
    },
    Pixels {
        pixels: Vec<Rgb>,
        brightness: u8,
    },
}
#[derive(Debug, Clone, Copy, PartialEq, Eq, thiserror::Error)]
pub enum PlanError {
    #[error("device protocol is not verified")]
    UnknownDevice,
    #[error("invalid frame length or brightness")]
    InvalidFrame,
    #[error("device does not support explicit brightness control")]
    BrightnessUnsupported,
    #[error("device geometry does not match the requested pixels")]
    GeometryMismatch,
    #[error("device cannot display this frame without explicit degradation")]
    UnsupportedFrame,
}
const MAX_FRAME_PIXELS: usize = 4096;

/// Select a color already present in the frame. Ties use the first occurrence;
/// this avoids synthesizing brighter/unfamiliar colors when a user explicitly
/// chooses a uniform fallback for a uniform-only controller.
fn dominant(frame: &[Rgb]) -> Rgb {
    let mut counts: HashMap<(u8, u8, u8), usize> = HashMap::new();
    for c in frame {
        *counts.entry((c.r, c.g, c.b)).or_default() += 1;
    }
    let mut chosen = frame[0];
    let mut max_count = 0;
    for c in frame {
        let n = counts[&(c.r, c.g, c.b)];
        if n > max_count {
            chosen = *c;
            max_count = n;
        }
    }
    chosen
}

/// Convert a logical RGB frame into a capability-checked intent, preserving all
/// colors and exact pixel count where supported. No implicit resampling or power
/// changes, no network, no acknowledgement or timing guarantee.
pub fn plan_frame(
    c: &Capabilities,
    frame: &[Rgb],
    brightness: u8,
    fallback: Fallback,
) -> Result<FramePlan, PlanError> {
    if c.identification != Identification::DriverVerified
        || c.protocol == ProtocolFamily::Unknown
        || c.geometry == Geometry::Unknown
    {
        return Err(PlanError::UnknownDevice);
    }
    if frame.is_empty() || frame.len() > MAX_FRAME_PIXELS || !(1..=100).contains(&brightness) {
        return Err(PlanError::InvalidFrame);
    }
    if !c.brightness {
        return Err(PlanError::BrightnessUnsupported);
    }
    match c.geometry {
        Geometry::AddressableStrip { leds }
            if leds == 0
                || usize::from(leds) > MAX_FRAME_PIXELS
                || frame.len() != usize::from(leds) =>
        {
            return Err(PlanError::GeometryMismatch);
        }
        Geometry::Matrix { .. } => return Err(PlanError::GeometryMismatch),
        _ => {}
    }
    if frame.iter().all(|color| *color == frame[0]) && c.solid_rgb {
        return Ok(FramePlan::Uniform {
            color: frame[0],
            brightness,
            degraded: false,
        });
    }
    if matches!(c.geometry, Geometry::AddressableStrip { .. }) && c.static_pixels {
        return Ok(FramePlan::Pixels {
            pixels: frame.to_vec(),
            brightness,
        });
    }
    if c.geometry == Geometry::WholeStrip && c.solid_rgb && fallback == Fallback::DominantUniform {
        return Ok(FramePlan::Uniform {
            color: dominant(frame),
            brightness,
            degraded: true,
        });
    }
    Err(PlanError::UnsupportedFrame)
}

#[cfg(test)]
mod tests {
    use super::*;
    const R: Rgb = Rgb::new(5, 0, 1);
    const B: Rgb = Rgb::new(1, 0, 5);
    fn strip() -> Capabilities {
        Capabilities {
            protocol: ProtocolFamily::Ideal,
            identification: Identification::DriverVerified,
            geometry: Geometry::AddressableStrip { leds: 4 },
            power: true,
            solid_rgb: true,
            brightness: true,
            static_pixels: true,
            native_effects: true,
            reply: ReplyKind::DeviceProtocolAck,
        }
    }
    fn uniform() -> Capabilities {
        Capabilities {
            protocol: ProtocolFamily::GenericRgbBle,
            geometry: Geometry::WholeStrip,
            static_pixels: false,
            native_effects: false,
            reply: ReplyKind::GattWriteResponse,
            ..strip()
        }
    }
    #[test]
    fn unknown_and_advertisement_only_fail_closed() {
        for caps in [
            Capabilities::UNKNOWN,
            Capabilities {
                identification: Identification::AdvertisementHint,
                ..strip()
            },
        ] {
            assert_eq!(
                plan_frame(&caps, &[R; 4], 3, Fallback::DominantUniform),
                Err(PlanError::UnknownDevice)
            );
        }
    }
    #[test]
    fn correct_strip_keeps_exact_pixels() {
        let frame = [R, B, B, R];
        assert_eq!(
            plan_frame(&strip(), &frame, 3, Fallback::Reject),
            Ok(FramePlan::Pixels {
                pixels: frame.to_vec(),
                brightness: 3
            })
        );
    }
    #[test]
    fn uniform_fast_path_preserves_color_and_brightness() {
        assert_eq!(
            plan_frame(&strip(), &[R; 4], 3, Fallback::Reject),
            Ok(FramePlan::Uniform {
                color: R,
                brightness: 3,
                degraded: false
            })
        );
    }
    #[test]
    fn wrong_length_never_resamples_or_falls_back() {
        assert_eq!(
            plan_frame(&strip(), &[R, B], 3, Fallback::DominantUniform),
            Err(PlanError::GeometryMismatch)
        );
    }
    #[test]
    fn uniform_only_rejects_patterns_by_default() {
        assert_eq!(
            plan_frame(&uniform(), &[R, B], 3, Fallback::Reject),
            Err(PlanError::UnsupportedFrame)
        );
    }
    #[test]
    fn fallback_explicit_preserves_existing_color_and_marks_degradation() {
        assert_eq!(
            plan_frame(&uniform(), &[R, B, B], 3, Fallback::DominantUniform),
            Ok(FramePlan::Uniform {
                color: B,
                brightness: 3,
                degraded: true
            })
        );
        assert_eq!(
            plan_frame(&uniform(), &[R, B], 3, Fallback::DominantUniform),
            Ok(FramePlan::Uniform {
                color: R,
                brightness: 3,
                degraded: true
            })
        );
    }
    #[test]
    fn rejects_bad_brightness_and_unsupported_brightness() {
        for b in [0, 101, 255] {
            assert_eq!(
                plan_frame(&strip(), &[R; 4], b, Fallback::Reject),
                Err(PlanError::InvalidFrame)
            );
        }
        let c = Capabilities {
            brightness: false,
            ..uniform()
        };
        assert_eq!(
            plan_frame(&c, &[R], 3, Fallback::Reject),
            Err(PlanError::BrightnessUnsupported)
        );
    }
    #[test]
    fn matrix_needs_distinct_layout_adapter() {
        let c = Capabilities {
            protocol: ProtocolFamily::Ipixel,
            geometry: Geometry::Matrix {
                width: 2,
                height: 2,
            },
            ..strip()
        };
        assert_eq!(
            plan_frame(&c, &[R, B, R, B], 3, Fallback::DominantUniform),
            Err(PlanError::GeometryMismatch)
        );
    }
    #[test]
    fn a_gatt_response_is_not_application_ack() {
        assert!(!uniform().can_use_reply_for_timing(ReplyKind::GattWriteResponse, true));
        assert!(!strip().can_use_reply_for_timing(ReplyKind::GattWriteResponse, true));
        assert!(!strip().can_use_reply_for_timing(ReplyKind::DeviceProtocolAck, false));
        assert!(strip().can_use_reply_for_timing(ReplyKind::DeviceProtocolAck, true));
    }
}
