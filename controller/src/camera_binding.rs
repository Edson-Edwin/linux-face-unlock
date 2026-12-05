//! Standalone installations require the administrator-confirmed capture device.
use std::ffi::CString;
use std::fs::OpenOptions;
use std::io::{self, Read};
use std::os::unix::fs::{MetadataExt, OpenOptionsExt};
use std::path::Path;

fn invalid() -> io::Error {
    io::Error::new(io::ErrorKind::InvalidData, "unconfirmed camera")
}

fn parse(data: &str) -> io::Result<(CString, CString)> {
    let mut lines = data.lines();
    let path = lines.next().ok_or_else(invalid)?;
    let alias = path.strip_prefix("/dev/v4l/by-path/").ok_or_else(invalid)?;
    let id = lines.next().ok_or_else(invalid)?;
    let (port, index) = alias.rsplit_once("-video-index").ok_or_else(invalid)?;
    let id_fields: Vec<_> = id
        .strip_prefix("usb1:")
        .ok_or_else(invalid)?
        .split(':')
        .collect();
    if port.is_empty()
        || alias.len() > 255
        || alias.starts_with('.')
        || alias.contains('/')
        || !alias.bytes().all(|c| c.is_ascii_graphic())
        || index.is_empty()
        || !index.bytes().all(|c| c.is_ascii_digit())
        || id_fields.len() != 5
        || !id_fields.iter().all(|field| {
            !field.is_empty()
                && field.len() % 2 == 0
                && field
                    .bytes()
                    .all(|c| c.is_ascii_digit() || (b'a'..=b'f').contains(&c))
        })
        || lines.next().is_some()
    {
        return Err(invalid());
    }
    Ok((
        CString::new(path).map_err(|_| invalid())?,
        CString::new(id).map_err(|_| invalid())?,
    ))
}

pub fn load(config_path: &Path) -> io::Result<(CString, CString)> {
    let dir = config_path
        .parent()
        .ok_or_else(invalid)?
        .symlink_metadata()?;
    if !dir.is_dir() || dir.uid() != 0 || dir.mode() & 0o022 != 0 {
        return Err(invalid());
    }
    let file = OpenOptions::new()
        .read(true)
        .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
        .open(config_path.with_file_name("camera.binding"))?;
    let meta = file.metadata()?;
    if !meta.is_file() || meta.uid() != 0 || meta.mode() & 0o022 != 0 || meta.len() > 8192 {
        return Err(invalid());
    }
    let mut data = String::new();
    file.take(8193).read_to_string(&mut data)?;
    if data.len() > 8192 {
        return Err(invalid());
    }
    parse(&data)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn binding_has_one_stable_device_and_one_identity() {
        let good = "/dev/v4l/by-path/pci-0:14-usb-0:1.0-video-index0\nusb1:aa:bb:cc:dd:ee\n";
        assert!(parse(good).is_ok());
        for bad in [
            good.replace("by-path/", "by-path/../"),
            good.replace("usb1:", "other:"),
            format!("{good}extra\n"),
            good.replace("video-index0", "video-index"),
            good.replace("aa:bb:cc", "aa::cc"),
            good.replace("aa:bb:cc", "aa:bb"),
            good.replace("aa", "zz"),
        ] {
            assert!(parse(&bad).is_err());
        }
    }
}
