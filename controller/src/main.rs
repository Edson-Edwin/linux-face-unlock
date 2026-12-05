mod camera_binding;
mod head_turn;
mod model_server;
mod protected_template;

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
    fn nf_camera_start(
        device: *const c_char,
        width: i32,
        height: i32,
        fps: i32,
        binding: *const c_char,
    ) -> *mut c_void;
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

// Only the opt-in benchmark requests these milestones. The PAM path emits none.
struct Timings {
    start: Instant,
    camera_us: Option<u128>,
    engine_us: Option<u128>,
    first_frame_us: Option<u128>,
    first_usable_us: Option<u128>,
    frames: u32,
    compared_frames: u32,
    temporal_consistent: Option<bool>,
}

impl Timings {
    fn new() -> Self {
        Self {
            start: Instant::now(),
            camera_us: None,
            engine_us: None,
            first_frame_us: None,
            first_usable_us: None,
            frames: 0,
            compared_frames: 0,
            temporal_consistent: None,
        }
    }
}

impl Drop for Timings {
    fn drop(&mut self) {
        println!(
            "{}",
            serde_json::json!({
                "version": 1, "camera_started_us": self.camera_us, "models_ready_us": self.engine_us,
                "first_frame_processed_us": self.first_frame_us, "first_usable_processed_us": self.first_usable_us,
                "completed_us": self.start.elapsed().as_micros(), "frames": self.frames, "compared_frames": self.compared_frames, "temporal_consistent": self.temporal_consistent
            })
        );
    }
}

// Collect three consecutive single-face matches to the same enrolled subject.
// Reject exact repeated descriptors. Variation alone cannot establish liveness.
#[derive(Default)]
struct Observation {
    previous: Option<[f64; 128]>,
    consecutive: u8,
}

impl Observation {
    fn push(&mut self, descriptor: &[f64; 128], threshold: f64) -> bool {
        let consistent = self
            .previous
            .as_ref()
            .is_some_and(|previous| matches(descriptor, std::slice::from_ref(previous), threshold));
        self.consecutive = if consistent { self.consecutive + 1 } else { 1 };
        self.previous = Some(*descriptor);
        self.consecutive >= 3
    }
}

fn engine_paths() -> Result<[std::path::PathBuf; 3], i32> {
    let hog = match option_env!("FACE_HOG_PATH") {
        Some(path) => path.into(),
        None => std::env::current_exe()
            .map_err(|_| 14)?
            .parent()
            .ok_or(14)?
            .join("frontal_face_detector.dat"),
    };
    Ok([
        hog,
        Path::new(DLIB_DIR).join("shape_predictor_5_face_landmarks.dat"),
        Path::new(DLIB_DIR).join("dlib_face_recognition_resnet_model_v1.dat"),
    ])
}

fn load_engine(paths: &[std::path::PathBuf; 3]) -> Result<Engine, i32> {
    use std::os::unix::ffi::OsStrExt;
    let path = |i: usize| CString::new(paths[i].as_os_str().as_bytes()).map_err(|_| 14);
    let (hog, landmarks, encoder) = (path(0)?, path(1)?, path(2)?);
    let engine =
        Engine(unsafe { nf_engine_create(hog.as_ptr(), landmarks.as_ptr(), encoder.as_ptr()) });
    if engine.0.is_null() {
        Err(14)
    } else {
        Ok(engine)
    }
}

fn run() -> Result<(), i32> {
    let args: Vec<String> = std::env::args().collect();
    if args.len() == 3 && args[1] == "--model-server" {
        return model_server::serve(&args[2]).map_err(|_| 14);
    }
    let mut timing = match args.get(3).map(String::as_str) {
        Some("--timings" | "--observe-temporal") if args.len() == 4 => Some(Timings::new()),
        None if args.len() == 3 => None,
        _ => return Err(14),
    };
    // Diagnostic-only experiment: even a completed observation never returns PAM success.
    let mut observation =
        (args.get(3).map(String::as_str) == Some("--observe-temporal")).then(Observation::default);
    if let Some(t) = timing.as_mut() {
        t.temporal_consistent = observation.as_ref().map(|_| false);
    }
    guard(&args[2])?;
    validate_username(&args[1]).map_err(|_| 14)?;
    if timing.is_none()
        && let Some(result) = model_server::request(&args[1])
    {
        return result;
    }
    recognize(&args[1], &mut timing, &mut observation, None)
}

