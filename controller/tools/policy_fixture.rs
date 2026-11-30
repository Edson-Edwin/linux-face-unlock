//! Test-only seam. Never linked into the production native executable.
use howdy_native_controller::{Descriptor, matches, minimum_distance};
use std::io::{self, Read};
fn main() {
    let mut input = String::new();
    io::stdin()
        .take(32 * 1024 * 1024)
        .read_to_string(&mut input)
        .unwrap();
    let rows: Vec<Vec<f64>> = serde_json::from_str(&input).unwrap();
    let zero: Descriptor = [0.0; 128];
    let output: Vec<_> = rows
        .into_iter()
        .map(|row| {
            let vector: Descriptor = row.try_into().expect("128 components required");
            serde_json::json!({"distance": minimum_distance(&vector, &[zero]),
                          "matches": matches(&vector, &[zero], 0.35)})
        })
        .collect();
    println!("{}", serde_json::to_string(&output).unwrap());
}
