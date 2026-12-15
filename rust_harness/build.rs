//! Compiles the kperf counter shim (c_harness/kpc_counters.c) into a static library.

use std::env;
use std::path::PathBuf;
use std::process::Command;

fn main() {
    let source = PathBuf::from("../c_harness/kpc_counters.c");
    let out_dir = PathBuf::from(env::var("OUT_DIR").expect("OUT_DIR"));
    let object = out_dir.join("kpc_counters.o");
    let archive = out_dir.join("libkpc_counters.a");
    let mut args = vec!["-O2", "-c", "-fPIC", "-Wall", "-Wextra"];
    if env::var("CARGO_CFG_TARGET_ARCH").as_deref() == Ok("x86_64") {
        args.extend(["-arch", "x86_64"]);
    } else if env::var("CARGO_CFG_TARGET_ARCH").as_deref() == Ok("aarch64") {
        args.extend(["-arch", "arm64"]);
    }
    let status = Command::new("clang")
        .args(&args)
        .arg(&source)
        .arg("-o")
        .arg(&object)
        .status()
        .expect("run clang");
    assert!(status.success(), "clang failed on {}", source.display());
    let status = Command::new("ar").arg("crs").arg(&archive).arg(&object).status().expect("run ar");
    assert!(status.success(), "ar failed");
    println!("cargo:rustc-link-search=native={}", out_dir.display());
    println!("cargo:rustc-link-lib=static=kpc_counters");
    println!("cargo:rerun-if-changed={}", source.display());
}