fn recognize(
    user: &str,
    timing: &mut Option<Timings>,
    observation: &mut Option<Observation>,
    inherited_engine: Option<&Engine>,
) -> Result<(), i32> {
    let config_bytes = read_bounded(Path::new(CONFIG_PATH), 65536).map_err(|_| 14)?;
    let config =
        Config::parse(std::str::from_utf8(&config_bytes).map_err(|_| 14)?).map_err(|_| 14)?;
    let model_path = Path::new(MODELS_DIR).join(format!("{user}.dat"));
    let model_bytes = read_bounded(&model_path, MAX_MODEL_BYTES).map_err(|e| {
        if e.kind() == std::io::ErrorKind::NotFound {
            10
        } else {
            14
        }
    })?;
    let standalone = option_env!("FACE_BUILD_MODE") != Some("howdy");
    let model_bytes =
        protected_template::decode(model_bytes, user, config.require_tpm, standalone)?;
    let mut gesture = config.require_head_turn.then(head_turn::HeadTurn::default);
    let models = parse_models(&model_bytes).map_err(|_| 10)?;
    drop(model_bytes);
    drop(config_bytes);
    unsafe {
        libc::alarm(config.timeout_seconds + 12);
    }
    if unsafe { nf_abi_version() } != 1 {
        return Err(14);
    }
    // Start the sensor before model loading. The native layer checks the opened
    // device and discards warm-up frames before returning a frame for matching.
    let (device, binding) = if option_env!("FACE_BUILD_MODE") == Some("howdy") {
        (c_string(&config.device)?, None)
    } else {
        let (device, binding) = camera_binding::load(Path::new(CONFIG_PATH)).map_err(|_| 14)?;
        (device, Some(binding))
    };
    let camera = Camera(unsafe {
        nf_camera_start(
            device.as_ptr(),
            config.width,
            config.height,
            config.fps,
            binding.as_ref().map_or(std::ptr::null(), |id| id.as_ptr()),
        )
    });
    if camera.0.is_null() {
        return Err(14);
    }
    if let Some(t) = timing.as_mut() {
        t.camera_us = Some(t.start.elapsed().as_micros());
    }
    let local;
    let engine = match inherited_engine {
        Some(engine) => engine,
        None => {
            local = load_engine(&engine_paths()?)?;
            &local
        }
    };
    if let Some(t) = timing.as_mut() {
        t.engine_us = Some(t.start.elapsed().as_micros());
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
            || result.face_count > 1
            || result.flags & !3 != 0
            || !result.darkness.is_finite()
        {
            return Err(14);
        }
        if start.elapsed() > timeout {
            return Err(if valid_frames == dark_frames { 13 } else { 11 });
        }
        if let Some(t) = timing.as_mut() {
            t.frames += 1;
            t.first_frame_us
                .get_or_insert_with(|| t.start.elapsed().as_micros());
            if result.flags == 0 && t.first_usable_us.is_none() {
                t.first_usable_us = Some(t.start.elapsed().as_micros());
            }
        }
        if result.flags != 0 || result.face_count == 0 {
            if let Some(obs) = observation.as_mut() {
                *obs = Observation::default();
            }
            if let Some(gate) = gesture.as_mut() {
                *gate = head_turn::HeadTurn::default();
            }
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
            if let Some(t) = timing.as_mut() {
                t.compared_frames += 1;
            }
            if matches(&face.descriptor, &models, config.threshold) {
                if let Some(obs) = observation.as_mut() {
                    if obs.push(&face.descriptor, config.threshold) {
                        if let Some(t) = timing.as_mut() {
                            t.temporal_consistent = Some(true);
                        }
                        return Err(16);
                    }
                } else if gesture
                    .as_mut()
                    .is_none_or(|gate| gate.update(&face.landmarks, start.elapsed()))
                {
                    return Ok(());
                }
            } else {
                if let Some(obs) = observation.as_mut() {
                    *obs = Observation::default();
                }
                if let Some(gate) = gesture.as_mut() {
                    *gate = head_turn::HeadTurn::default();
                }
            }
        }
    }
}

fn main() {
    let code = match run() {
        Ok(()) => 0,
        Err(16) => 16, // Completed a diagnostic observation, never authentication.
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
    fn diagnostic_requires_three_distinct_consistent_matches() {
        let mut obs = super::Observation::default();
        let mut frame = [0.0; 128];
        assert!(!obs.push(&frame, 0.35));
        assert!(!obs.push(&frame, 0.35));
        frame[0] += 0.01;
        assert!(!obs.push(&frame, 0.35));
        frame[0] += 0.01;
        assert!(obs.push(&frame, 0.35));
        frame[0] += 0.36;
        assert!(!obs.push(&frame, 0.35));
    }

    #[test]
    fn guard_disables_dumpability_before_data_loading() {
        super::guard(&unsafe { libc::getppid() }.to_string()).unwrap();
        assert_eq!(unsafe { libc::prctl(libc::PR_GET_DUMPABLE, 0, 0, 0, 0) }, 0);
        unsafe {
            libc::alarm(0);
        }
    }
}
