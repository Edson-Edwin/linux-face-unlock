# Linux Face Unlock (FaceLock)

FaceLock is an open-source infrared face unlock tool for Linux, released under the [Boost Software License 1.0](LICENSE). It runs on demand and integrates with compatible screen lockers. Start with a fresh enrollment, or choose [Howdy](https://github.com/boltgolt/howdy) compatibility mode to reuse an existing setup. The package includes camera diagnostics, enrollment, a recognition test and an optional local PAM service. A Rust controller starts a small native recognition engine when a client requests authentication and exits after the attempt.

FaceLock starts the infrared camera while loading the recognition models, processes grayscale frames and rejects frames containing multiple faces. Enrollment loading has a size limit and rejects duplicate descriptor fields.

## Desktop setup in 0.2.0

Install the package for your distribution, then open **FaceLock Setup** from your application menu or run `facelock gui`. The GTK 4 window opens on demand. It guides you through camera confirmation, enrollment, testing, and integration with GNOME/GDM, KDE Plasma's screen locker, or Hyprland's hyprlock. The GUI requires GTK 4 and Python GObject bindings. The CLI works independently.

Run `facelock desktop gnome`, `facelock desktop kde`, or `facelock desktop hyprland` to inspect the local PAM service. Enabling an adapter is an explicit administrator action. Distributions that generate their authentication policy or include a shared stack need manual placement at the existing password decision. SDDM login and the KDE or Hyprland screen locker are separate integrations. [Desktop setup and recovery](integration/desktops.md)

### Choose when recognition models stay in memory

| Standalone execution profile | Between requests | When to choose it |
|---|---|---|
| `facelock mode oneshot` (default) | The recognition worker exits and releases its allocations. | Lowest idle RAM. |
| `facelock mode ondemand` | Systemd starts the model service on its first request. It releases its public models after 30 idle seconds. | Closely spaced requests with idle memory returned afterward. |
| `facelock mode persistent` | A service retains the public recognition models and waits for requests. | Avoid repeated model loading for privileged local PAM clients. |

Run `facelock mode status` to inspect the units. A cached request still opens the camera, loads the current account's enrollment, and makes a fresh decision in a disposable child. Non-root callers and Howdy compatibility workers run one-shot. The optional services require systemd, Linux pidfds, and a native build that stays single-threaded during model loading. Source installs include the units with `./install.sh --pam`. Switch to one-shot before removing the model services.

On Fedora 44 with real model weights, the persistent service held 50.1 MiB RSS and the warm on-demand service held 50.0 MiB RSS. Both recorded zero process CPU ticks in a one-second idle sample. The on-demand process exited after 30.08 idle seconds. These measurements cover model retention. Camera recognition latency under each profile still needs a same-hardware test. [Model service measurements](benchmarks/model-cache.json)

### Measure your camera

Run `facelock bench camera-reopen --attempts 3` from your desktop account. It opens the configured sensor, discards frames and reports device open, configuration, stream start, warm-up, first fresh frame wait and close in milliseconds. It does not run inference. On one already-running Fedora laptop, configuration took 106.8 ms on the first cycle and about 1.7 ms on the next two. Warm-up took about 104 ms on all three. Boot login has additional costs. [Sensor measurements](benchmarks/camera-reopen.json)

### Optional enrollment and motion policies

In standalone mode, `facelock protect` converts the current account's enrollment to a TPM-backed systemd credential after verifying a round trip. The credential depends on the machine's TPM, host secret, account and PCR 7 state. Losing that state can require re-enrollment. Systemd 256 or later and a usable TPM 2.0 are required. Non-root decryption also needs the systemd credential broker. Test from the intended locker before requiring protected records. Keep a working password method.

Use `facelock setup --liveness head-turn` to enable the gesture. After protecting the enrolled accounts and verifying access, use `facelock setup --template-protection tpm2` to require sealed templates. The graphical setup exposes these settings too.

The following optional keys belong in the existing `[security]` section of the administrator-owned config (create the section if absent). Select each policy separately as needed.

```ini
[security]
template_protection=tpm2
liveness=head-turn
```

The storage policy requires a sealed record. The motion policy asks the enrolled user to face forward, turn to either side, and face forward again while recognition continues to match. It adds deliberate movement and latency. Its resistance to presentation attacks has not been established. Both policies are off by default.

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

| Median per successful recognition | Howdy | FaceLock 0.1.2 | Improvement (Howdy ÷ FaceLock) |
|---|---:|---:|---:|
| Elapsed time | 1,148 ms | 307 ms | 3.74× · 73.3% less time |
| CPU time | 878 ms | 220 ms | 3.99× · 74.9% less CPU time |
| Peak worker RAM | 225.0 MiB | 62.88 MiB | 3.58× · 72.1% less RAM |

The columns come from separate sessions on one Fedora 44 x86-64 laptop with an infrared camera and warm filesystem caches. Both measure a fresh worker from startup to exit. Howdy used five successful attempts. FaceLock used the 17 successful attempts from a 20-attempt run in Howdy compatibility mode. [Howdy measurements](benchmarks/reference.json) · [FaceLock measurements](benchmarks/repeated-ir.json)

In an alternating comparison with the previously installed FaceLock worker, each build recognized the enrolled person 17 times and timed out three times. Including all 20 attempts per build, median elapsed time went from 398 ms to 308 ms. The median peak worker memory went from 63.86 MiB to 62.87 MiB. [Repeated IR measurements](benchmarks/repeated-ir.json)

**First login after reboot.** On one boot, the SDDM greeter requested face authentication and received success 2.266 seconds later. SDDM launched the session another 26 ms later. Using the timing point available in all four boots, helper startup to successful authentication took 2.254 seconds on this boot versus a median of 625 ms on three earlier boots with the previous worker. The cause of the longer interval and time to the first visible desktop frame remain unmeasured. [First-login measurements](benchmarks/first-login.json)

## Install on Linux

Run this command in a terminal on **x86-64 Fedora 44, Ubuntu 24.04 or 26.04, Debian 13, or Arch Linux**. The release installer selects the native package, verifies its SHA-256 digest and asks your package manager to install it and its runtime dependencies.

```sh
curl -fsSL https://github.com/Edson-Edwin/linux-face-unlock/releases/latest/download/install-linux.sh | bash
```

You can also download the appropriate RPM, DEB or Arch package directly from [Releases](https://github.com/Edson-Edwin/linux-face-unlock/releases). Each package provides `facelock`, its recognition worker, and the isolated `facelock-local` PAM service. Your screen locker must explicitly select that service to use it.

**Set up your camera.** FaceLock needs a V4L2 infrared camera supporting the **GREY** pixel format. From your own account, list the devices with `v4l2-ctl --list-devices`, then check a candidate with `v4l2-ctl --device /dev/videoN --list-formats-ext`. Substitute your confirmed IR device below. Source builds can use `./dist/facelock-fetch-weights --output-dir "$PWD/weights"` in place of the first command.

```sh
facelock-fetch-weights
facelock setup --camera /dev/videoN --weights-from "$PWD/weights" --confirm-ir
facelock enroll
facelock doctor
facelock try
```

The first command fetches the two public dlib models and verifies their checksums. For offline setup, supply the directory containing your copies to `--weights-from`. Enrollment asks for confirmation and stores your template in `/var/lib/facelock/models`. See the [integration guide](integration/README.md) to test and select the PAM service. The original hardware benchmark used a Fedora laptop. Package tests use clean distribution containers.

**Upgrading to 0.1.2.** GREY describes a pixel format and cannot prove a sensor is infrared. Standalone mode checks the administrator-confirmed UVC camera on the opened device before streaming. It needs a readable USB serial and a stable `/dev/v4l/by-path` link. After upgrading an existing setup or replacing the camera, run `facelock setup --camera /dev/videoN --confirm-ir` and then `facelock doctor`. Existing enrollment files are preserved. A missing or mismatched binding leaves password unlock available. Howdy compatibility builds use Howdy's configured device.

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

Both modes support GREY infrared capture and HOG matching. The head-turn check is available in standalone mode. Howdy compatibility mode rejects configurations that require Howdy rubberstamps. CNN detection, manual exposure and MJPEG capture are outside this release's supported configuration.

## Verify the implementation

```sh
cargo test --locked --manifest-path controller/Cargo.toml --lib
python3 controller/smoke.py
cargo build --locked --manifest-path controller/Cargo.toml --features policy-fixture --bin policy-fixture
python3 controller/tools/compare_numpy.py
```

The smoke test requires a completed native build. The boundary comparison uses NumPy. For pixel, detection, landmark and descriptor comparisons on public dlib fixtures, install Python bindings for the matching OpenCV and dlib releases, then run `python3 tests/parity.py --weights /path/to/dlib-data`. The default fixture test runs without opening a camera.

Run `python3 tests/labelled_faces.py --weights /path/to/dlib-data` after building the policy fixture to test both identity matching and camera retry behavior. When the detector sees no face on two consecutive usable frames, FaceLock tries the second frame at its original processing scale. If the scene stays empty, it retries every fifth frame to limit CPU use. A recovered face must pass the same identity and configured motion checks. The replay test covers a tilted portrait, a late arrival, dark frames and multiple faces. Its results are separate from the portrait counts below.

For a per-attempt worker benchmark, run `python3 tools/benchmark-recognition.py --attempts 5` from the checkout after configuring standalone recognition. Add `--baseline /path/to/old/recognize` to alternate builds configured for the same enrollment and camera. It records monotonic timings, CPU time, peak RSS and outcomes. With `pamtester` installed, `--pam-service facelock-local` measures the local PAM request through return. On Fedora with SDDM and pam_howdy, run `python3 tools/first-login-report.py --boot 0` after signing in to measure the first face login from existing journal records. The report distinguishes helper startup, successful authentication and session launch. The greeter-request interval requires a `FACELOCK_BOOT_V1_FACE_REQUEST` journal entry from the SDDM greeter. Missing intervals appear as `null`. Time to the first visible desktop frame requires a separate display measurement.

A camera-free regression uses 55 labelled public portraits from five people. At the 0.35 cutoff the matcher accepted 0 of 200 wrong-person comparisons and 32 of 50 same-person comparisons. Eighteen genuine comparisons were rejected. The visible-light images reuse the same five identities, which limits conclusions about other users and cameras. A live IR wrong-person trial requires a consenting unenrolled participant. Use `--expect-nonmatch` with the worker benchmark for that trial. It counts a timeout as a rejection only when the worker actually compared a valid face. [Fixture, counts and limitations](benchmarks/labelled-faces.json)

The development-only `--observe-temporal` benchmark measures three consecutive single-face matches with distinct, sufficiently close descriptors. It never grants authentication. Motion, sensor noise, and replay can all produce variation. No spoof-resistance claim follows from an observation.

The reference evaluation found identical descriptors on the evaluated faces, including live IR frames. Across 2,843 synthetic distance comparisons, the rounding guard accepted zero cases that the reference rejected. These checks test compatibility with the reference matching rule. They do not establish spoof resistance or a population-wide false acceptance rate. Use a password recovery path when integrating with a lock screen.

## Privacy and license

Recognition and enrollment run locally. Enrollment stores a descriptor. The camera frames stay in memory. The worker disables core dumping before loading enrollment data. Please use synthetic data for bug reports and omit enrollment files, images and identifying device information.

Project code uses the [Boost Software License 1.0](LICENSE) unless a component specifies its own license. See [third-party notices](NOTICE) and the integration guide for component attribution.
