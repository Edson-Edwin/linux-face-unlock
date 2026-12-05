//! Authentication policy only. No camera access or enrolled data in the tests.
use std::collections::{BTreeMap, BTreeSet};

pub const MAX_MODEL_BYTES: usize = 5 * 1024 * 1024;
pub const MAX_ENCODINGS: usize = 1024;
pub type Descriptor = [f64; 128];
// NumPy uses a different positive-term reduction order. For a candidate near
// the permitted threshold <= 0.5, the squared sum is <= 0.25. The standard
// gamma_127 bound (127*2^-53 / (1-127*2^-53)) makes sequential-sum L2 error
// < 4e-15, including square/sqrt rounding. Both implementations use the same
// f64 component subtraction. 1e-12 comfortably covers their combined error;
// it only narrows acceptance, and never increases the configured threshold.
pub const DISTANCE_ROUNDOFF_GUARD: f64 = 1e-12;

#[derive(Debug, PartialEq)]
pub enum Error {
    Configuration,
    UnsupportedConfiguration,
    Model,
    Username,
}

#[derive(Debug, PartialEq)]
pub struct Config {
    pub device: String,
    pub require_tpm: bool,
    pub require_head_turn: bool,
    pub width: i32,
    pub height: i32,
    pub fps: i32,
    pub max_height: f64,
    pub dark_threshold: f64,
    pub threshold: f64,
    pub timeout_seconds: u32,
}

fn boolean(value: &str) -> Result<bool, Error> {
    match value.trim().to_ascii_lowercase().as_str() {
        "true" | "yes" | "on" | "1" => Ok(true),
        "false" | "no" | "off" | "0" => Ok(false),
        _ => Err(Error::Configuration),
    }
}

impl Config {
    pub fn parse(input: &str) -> Result<Self, Error> {
        if input.len() > 65536 {
            return Err(Error::Configuration);
        }
        let mut section = String::new();
        let mut values = BTreeMap::new();
        let mut sections = BTreeSet::new();
        let mut previous_key = String::new();
        let mut previous_indent = 0;
        for line in input.lines() {
            let trimmed = line.trim();
            if trimmed.is_empty() || trimmed.starts_with('#') || trimmed.starts_with(';') {
                continue;
            }
            // ConfigParser compares the indentation of an option to the next
            // line. Equally indented options remain separate, including any
            // security setting that follows multiline rubberstamp rules.
            let indent = line.chars().take_while(|c| c.is_whitespace()).count();
            if !previous_key.is_empty() && indent > previous_indent {
                if previous_key == "rubberstamps.stamp_rules" {
                    continue;
                }
                return Err(Error::Configuration);
            }
            if trimmed.starts_with('[') {
                if !trimmed.ends_with(']') {
                    return Err(Error::Configuration);
                }
                section = trimmed[1..trimmed.len() - 1].to_owned();
                // ConfigParser has case-sensitive sections and DEFAULT
                // inheritance. We implement neither aliases nor inheritance;
                // rejecting those forms avoids silently skipping policy.
                if section.eq_ignore_ascii_case("default")
                    || section != section.to_ascii_lowercase()
                    || section.is_empty()
                    || !sections.insert(section.clone())
                {
                    return Err(Error::Configuration);
                }
                previous_key.clear();
                continue;
            }
            let Some((key, value)) = trimmed.split_once(['=', ':']) else {
                return Err(Error::Configuration);
            };
            if section.is_empty() || key.trim().is_empty() {
                return Err(Error::Configuration);
            }
            let key = format!("{}.{}", section, key.trim().to_ascii_lowercase());
            if values
                .insert(key.clone(), value.trim().to_owned())
                .is_some()
            {
                return Err(Error::Configuration);
            }
            previous_key = key;
            previous_indent = indent;
        }
        let get = |key: &str, default: &str| {
            values
                .get(key)
                .cloned()
                .unwrap_or_else(|| default.to_owned())
        };
        for (key, default) in [
            ("core.disabled", "false"),
            ("core.use_cnn", "false"),
            ("video.force_mjpeg", "false"),
            ("rubberstamps.enabled", "false"),
            ("snapshots.save_failed", "false"),
            ("snapshots.save_successful", "false"),
        ] {
            if boolean(&get(key, default))? {
                return Err(Error::UnsupportedConfiguration);
            }
        }
        if get("video.recording_plugin", "opencv") != "opencv"
            || get("video.rotate", "0") != "0"
            || get("video.exposure", "-1") != "-1"
        {
            return Err(Error::UnsupportedConfiguration);
        }
        let integer = |key: &str, default: &str| {
            get(key, default)
                .parse::<i32>()
                .map_err(|_| Error::Configuration)
        };
        let float = |key: &str, default: &str| {
            let value = get(key, default)
                .parse::<f64>()
                .map_err(|_| Error::Configuration)?;
            if value.is_finite() {
                Ok(value)
            } else {
                Err(Error::Configuration)
            }
        };
        let device = get("video.device_path", "");
        if !device.starts_with("/dev/") || device.contains('\0') {
            return Err(Error::Configuration);
        }
        let width = integer("video.frame_width", "-1")?;
        let height = integer("video.frame_height", "-1")?;
        let fps = integer("video.device_fps", "0")?;
        if !(-1..=4096).contains(&width)
            || !(-1..=4096).contains(&height)
            || width == 0
            || height == 0
            || !(-1..=120).contains(&fps)
        {
            return Err(Error::Configuration);
        }
        let max_height = float("video.max_height", "320")?;
        let dark_threshold = float("video.dark_threshold", "60")?;
        let threshold = float("video.certainty", "3.5")? / 10.0;
        let timeout = integer("video.timeout", "4")?;
        if !(1.0..=2048.0).contains(&max_height)
            || !(0.0..=100.0).contains(&dark_threshold)
            || threshold <= 0.0
            || threshold > 0.5
            || !(1..=60).contains(&timeout)
        {
            return Err(Error::Configuration);
        }
        if values.keys().any(|key| {
            key.starts_with("security.")
                && key != "security.template_protection"
                && key != "security.liveness"
        }) {
            return Err(Error::UnsupportedConfiguration);
        }
        let require_tpm = match get("security.template_protection", "plain").as_str() {
            "plain" => false,
            "tpm2" => true,
            _ => return Err(Error::UnsupportedConfiguration),
        };
        let require_head_turn = match get("security.liveness", "off").as_str() {
            "off" => false,
            "head-turn" => true,
            _ => return Err(Error::UnsupportedConfiguration),
        };
        Ok(Self {
            device,
            require_tpm,
            require_head_turn,
            width,
            height,
            fps,
            max_height,
            dark_threshold,
            threshold,
            timeout_seconds: timeout as u32,
        })
    }
}

