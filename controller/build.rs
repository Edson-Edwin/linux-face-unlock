use std::path::PathBuf;

fn main() {
    for key in [
        "FACE_NATIVE_DIR",
        "FACE_CONFIG",
        "FACE_BUILD_MODE",
        "FACE_MODELS_DIR",
        "FACE_DLIB_DIR",
        "FACE_HOG_PATH",
    ] {
        println!("cargo:rerun-if-env-changed={key}");
    }
    if std::env::var_os("CARGO_FEATURE_NATIVE").is_none() {
        return;
    }
    let native = std::env::var_os("FACE_NATIVE_DIR")
        .map(PathBuf::from)
        .unwrap_or_else(|| {
            PathBuf::from(std::env::var_os("CARGO_MANIFEST_DIR").unwrap()).join("../native/build")
        });
    for file in [
        native.join("libfacefast_native_static.a"),
        native.join("dlib/libdlib.a"),
    ] {
        assert!(
            file.is_file(),
            "Native library missing; finish native/build.sh before building this binary"
        );
        println!("cargo:rerun-if-changed={}", file.display());
    }
    println!("cargo:rustc-link-search=native={}", native.display());
    println!(
        "cargo:rustc-link-search=native={}",
        native.join("dlib").display()
    );
    println!("cargo:rustc-link-lib=static=facefast_native_static");
    println!("cargo:rustc-link-lib=static=dlib");
    for lib in ["opencv_imgproc", "opencv_core", "stdc++", "pthread"] {
        println!("cargo:rustc-link-lib=dylib={lib}");
    }
}
