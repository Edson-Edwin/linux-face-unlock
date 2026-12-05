//! Standalone records sealed by systemd-creds for the original machine and account.
use howdy_native_controller::MAX_MODEL_BYTES;
use std::ffi::CString;
use std::io::{Read, Write};
use std::os::unix::process::CommandExt;
use std::process::{Command, Stdio};

const HEADER: &[u8] = b"FACELOCK-TPM2-V1\n";

// systemd authenticates this type ID with the ciphertext. Check it before
// decrypting so a host-only, null-key or system-scoped blob is never accepted.
// See CRED_AES256_GCM_BY_HOST_AND_TPM2_HMAC_{,WITH_PK_}SCOPED in creds-util.h.
fn tpm_credential(data: &[u8]) -> bool {
    let mut id = [0_u8; 16];
    let mut bits = 0_u32;
    let mut buffer = 0_u16;
    let mut offset = 0;
    for &c in data.iter().take(22) {
        let value = match c {
            b'A'..=b'Z' => c - b'A',
            b'a'..=b'z' => c - b'a' + 26,
            b'0'..=b'9' => c - b'0' + 52,
            b'+' => 62,
            b'/' => 63,
            _ => return false,
        };
        buffer = (buffer << 6) | u16::from(value);
        bits += 6;
        if bits >= 8 {
            bits -= 8;
            id[offset] = (buffer >> bits) as u8;
            offset += 1;
        }
    }
    offset == id.len()
        && matches!(
            u128::from_be_bytes(id),
            0xef4ac13679a9480ea7db68897f9f165d | 0xadbc4ca3efb64201ba881b6f2e4095ea
        )
}

pub fn decode(
    bytes: Vec<u8>,
    user: &str,
    required: bool,
    standalone: bool,
) -> Result<Vec<u8>, i32> {
    let Some(ciphertext) = bytes.strip_prefix(HEADER) else {
        return if required { Err(14) } else { Ok(bytes) };
    };
    if !standalone || !tpm_credential(ciphertext) {
        return Err(14);
    }
    let name = CString::new(user).map_err(|_| 14)?;
    // Use a numeric account when calling systemd-creds: "self" is a reserved selector.
    let mut account: libc::passwd = unsafe { std::mem::zeroed() };
    let mut result = std::ptr::null_mut();
    let mut buf = vec![0i8; 16384];
    if unsafe {
        libc::getpwnam_r(
            name.as_ptr(),
            &mut account,
            buf.as_mut_ptr(),
            buf.len(),
            &mut result,
        )
    } != 0
        || result.is_null()
        || account.pw_uid == 0
    {
        return Err(14);
    }
    let mut command = Command::new("/usr/bin/systemd-creds");
    command.args([
        "--no-ask-password",
        &format!("--uid={}", account.pw_uid),
        "--name=facelock-template",
        "decrypt",
        "-",
        "-",
    ]);
    command
        .env_clear()
        .env("LANG", "C")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null());
    let parent = unsafe { libc::getpid() };
    // The PAM worker's alarm or removal must also dispose of the decrypt helper.
    unsafe {
        command.pre_exec(move || {
            if libc::prctl(libc::PR_SET_PDEATHSIG, libc::SIGKILL, 0, 0, 0) != 0
                || libc::getppid() != parent
            {
                return Err(std::io::Error::other("parent unavailable"));
            }
            Ok(())
        });
    }
    let mut child = command.spawn().map_err(|_| 14)?;
    let plaintext = (|| {
        // systemd-creds authenticates and consumes the complete input before returning plaintext.
        child
            .stdin
            .take()
            .ok_or(14)?
            .write_all(ciphertext)
            .map_err(|_| 14)?;
        let mut plaintext = Vec::new();
        child
            .stdout
            .take()
            .ok_or(14)?
            .take(MAX_MODEL_BYTES as u64 + 1)
            .read_to_end(&mut plaintext)
            .map_err(|_| 14)?;
        if plaintext.is_empty() || plaintext.len() > MAX_MODEL_BYTES {
            return Err(14);
        }
        Ok(plaintext)
    })();
    if plaintext.is_err() {
        let _ = child.kill();
    }
    if !child.wait().map_err(|_| 14)?.success() {
        return Err(14);
    }
    plaintext
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn only_account_scoped_host_plus_tpm_types_qualify() {
        assert!(tpm_credential(b"70rBNnmpSA6n22iJf58WXQEA"));
        assert!(!tpm_credential(b"AAAAAAAAAAAAAAAAAAAAAAAA"));
        // systemd's scoped host-only credential type.
        assert!(!tpm_credential(b"VbntHThZT0OoMZ0uuzMqxgEA"));
        assert!(!tpm_credential(b"70rBNnmpSA6n22iJ"));
    }

    #[test]
    #[ignore = "run with tests/tpm-roundtrip.sh inside an isolated software TPM"]
    fn disposable_tpm_template() {
        let data = std::fs::read("/run/facelock-test/enrollment").unwrap();
        let result = decode(data, "nobody", true, true);
        if std::env::var_os("EXPECT_DENIAL").is_some() {
            assert!(result.is_err());
        } else {
            assert_eq!(result.unwrap(), b"[synthetic enrollment]");
        }
    }

    #[test]
    fn required_storage_never_uses_plaintext() {
        assert!(decode(b"[]".to_vec(), "test", true, true).is_err());
        assert_eq!(decode(b"[]".to_vec(), "test", false, true).unwrap(), b"[]");
        assert!(decode(HEADER.to_vec(), "test", true, true).is_err());
        let mut blob = HEADER.to_vec();
        blob.extend_from_slice(b"invalid");
        assert!(decode(blob, "test", false, false).is_err());
    }
}
