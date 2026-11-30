use howdy_native_controller::{Config, MAX_MODEL_BYTES, matches, parse_models, validate_username};
use std::ffi::{CString, c_char, c_void};
use std::fs::File;
use std::io::Read;
use std::path::Path;
use std::time::{Duration, Instant};

const CONFIG_PATH: &str = match option_env!("FACE_CONFIG") {
    Some(value) => value,
    None => "/usr/local/etc/howdy/config.ini",
};
const MODELS_DIR: &str = match option_env!("FACE_MODELS_DIR") {
    Some(value) => value,
    None => "/usr/local/etc/howdy/models",
};
const DLIB_DIR: &str = match option_env!("FACE_DLIB_DIR") {
    Some(value) => value,
    None => "/usr/local/share/dlib-data",
};

#[repr(C)]
struct Face {
    left: i32,
    top: i32,
    right: i32,
    bottom: i32,
    landmarks: [i32; 10],
    descriptor: [f64; 128],
}
#[repr(C)]
struct FrameResult {
    face_count: u32,
    flags: u32,
    width: i32,
    height: i32,
    darkness: f64,
    faces: [Face; 16],
}
// Keep the fixed ABI layout in lockstep with native/engine.h.
const _: () = assert!(std::mem::size_of::<Face>() == 1080);
const _: () = assert!(std::mem::size_of::<FrameResult>() == 17304);
unsafe extern "C" {
    fn nf_engine_create(
        hog: *const c_char,
        landmarks: *const c_char,
        encoder: *const c_char,
    ) -> *mut c_void;
    fn nf_engine_destroy(engine: *mut c_void);
    fn nf_camera_open(device: *const c_char, width: i32, height: i32, fps: i32) -> *mut c_void;
    fn nf_camera_destroy(camera: *mut c_void);
    fn nf_camera_process(
        camera: *mut c_void,
        engine: *mut c_void,
        max_height: f64,
        dark_threshold: f64,
        result: *mut FrameResult,
    ) -> i32;
    fn nf_abi_version() -> u32;
}

struct Engine(*mut c_void);
impl Drop for Engine {
    fn drop(&mut self) {
        unsafe {
            nf_engine_destroy(self.0);
        }
    }
}
struct Camera(*mut c_void);
impl Drop for Camera {
    fn drop(&mut self) {
        unsafe {
            nf_camera_destroy(self.0);
        }
    }
}

fn c_string(value: &str) -> Result<CString, i32> {
    CString::new(value).map_err(|_| 14)
}

fn read_bounded(path: &Path, limit: usize) -> std::io::Result<Vec<u8>> {
    let file = File::open(path)?;
    let metadata = file.metadata()?;
    if !metadata.is_file() || metadata.len() > limit as u64 {
        return Err(std::io::Error::other("invalid file"));
    }
    let mut bytes = Vec::with_capacity(metadata.len() as usize);
    file.take((limit + 1) as u64).read_to_end(&mut bytes)?;
    if bytes.len() > limit {
        return Err(std::io::Error::other("file exceeded bound"));
    }
    Ok(bytes)
}

fn guard(expected_parent: &str) -> Result<(), i32> {
    let parent = expected_parent.parse::<libc::pid_t>().map_err(|_| 14)?;
    if parent <= 1 {
        return Err(14);
    }
    unsafe {
        // Never leave a biometric core dump or a worker detached from PAM.
        let limit = libc::rlimit {
            rlim_cur: 0,
            rlim_max: 0,
        };
        if libc::prctl(libc::PR_SET_DUMPABLE, 0, 0, 0, 0) != 0
            || libc::setrlimit(libc::RLIMIT_CORE, &limit) != 0
            || libc::prctl(libc::PR_SET_PDEATHSIG, libc::SIGKILL, 0, 0, 0) != 0
            || libc::getppid() != parent
        {
            return Err(14);
        }
        if libc::signal(libc::SIGALRM, libc::SIG_DFL) == libc::SIG_ERR {
            return Err(14);
        }
        // Hard fail-closed watchdog also covers blocked native initialization.
        libc::alarm(20);
    }
    Ok(())
}

