# FaceLock

FaceLock brings on-demand infrared face unlock to compatible Linux screen lockers. Start with a fresh enrollment, or choose [Howdy](https://github.com/boltgolt/howdy) compatibility mode to reuse an existing setup. The package includes camera diagnostics, enrollment, a recognition test and an optional local PAM service. A Rust controller starts a small native recognition engine when a client requests authentication and exits after the attempt.

On one Fedora laptop, the installed worker took **0.42 seconds** and peaked at **64 MiB** per successful recognition. The previous Howdy Python worker on the same machine took **1.15 seconds** and peaked at **225 MiB**.

## What changed

| | Reference Howdy setup | FaceLock |
|---|---|---|
| Startup | Imports Python, NumPy, dlib and the distribution's full OpenCV Python package | Starts a Rust executable linked to dlib and OpenCV core/imgproc |
| Camera input | OpenCV video capture | Direct Linux V4L2 capture with bounded buffers for GREY infrared frames |
| Face detection | Constructs dlib's built-in HOG detector on each attempt | Loads the same detector exported once during the build |
| Recognition | Five-point landmarks and dlib's 128-value face descriptor | Uses the same weights, processing steps and enrollment format |
| Matching | Minimum Euclidean distance to enrolled templates | Same rule with a tiny conservative rounding guard at the upper threshold |
| Hardware and features | Supports multiple camera backends and optional authentication features | Targets a narrower GREY infrared setup. Unsupported options such as enabled rubberstamps cause authentication to fail |

## Measured difference

| Median per recognition | Previous Howdy worker | Installed FaceLock worker | Reduction |
|---|---:|---:|---:|
| Elapsed time | 1.148 s | 0.420 s | 63% |
| CPU time | 0.878 CPU-s | 0.240 CPU-s | 73% |
| Peak resident memory | 225.0 MiB | 63.6 MiB | 72% |
| Successful attempts | 5/5 | 5/5 | — |

The reference test used Fedora 44 on x86-64, an infrared camera, dlib 20.0.1 and OpenCV 4.13.0. Five alternating pairs used fresh workers, warm filesystem caches and the same enrollment and camera settings. Five more attempts measured the installed FaceLock path including its compatibility wrapper. Timing includes startup, camera opening and recognition. CPU time measures processor work per attempt. Peak RSS is the worker's maximum resident memory. Zero native workers remained after the runs.

These figures apply to the original measured integration. This repository packages its recognition engine for other installations. Camera startup, library builds and lighting affect results, and the public PAM adapter has separate tests. [Reference measurements](benchmarks/reference.json)

## Get started

You need Linux, a V4L2 infrared camera that provides the **GREY** pixel format, and a local user account. To connect FaceLock to a graphical locker, the locker must support a separate face PAM service. The reference machine ran Fedora on x86-64. The build also supports generic CPU flags. Other architectures have not been hardware-tested.

You can set `FACELOCK_CPU=generic` before building to disable the optional x86 AVX path.

Install Git, a C++17 compiler, CMake 3.20+, OpenCV 4 development files, Rust/Cargo with edition 2024 support, Python 3, V4L2 utilities and POSIX ACL tools. For example, on Fedora:

```sh
sudo dnf install git gcc gcc-c++ cmake rust cargo opencv-devel kernel-headers v4l-utils acl pam-devel
git clone --recurse-submodules https://github.com/Edson-Edwin/facelock.git
cd facelock
./build.sh
python3 tools/fetch-weights.py
sudo ./install.sh
```

**Choose your IR camera.** Run `v4l2-ctl --list-devices`, then `v4l2-ctl --device /dev/videoN --list-formats-ext` for a candidate. Replace `/dev/videoN` below with a device listing GREY. Run the following from your own account in a local terminal. Setup and enrollment request administrator authorization.

```sh
facelock setup --camera /dev/videoN --weights-from "$PWD/dist/weights"
facelock enroll
facelock doctor
facelock try
```

Enrollment captures a single face template. It requires confirmation and refuses to replace an existing template. Configuration lives in `/etc/facelock`; administrator-owned enrollments live in `/var/lib/facelock/models`. Your account receives read access to its own template for unprivileged locker use. To run offline, provide a directory with the two standard decompressed dlib weights to `--weights-from`. Setup verifies their hashes. Model provenance and terms are available in the [dlib models repository](https://github.com/davisking/dlib-models).

**Connect your screen locker.** Select the optional PAM installation using `--pam` as described in the [integration guide](integration/README.md). The service is named `facelock-local`. Test it separately and keep your usual password entry available. Run `sudo ./uninstall.sh` to remove the packaged programs and service. Enrollment and configuration are preserved.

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

The reference evaluation found identical descriptors on the evaluated faces, including live IR frames. Across 2,843 synthetic distance comparisons, the rounding guard accepted zero cases that the reference rejected. These checks test compatibility with the reference matching rule. They do not establish spoof resistance or a population-wide false acceptance rate. Use a password recovery path when integrating with a lock screen.

## Privacy and license

Recognition and enrollment run locally. Enrollment stores a descriptor. The camera frames stay in memory. The worker disables core dumping before loading enrollment data. Please use synthetic data for bug reports and omit enrollment files, images and identifying device information.

Project code uses the [Boost Software License 1.0](LICENSE) unless a component specifies its own license. See [third-party notices](NOTICE) and the integration guide for component attribution.