pub fn validate_username(username: &str) -> Result<(), Error> {
    if username.is_empty()
        || username.len() > 256
        || username == "."
        || username == ".."
        || username.starts_with('-')
        || !username
            .bytes()
            .all(|c| c.is_ascii_alphanumeric() || b"._-".contains(&c))
    {
        return Err(Error::Username);
    }
    Ok(())
}

mod models;
pub use models::parse_models;

pub fn minimum_distance(candidate: &Descriptor, enrolled: &[Descriptor]) -> Option<f64> {
    if !candidate.iter().all(|x| x.is_finite()) || enrolled.is_empty() {
        return None;
    }
    let mut closest = f64::INFINITY;
    for reference in enrolled {
        if !reference.iter().all(|x| x.is_finite()) {
            return None;
        }
        let distance = candidate
            .iter()
            .zip(reference)
            .map(|(a, b)| {
                let delta = a - b;
                delta * delta
            })
            .sum::<f64>()
            .sqrt();
        if !distance.is_finite() {
            return None;
        }
        closest = closest.min(distance);
    }
    Some(closest)
}

pub fn matches(candidate: &Descriptor, enrolled: &[Descriptor], threshold: f64) -> bool {
    if !threshold.is_finite() || threshold <= 0.0 || threshold > 0.5 {
        return false;
    }
    // Minimum-first preserves Python's zero-distance rejection even when
    // another enrolled template has a positive distance below the threshold.
    minimum_distance(candidate, enrolled)
        .is_some_and(|closest| closest > 0.0 && closest + DISTANCE_ROUNDOFF_GUARD < threshold)
}

#[cfg(test)]
mod tests {
    use super::*;
    const CONFIG: &str = "[core]\nuse_cnn=false\n[video]\ndevice_path=/dev/video2\ncertainty=3.5\ndark_threshold=100\n[rubberstamps]\nenabled=false\nstamp_rules=\n  nod 5s failsafe\n";

    #[test]
    fn standalone_security_policy_is_explicit() {
        let config = Config::parse(CONFIG).unwrap();
        assert!(!config.require_head_turn && !config.require_tpm);
        let config = Config::parse(&format!(
            "{CONFIG}[security]\nliveness=head-turn\ntemplate_protection=tpm2"
        ))
        .unwrap();
        assert!(config.require_head_turn && config.require_tpm);
        for invalid in [
            "liveness=maybe",
            "template_protection=auto",
            "livenesss=head-turn",
        ] {
            assert!(Config::parse(&format!("{CONFIG}[security]\n{invalid}")).is_err());
        }
    }

