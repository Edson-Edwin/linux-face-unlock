# Linux Face Unlock (FaceLock)

FaceLock is an open-source infrared face unlock tool for Linux, released under the [Boost Software License 1.0](LICENSE). It runs on demand and integrates with compatible screen lockers. Start with a fresh enrollment, or choose [Howdy](https://github.com/boltgolt/howdy) compatibility mode to reuse an existing setup. The package includes camera diagnostics, enrollment, a recognition test and an optional local PAM service. A Rust controller starts a small native recognition engine when a client requests authentication and exits after the attempt.

The development worker starts the infrared camera before loading the models, so the sensor can warm up during initialization. It keeps frames grayscale through detection and rejects frames containing multiple faces. On a Fedora 44 laptop, its median recognition time was **367 ms** in a five-pair live test. [Measurements and test conditions](benchmarks/development-ir.json)

## What changed

| Feature | Howdy | Current FaceLock |
|---|---|---|
| Startup | Imports Python, NumPy, dlib and the distribution's full OpenCV Python package | Starts a Rust executable linked to dlib and OpenCV core/imgproc |
| Camera input | OpenCV video capture | Direct Linux V4L2 capture with bounded buffers for GREY infrared frames |
| Face detection | Constructs dlib's built-in HOG detector on each attempt | Loads the same detector exported once during the build |
| Recognition | Five-point landmarks and dlib's 128-value face descriptor | Uses the same weights, processing steps and enrollment format |
| Matching | Minimum Euclidean distance to enrolled templates | Same rule with a tiny conservative rounding guard at the upper threshold |
| Hardware and features | Supports multiple camera backends and optional authentication features | Targets a narrower GREY infrared setup. Unsupported options such as enabled rubberstamps cause authentication to fail |

## Face recognition performance

| Median per recognition | Howdy (reference run) | FaceLock (development run) |
|---|---:|---:|
| Elapsed time | 1,148 ms | 367 ms |
| CPU time | 878 ms | 328 ms |
| Peak worker RAM | 225.0 MiB | 62.55 MiB |

The columns come from **separate sessions** on the same Fedora 44 x86-64 laptop with warm filesystem caches. The Howdy figures come from the original infrared-camera comparison. The FaceLock figures cover direct worker startup through exit in Howdy compatibility mode. Measuring time to the visible desktop after reboot requires a separate test. [Howdy reference measurements](benchmarks/reference.json) · [Development worker measurements](benchmarks/development-ir.json)

In the **paired development test**, five alternating attempts per build used the same camera and enrollment. The v0.1.1 worker took **518 ms** and the development worker took **367 ms**, a **29% reduction** in median elapsed time. Median CPU time fell from 340 to 328 ms and peak worker RAM from 63.09 to 62.55 MiB. The standalone camera binding was checked separately. [Paired results and limitations](benchmarks/development-ir.json)

## Install on Linux

Run this command in a terminal on **x86-64 Fedora 44, Ubuntu 24.04 or 26.04, Debian 13, or Arch Linux**. The release installer selects the native package, verifies its SHA-256 digest and asks your package manager to install it and its runtime dependencies.

```sh
curl -fsSL https://github.com/Edson-Edwin/linux-face-unlock/releases/latest/download/install-linux.sh | bash
```

You can also download the appropriate RPM, DEB or Arch package directly from [Releases](https://github.com/Edson-Edwin/linux-face-unlock/releases). Each package provides `facelock`, its recognition worker, and the isolated `facelock-local` PAM service. Your screen locker must explicitly select that service to use it.

**Set up your camera.** FaceLock needs a V4L2 infrared camera supporting the **GREY** pixel format. From your own account, list the devices with `v4l2-ctl --list-devices`, then check a candidate with `v4l2-ctl --device /dev/videoN --list-formats-ext`. For the published v0.1.1 packages, follow the [v0.1.1 setup instructions](https://github.com/Edson-Edwin/linux-face-unlock/tree/v0.1.1#install-on-linux). For this development checkout, substitute your confirmed IR device below. Source builds can use `./dist/facelock-fetch-weights --output-dir "$PWD/weights"` in place of the first command.

```sh
facelock-fetch-weights
facelock setup --camera /dev/videoN --weights-from "$PWD/weights" --confirm-ir
facelock enroll
facelock doctor
facelock try
```

The first command fetches the two public dlib models and verifies their checksums. For offline setup, supply the directory containing your copies to `--weights-from`. Enrollment asks for confirmation and stores your template in `/var/lib/facelock/models`. See the [integration guide](integration/README.md) to test and select the PAM service. The original hardware benchmark used a Fedora laptop. Package tests use clean distribution containers.

**Camera confirmation in the development build.** GREY describes a pixel format and cannot prove a sensor is infrared. Standalone mode checks the administrator-confirmed UVC camera on the opened device before streaming. It needs a readable USB serial and a stable `/dev/v4l/by-path` link. After upgrading an existing setup or replacing the camera, run `facelock setup --camera /dev/videoN --confirm-ir` and then `facelock doctor`. Existing enrollment files are preserved. A missing or mismatched binding leaves password unlock available. Howdy compatibility builds use Howdy's configured device.

**Uninstall** with the same package manager used for installation. Switch your locker back to its usual authentication service first. Removal preserves local configuration, model weights and enrollments.

| Distribution | Remove FaceLock |
|---|---|
| Fedora | `sudo dnf remove facelock` |
| Ubuntu or Debian | `sudo apt remove facelock` |
| Arch | `sudo pacman -R facelock` |

## Build from source

For other architectures or a custom Howdy integration, clone with submodules and use the source installer. You need Git, a C++17 compiler, CMake 3.20+, OpenCV 4 development files, Rust/Cargo with edition 2024 support, Python 3, V4L2 utilities and ACL tools. On Fedora:

```sh
sudo dnf install git gcc gcc-c++ cmake rust cargo opencv-devel kernel-headers v4l-utils acl pam-devel bzip2
git clone --recurse-submodules https://github.com/Edson-Edwin/linux-face-unlock.git
cd linux-face-unlock
./build.sh
./dist/facelock-fetch-weights --output-dir dist/weights
sudo ./install.sh
```

The weight fetcher requires curl and bzip2. After building, run `facelock setup --camera /dev/videoN --weights-from "$PWD/dist/weights" --confirm-ir` with your identified IR device, followed by `facelock enroll`, `facelock doctor`, and `facelock try`. Select `./install.sh --pam` if you want the separate PAM service. Use `sudo ./uninstall.sh` to remove a source installation before switching to a native package. You can set `FACELOCK_CPU=generic` for a generic CPU build.

## Already use Howdy?

Run `./build.sh --howdy` before installation. The worker reads Howdy's existing configuration, standard dlib weights and per-user enrollments. Use your existing Howdy setup for enrollment. When your distribution uses other paths, set these environment variables at build time:

| Howdy build option | Default |
|---|---|
| `FACE_CONFIG` | `/usr/local/etc/howdy/config.ini` |
| `FACE_MODELS_DIR` | `/usr/local/etc/howdy/models` |
| `FACE_DLIB_DIR` | `/usr/local/share/dlib-data` |

Both modes support GREY infrared capture and HOG matching. CNN detection, active gesture checks, manual exposure and MJPEG capture are outside this release's supported configuration. Enabled unsupported security checks deny authentication. If your current policy requires them, keep that implementation.

## Verify the implementation

```sh
cargo test --locked --manifest-path controller/Cargo.toml --lib
python3 controller/smoke.py
cargo build --locked --manifest-path controller/Cargo.toml --features policy-fixture --bin policy-fixture
python3 controller/tools/compare_numpy.py
```

The smoke test requires a completed native build. The boundary comparison uses NumPy. For pixel, detection, landmark and descriptor comparisons on public dlib fixtures, install Python bindings for the matching OpenCV and dlib releases, then run `python3 tests/parity.py --weights /path/to/dlib-data`. The default fixture test runs without opening a camera.

For a per-attempt worker benchmark, run `python3 tools/benchmark-recognition.py --attempts 5` from the checkout after configuring standalone recognition. Add `--baseline /path/to/old/recognize` to alternate builds configured for the same enrollment and camera. It records monotonic timings, CPU time, peak RSS and outcomes. With `pamtester` installed, `--pam-service facelock-local` measures the local PAM request through return. Desktop rendering and first-login timing require a separate display measurement.

The development-only `--observe-temporal` benchmark measures three consecutive single-face matches with distinct, sufficiently close descriptors. It never grants authentication. Motion, sensor noise, and replay can all produce variation. No spoof-resistance claim follows from an observation.

The reference evaluation found identical descriptors on the evaluated faces, including live IR frames. Across 2,843 synthetic distance comparisons, the rounding guard accepted zero cases that the reference rejected. These checks test compatibility with the reference matching rule. They do not establish spoof resistance or a population-wide false acceptance rate. Use a password recovery path when integrating with a lock screen.

## Privacy and license

Recognition and enrollment run locally. Enrollment stores a descriptor. The camera frames stay in memory. The worker disables core dumping before loading enrollment data. Please use synthetic data for bug reports and omit enrollment files, images and identifying device information.

Project code uses the [Boost Software License 1.0](LICENSE) unless a component specifies its own license. See [third-party notices](NOTICE) and the integration guide for component attribution.
