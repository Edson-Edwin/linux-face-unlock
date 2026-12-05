use sha2::{Digest, Sha256};
use std::env;
use std::fs::{self, File};
use std::io::{self, Read, Write};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use tempfile::NamedTempFile;

struct Model {
    name: &'static str,
    size: u64,
    digest: &'static str,
}

const MODELS: [Model; 2] = [
    Model {
        name: "shape_predictor_5_face_landmarks.dat",
        size: 9_150_489,
        digest: "c4b1e9804792707d3a405c2c16a80a20269e6675021f64a41d30fffafbc41888",
    },
    Model {
        name: "dlib_face_recognition_resnet_model_v1.dat",
        size: 22_466_066,
        digest: "55533b28a95800a551ba546ba62fe69625c7e95a7061c338adffead08719da30",
    },
];

// Hash the same bytes we stage, with a fixed memory ceiling even for invalid input.
fn verify(input: impl Read, mut output: impl Write, model: &Model) -> io::Result<bool> {
    let mut reader = input.take(model.size + 1);
    let mut digest = Sha256::new();
    let mut total = 0;
    let mut buffer = [0; 65536];
    loop {
        let count = reader.read(&mut buffer)?;
        if count == 0 {
            break;
        }
        total += count as u64;
        if total > model.size {
            return Ok(false);
        }
        digest.update(&buffer[..count]);
        output.write_all(&buffer[..count])?;
    }
    Ok(total == model.size && format!("{:x}", digest.finalize()) == model.digest)
}

fn unpack(archive: &Path, dest: &Path, model: &Model) -> io::Result<()> {
    let temporary = tempfile::tempdir_in(dest.parent().unwrap())?;
    let staged = temporary.path().join("model");
    let output = File::create_new(&staged)?;
    let mut decoder = Command::new("/usr/bin/bzip2")
        .args(["-dc"])
        .stdin(File::open(archive)?)
        .stdout(Stdio::piped())
        .spawn()?;
    let verified = verify(decoder.stdout.take().unwrap(), output, model);
    if !matches!(verified, Ok(true)) {
        let _ = decoder.kill();
    }
    let status = decoder.wait()?;
    if !verified? || !status.success() {
        return Err(io::Error::other(format!(
            "Model verification failed for {}",
            model.name
        )));
    }
    fs::rename(staged, dest)?;
    Ok(())
}

fn fetch(dir: &Path, model: &Model) -> io::Result<()> {
    let dest = dir.join(model.name);
    match File::open(&dest) {
        Ok(file) => {
            if file.metadata()?.len() == model.size && verify(file, io::sink(), model)? {
                println!("Already verified {}", model.name);
                return Ok(());
            }
        }
        Err(e) if e.kind() == io::ErrorKind::NotFound => {}
        Err(e) => return Err(e),
    }

    let archive = NamedTempFile::new_in(dir)?;
    let status = Command::new("/usr/bin/curl")
        .args([
            "-q",
            "--fail",
            "--silent",
            "--show-error",
            "--location",
            "--proto",
            "=https",
            "--proto-redir",
            "=https",
            "--connect-timeout",
            "45",
            "--speed-limit",
            "1",
            "--speed-time",
            "45",
            "--max-filesize",
            "33554432",
        ])
        .arg(format!("https://dlib.net/files/{}.bz2", model.name))
        .stdout(archive.reopen()?)
        .status()?;
    if !status.success() {
        return Err(io::Error::other(format!(
            "Download failed for {}",
            model.name
        )));
    }
    unpack(archive.path(), &dest, model)?;
    println!("Verified {}", model.name);
    Ok(())
}

fn main() -> io::Result<()> {
    let mut args = env::args_os().skip(1);
    let dir = match (args.next(), args.next(), args.next()) {
        (Some(flag), None, None) if flag == "--help" || flag == "-h" => {
            println!("Usage: facelock-fetch-weights [--output-dir DIR]");
            return Ok(());
        }
        (None, None, None) => env::current_dir()?.join("weights"),
        (Some(flag), Some(dir), None) if flag == "--output-dir" => PathBuf::from(dir),
        _ => {
            return Err(io::Error::other(
                "Usage: facelock-fetch-weights [--output-dir DIR]",
            ));
        }
    };
    fs::create_dir_all(&dir)?;
    for model in &MODELS {
        fetch(&dir, model)?;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    const FIXTURE: Model = Model {
        name: "test.dat",
        size: 3,
        digest: "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
    };

    #[test]
    fn only_publish_a_complete_verified_model() {
        let dir = tempfile::tempdir().unwrap();
        let dest = dir.path().join(FIXTURE.name);
        let archive = dir.path().join("compressed");
        let input = dir.path().join("plain");
        fs::write(&dest, b"existing").unwrap();
        for bytes in [b"ab".as_slice(), b"abcd", b"xyz", b"abc"] {
            fs::write(&input, bytes).unwrap();
            let result = Command::new("/usr/bin/bzip2")
                .arg("-c")
                .arg(&input)
                .output()
                .unwrap();
            assert!(result.status.success());
            fs::write(&archive, &result.stdout).unwrap();
            assert_eq!(unpack(&archive, &dest, &FIXTURE).is_ok(), bytes == b"abc");
            if bytes != b"abc" {
                assert_eq!(fs::read(&dest).unwrap(), b"existing");
            }
        }
        assert_eq!(fs::read(&dest).unwrap(), b"abc");
        // A corrupt compressed stream must fail even if the decoder emitted data.
        fs::write(&dest, b"existing").unwrap();
        let mut damaged = fs::read(&archive).unwrap();
        damaged.truncate(damaged.len() - 4);
        fs::write(&archive, damaged).unwrap();
        assert!(unpack(&archive, &dest, &FIXTURE).is_err());
        assert_eq!(fs::read(dest).unwrap(), b"existing");
    }
}