    #[test]
    fn current_policy() {
        let c = Config::parse(CONFIG).unwrap();
        assert_eq!(c.threshold, 0.35);
        assert_eq!(c.max_height, 320.0);
        assert_eq!(c.timeout_seconds, 4);
        assert_eq!(c.fps, 0);
    }
    #[test]
    fn unsupported_features_fail_closed() {
        for (old, new) in [
            ("use_cnn=false", "use_cnn=true"),
            ("enabled=false", "enabled=true"),
        ] {
            assert_eq!(
                Config::parse(&CONFIG.replace(old, new)),
                Err(Error::UnsupportedConfiguration)
            );
        }
        for option in [
            "rotate=1",
            "exposure=4",
            "force_mjpeg=true",
            "recording_plugin=ffmpeg",
        ] {
            assert!(Config::parse(&CONFIG.replace("certainty=3.5", option)).is_err());
        }
        assert!(
            Config::parse(&(CONFIG.to_owned() + "\n[snapshots]\nsave_successful=true")).is_err()
        );
        assert_eq!(
            Config::parse(&CONFIG.replace("use_cnn=false", "use_cnn=false\ndisabled=true")),
            Err(Error::UnsupportedConfiguration)
        );
    }
    #[test]
    fn malformed_config() {
        for value in ["NaN", "inf", "-1", "0", "5.1"] {
            assert!(
                Config::parse(&CONFIG.replace("certainty=3.5", &format!("certainty={value}")))
                    .is_err()
            );
        }
        assert!(
            Config::parse(&CONFIG.replace("certainty=3.5", "certainty=3.5\ncertainty=4")).is_err()
        );
        assert!(Config::parse(&CONFIG.replace("use_cnn=false", "use_cnn=maybe")).is_err());
        assert!(Config::parse(&(CONFIG.to_owned() + "\n[video]\ntimeout=1")).is_err());
        assert!(Config::parse("[video]\ndevice_path=/tmp/file").is_err());
    }
    #[test]
    fn username_cannot_escape_model_directory() {
        for name in [
            "", ".", "..", "../root", "/root", "a/b", "a\0b", "--help", "a b",
        ] {
            assert!(validate_username(name).is_err());
        }
        for name in ["user", "test-user", "user.name", "_service", "user123"] {
            assert!(validate_username(name).is_ok());
        }
    }
    fn model(values: Vec<serde_json::Value>) -> Vec<u8> {
        serde_json::to_vec(&serde_json::json!([{"data":[values],"label":"synthetic"}])).unwrap()
    }
    #[test]
    fn model_shape_and_numbers() {
        let good = vec![serde_json::json!(0.1); 128];
        assert_eq!(parse_models(&model(good.clone())).unwrap().len(), 1);
        assert!(parse_models(&model(good[..127].to_vec())).is_err());
        let mut invalid = good;
        invalid[0] = serde_json::json!("0.1");
        assert!(parse_models(&model(invalid)).is_err());
        for invalid in [
            b"[]".as_slice(),
            b"{}",
            b"[{\"data\":[]}]",
            b"[{\"data\":[[NaN]]}]",
        ] {
            assert!(parse_models(invalid).is_err());
        }
        assert!(parse_models(&vec![b' '; MAX_MODEL_BYTES + 1]).is_err());
    }
    #[test]
    fn ambiguous_template_data_is_rejected() {
        let row = serde_json::to_string(&vec![0.125; 128]).unwrap();
        let duplicate = format!(r#"[{{"data":[{row}],"data":[{row}]}}]"#);
        assert_eq!(parse_models(duplicate.as_bytes()), Err(Error::Model));
    }
    #[test]
    fn template_streaming_preserves_values_and_record_order() {
        let components = ["-0.0", "0.10000000000000002", "-1e-200", "3", "0.175"];
        let values: Vec<_> = components.iter().copied().cycle().take(128).collect();
        let row = format!("[{}]", values.join(","));
        let second = serde_json::to_string(&vec![0.25; 128]).unwrap();
        let input = format!(
            r#"[{{"label":"one","data":[{row}],"meta":[{{"id":3}}]}},{{"data":[{second},{row}]}}]"#
        );
        let parsed = parse_models(input.as_bytes()).unwrap();
        assert_eq!(parsed.len(), 3);
        assert_eq!(parsed[1], [0.25; 128]);
        for actual in [&parsed[0], &parsed[2]] {
            for (value, token) in actual.iter().zip(&values) {
                let legacy: serde_json::Value = serde_json::from_str(token).unwrap();
                assert_eq!(value.to_bits(), legacy.as_f64().unwrap().to_bits());
            }
        }
        let overlong = format!(r#"[{{"data":[[{},0]]}}]"#, values.join(","));
        assert!(parse_models(overlong.as_bytes()).is_err());
        let extra = format!("{input} []");
        assert!(parse_models(extra.as_bytes()).is_err());
        let invalid_metadata = format!(r#"[{{"data":[{row}],"id":1e999}}]"#);
        assert!(parse_models(invalid_metadata.as_bytes()).is_err());
    }

    #[test]
    fn template_count_is_bounded_across_records() {
        let row = serde_json::to_string(&vec![0; 128]).unwrap();
        let rows = vec![row.as_str(); MAX_ENCODINGS - 1].join(",");
        let exact = format!(r#"[{{"data":[{row}]}},{{"data":[{rows}]}}]"#);
        assert_eq!(parse_models(exact.as_bytes()).unwrap().len(), MAX_ENCODINGS);
        let too_many = format!(r#"[{{"data":[{row}]}},{{"data":[{rows},{row}]}}]"#);
        assert!(parse_models(too_many.as_bytes()).is_err());
        let extra_group = format!(r#"[{{"data":[{rows},{row}]}},{{"data":[{row}]}}]"#);
        assert!(parse_models(extra_group.as_bytes()).is_err());
    }
    #[test]
    fn zero_closest_cannot_be_bypassed_by_another_reference() {
        let zero = [0.0; 128];
        let mut nearby = zero;
        nearby[0] = 0.1;
        assert!(!matches(&zero, &[zero, nearby], 0.35));
        assert!(!matches(&zero, &[nearby, zero], 0.35));
        assert!(matches(&zero, &[nearby], 0.35));
        let mut invalid = zero;
        invalid[0] = f64::NAN;
        assert!(!matches(&zero, &[nearby, invalid], 0.35));
    }
    #[test]
    fn defaults_and_section_case_cannot_bypass_policy() {
        for name in ["DEFAULT", "default", "DeFaUlT"] {
            assert!(Config::parse(&format!("[{name}]\nenabled=true\n{CONFIG}")).is_err());
        }
        for name in ["CORE", "Core", "Video", "Rubberstamps"] {
            let section = name.to_ascii_lowercase();
            assert!(
                Config::parse(&CONFIG.replace(&format!("[{section}]"), &format!("[{name}]")))
                    .is_err()
            );
        }
    }
    #[test]
    fn indented_options_after_rules_are_checked() {
        let cfg = "[video]\ndevice_path=/dev/video0\n[rubberstamps]\n  stamp_rules=\n    nod 5s failsafe\n";
        for enabled in ["  enabled=true", "  ENABLED: on", "enabled=yes"] {
            assert_eq!(
                Config::parse(&format!("{cfg}{enabled}\n")),
                Err(Error::UnsupportedConfiguration)
            );
        }
        assert!(Config::parse(&format!("{cfg}  enabled=false\n")).is_ok());
        assert!(Config::parse(&format!("{cfg}  enabled=false\n    ignored=1\n")).is_err());
    }
    #[test]
    fn upper_boundary_roundoff_fails_closed() {
        let zero = [0.0; 128];
        let mut candidate = zero;
        candidate[0] = 0.35 - DISTANCE_ROUNDOFF_GUARD / 2.0;
        assert!(!matches(&candidate, &[zero], 0.35));
        candidate[0] = 0.35 - DISTANCE_ROUNDOFF_GUARD * 2.0;
        assert!(matches(&candidate, &[zero], 0.35));
    }
    #[test]
    fn strict_threshold_and_finite_values() {
        let reference = [0.0; 128];
        let mut candidate = reference;
        assert!(!matches(&candidate, &[reference], 0.35));
        candidate[0] = 0.349;
        assert!(matches(&candidate, &[reference], 0.35));
        candidate[0] = 0.35;
        assert!(!matches(&candidate, &[reference], 0.35));
        candidate[0] = 0.351;
        assert!(!matches(&candidate, &[reference], 0.35));
        for value in [f64::NAN, f64::INFINITY, f64::NEG_INFINITY] {
            candidate[0] = value;
            assert!(!matches(&candidate, &[reference], 0.35));
        }
        candidate[0] = 0.1;
        assert!(!matches(&candidate, &[reference], f64::NAN));
        assert!(!matches(&candidate, &[], 0.35));
    }
}
