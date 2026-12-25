//! Pure advertisement hints for a future explicit device picker.
//! No advertisement, name or UUID alone authorizes a write. A driver must
//! verify the protocol and capabilities independently before use.
use crate::capabilities::ProtocolFamily;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum HintBasis {
    NamePrefix,
    ManufacturerPrefix,
}
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ProtocolHint {
    pub family: ProtocolFamily,
    pub basis: Vec<HintBasis>,
}
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Assessment {
    Unknown,
    Hint(ProtocolHint),
    Ambiguous(Vec<ProtocolHint>),
}

/// Borrowed evidence only. No address, device-specific identifier or raw advert
/// is retained by this helper, and service UUID similarity is not used as proof.
pub struct Advertisement<'a> {
    pub name: Option<&'a str>,
    pub manufacturer_data: &'a [(u16, &'a [u8])],
}

/// Advisory prefixes documented by the reference implementations in
/// docs/ble-capability-roadmap.md. An unknown iDeal variant must remain unknown
/// until a separate descriptor/firmware check; this does not choose TYPE1/TYPE2.
pub fn assess(adv: Advertisement<'_>) -> Assessment {
    let mut ideal = Vec::new();
    let mut generic = Vec::new();
    if let Some(name) = adv.name.filter(|s| s.is_ascii() && s.len() <= 128) {
        let n = name.to_ascii_uppercase();
        if ["ISP-", "IDL-", "ULK-"].iter().any(|p| n.starts_with(p)) {
            ideal.push(HintBasis::NamePrefix);
        }
        if ["TRIONES:", "LEDBLE-", "LEDBLUE-", "QHM-", "DREAM~"]
            .iter()
            .any(|p| n.starts_with(p))
        {
            generic.push(HintBasis::NamePrefix);
        }
    }
    if adv.manufacturer_data.iter().any(|(id, bytes)| {
        (*id == 0x5254 && bytes.starts_with(&[0x00, 0x61]))
            || (*id == 0x05d6 && bytes.starts_with(b"AT"))
    }) {
        ideal.push(HintBasis::ManufacturerPrefix);
    }
    let mut hints = Vec::new();
    if !ideal.is_empty() {
        hints.push(ProtocolHint {
            family: ProtocolFamily::Ideal,
            basis: ideal,
        });
    }
    if !generic.is_empty() {
        hints.push(ProtocolHint {
            family: ProtocolFamily::GenericRgbBle,
            basis: generic,
        });
    }
    match hints.len() {
        0 => Assessment::Unknown,
        1 => Assessment::Hint(hints.remove(0)),
        _ => Assessment::Ambiguous(hints),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn no_name_or_unrelated_devices_are_unknown() {
        for n in [
            None,
            Some("Headphones"),
            Some("LED"),
            Some("iPixel unknown"),
        ] {
            assert_eq!(
                assess(Advertisement {
                    name: n,
                    manufacturer_data: &[]
                }),
                Assessment::Unknown
            );
        }
    }
    #[test]
    fn known_name_is_a_hint_only() {
        assert_eq!(
            assess(Advertisement {
                name: Some("LEDBLE-example"),
                manufacturer_data: &[]
            }),
            Assessment::Hint(ProtocolHint {
                family: ProtocolFamily::GenericRgbBle,
                basis: vec![HintBasis::NamePrefix]
            })
        );
    }
    #[test]
    fn documented_ideal_advert_prefix_without_name_is_hint() {
        assert_eq!(
            assess(Advertisement {
                name: None,
                manufacturer_data: &[(0x5254, &[0x00, 0x61, 0x10])]
            }),
            Assessment::Hint(ProtocolHint {
                family: ProtocolFamily::Ideal,
                basis: vec![HintBasis::ManufacturerPrefix]
            })
        );
    }
    #[test]
    fn wrong_preamble_does_not_classify() {
        assert_eq!(
            assess(Advertisement {
                name: None,
                manufacturer_data: &[(0x5254, &[0x01, 0x61]), (0x05d6, b"AX")]
            }),
            Assessment::Unknown
        );
    }
    #[test]
    fn overlapping_signals_do_not_choose_a_driver() {
        assert!(matches!(
            assess(Advertisement {
                name: Some("Triones:example"),
                manufacturer_data: &[(0x05d6, b"ATtest")]
            }),
            Assessment::Ambiguous(_)
        ));
    }
    #[test]
    fn two_hints_are_still_one_unverified_family() {
        assert_eq!(
            assess(Advertisement {
                name: Some("ISP-example"),
                manufacturer_data: &[(0x05d6, b"ATtest")]
            }),
            Assessment::Hint(ProtocolHint {
                family: ProtocolFamily::Ideal,
                basis: vec![HintBasis::NamePrefix, HintBasis::ManufacturerPrefix]
            })
        );
    }
}