fn run() -> Result<(), i32> {
    let args: Vec<String> = std::env::args().collect();
    if args.len() != 3 {
        return Err(14);
    }
    guard(&args[2])?;
    validate_username(&args[1]).map_err(|_| 14)?;
    let config_bytes = read_bounded(Path::new(CONFIG_PATH), 65536).map_err(|_| 14)?;
    let config =
        Config::parse(std::str::from_utf8(&config_bytes).map_err(|_| 14)?).map_err(|_| 14)?;
    let model_path = Path::new(MODELS_DIR).join(format!("{}.dat", args[1]));
    let model_bytes = read_bounded(&model_path, MAX_MODEL_BYTES).map_err(|e| {
        if e.kind() == std::io::ErrorKind::NotFound {
            10
        } else {
            14
        }
    })?;
    let models = parse_models(&model_bytes).map_err(|_| 10)?;
    drop(model_bytes);
    drop(config_bytes);
    unsafe {
        libc::alarm(config.timeout_seconds + 12);
    }
    if unsafe { nf_abi_version() } != 1 {
        return Err(14);
    }
    // Bundle-relative standard detector lets the identical artifact be tested
    // before installation. The installed bundle is administrator-owned.
    let hog_path = match option_env!("FACE_HOG_PATH") {
        Some(path) => std::path::PathBuf::from(path),
        None => std::env::current_exe()
            .map_err(|_| 14)?
            .parent()
            .ok_or(14)?
            .join("frontal_face_detector.dat"),
    };
    let hog = c_string(&hog_path.to_string_lossy())?;
    let landmarks = c_string(
        &Path::new(DLIB_DIR)
            .join("shape_predictor_5_face_landmarks.dat")
            .to_string_lossy(),
    )?;
    let encoder = c_string(
        &Path::new(DLIB_DIR)
            .join("dlib_face_recognition_resnet_model_v1.dat")
            .to_string_lossy(),
    )?;
    let engine =
        Engine(unsafe { nf_engine_create(hog.as_ptr(), landmarks.as_ptr(), encoder.as_ptr()) });
    if engine.0.is_null() {
        return Err(14);
    }
    let device = c_string(&config.device)?;
    let camera =
        Camera(unsafe { nf_camera_open(device.as_ptr(), config.width, config.height, config.fps) });
    if camera.0.is_null() {
        return Err(14);
    }
    let start = Instant::now();
    let timeout = Duration::from_secs(config.timeout_seconds as u64);
    let mut valid_frames: u64 = 0;
    let mut dark_frames: u64 = 0;
    let mut result: FrameResult = unsafe { std::mem::zeroed() };
    loop {
        if start.elapsed() > timeout {
            return Err(if valid_frames == dark_frames { 13 } else { 11 });
        }
        let status = unsafe {
            nf_camera_process(
                camera.0,
                engine.0,
                config.max_height,
                config.dark_threshold,
                &mut result,
            )
        };
        if status != 0
            || result.face_count > 16
            || result.flags & !3 != 0
            || !result.darkness.is_finite()
        {
            return Err(14);
        }
        if start.elapsed() > timeout {
            return Err(if valid_frames == dark_frames { 13 } else { 11 });
        }
        if result.flags & 1 != 0 {
            continue;
        }
        valid_frames += 1;
        if result.flags & 2 != 0 {
            dark_frames += 1;
            continue;
        }
        if result.width <= 0 || result.height <= 0 {
            return Err(14);
        }
        for face in &result.faces[..result.face_count as usize] {
            if !face.descriptor.iter().all(|x| x.is_finite()) {
                return Err(14);
            }
            if matches(&face.descriptor, &models, config.threshold) {
                return Ok(());
            }
        }
    }
}

fn main() {
    let code = match run() {
        Ok(()) => 0,
        Err(code) => {
            // No captured images, embeddings, usernames, paths or passwords in logs.
            eprintln!("Native face recognition did not authenticate (code {code}).");
            code
        }
    };
    unsafe {
        libc::alarm(0);
    }
    std::process::exit(code);
}

#[cfg(test)]
mod guard_tests {
    #[test]
    fn guard_disables_dumpability_before_data_loading() {
        super::guard(&unsafe { libc::getppid() }.to_string()).unwrap();
        assert_eq!(unsafe { libc::prctl(libc::PR_GET_DUMPABLE, 0, 0, 0, 0) }, 0);
        unsafe {
            libc::alarm(0);
        }
    }
}
