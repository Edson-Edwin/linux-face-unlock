//! Decode bounded enrollment records straight into the representation used for matching.
use crate::{Descriptor, Error, MAX_ENCODINGS, MAX_MODEL_BYTES};
use serde_core::de::{DeserializeSeed, Deserializer, Error as _, MapAccess, SeqAccess, Visitor};
use std::fmt;

pub fn parse_models(bytes: &[u8]) -> Result<Vec<Descriptor>, Error> {
    if bytes.is_empty() || bytes.len() > MAX_MODEL_BYTES {
        return Err(Error::Model);
    }
    let mut decoder = serde_json::Deserializer::from_slice(bytes);
    let mut output = Vec::new();
    decoder
        .deserialize_seq(Models(&mut output))
        .map_err(|_| Error::Model)?;
    decoder.end().map_err(|_| Error::Model)?;
    Ok(output)
}

struct Models<'a>(&'a mut Vec<Descriptor>);

impl<'de> Visitor<'de> for Models<'_> {
    type Value = ();

    fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("a nonempty array of enrollments")
    }

    fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<(), A::Error> {
        while seq.next_element_seed(Enrollment(self.0))?.is_some() {}
        if self.0.is_empty() {
            return Err(A::Error::custom("empty enrollment"));
        }
        Ok(())
    }
}

struct Enrollment<'a>(&'a mut Vec<Descriptor>);

impl<'de> DeserializeSeed<'de> for Enrollment<'_> {
    type Value = ();
    fn deserialize<D: Deserializer<'de>>(self, de: D) -> Result<(), D::Error> {
        if self.0.len() == MAX_ENCODINGS {
            return Err(D::Error::custom("too many encodings"));
        }
        de.deserialize_map(self)
    }
}

impl<'de> Visitor<'de> for Enrollment<'_> {
    type Value = ();

    fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("an enrollment object")
    }

    fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<(), A::Error> {
        let original_len = self.0.len();
        while let Some(key) = map.next_key::<String>()? {
            if key == "data" {
                if self.0.len() != original_len {
                    return Err(A::Error::duplicate_field("data"));
                }
                map.next_value_seed(Rows(self.0))?;
            } else {
                // Retain serde_json's numeric and nesting checks for legacy metadata.
                map.next_value::<serde_json::Value>()?;
            }
        }
        if self.0.len() == original_len {
            return Err(A::Error::missing_field("data"));
        }
        Ok(())
    }
}

struct Rows<'a>(&'a mut Vec<Descriptor>);

impl<'de> DeserializeSeed<'de> for Rows<'_> {
    type Value = ();
    fn deserialize<D: Deserializer<'de>>(self, de: D) -> Result<(), D::Error> {
        de.deserialize_seq(self)
    }
}

impl<'de> Visitor<'de> for Rows<'_> {
    type Value = ();

    fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("a nonempty array of face descriptors")
    }

    fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<(), A::Error> {
        let previous = self.0.len();
        while self.0.len() < MAX_ENCODINGS {
            let Some(row) = seq.next_element_seed(Row)? else {
                break;
            };
            self.0.push(row);
        }
        if self.0.len() == previous {
            return Err(A::Error::custom("empty descriptor group"));
        }
        // serde_json checks the closing bracket when this visitor returns,
        // rejecting extra descriptors at the limit without decoding them.
        Ok(())
    }
}

struct Row;

impl<'de> DeserializeSeed<'de> for Row {
    type Value = Descriptor;
    fn deserialize<D: Deserializer<'de>>(self, de: D) -> Result<Self::Value, D::Error> {
        de.deserialize_seq(self)
    }
}

impl<'de> Visitor<'de> for Row {
    type Value = Descriptor;

    fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("128 finite descriptor components")
    }

    fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Descriptor, A::Error> {
        let mut descriptor = [0.0; 128];
        for value in &mut descriptor {
            *value = seq
                .next_element::<f64>()?
                .ok_or_else(|| A::Error::custom("short descriptor"))?;
            if !value.is_finite() {
                return Err(A::Error::custom("nonfinite descriptor component"));
            }
        }
        Ok(descriptor)
    }
}
