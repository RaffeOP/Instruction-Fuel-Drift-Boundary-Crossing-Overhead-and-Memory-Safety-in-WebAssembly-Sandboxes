//! Timing plan: one row per (kernel, opt level) module with the reps used per timed call.

use std::fs;
use std::path::{Path, PathBuf};
use std::thread;
use std::time::Duration;

unsafe extern "C" {
    fn getloadavg(loads: *mut f64, nelem: i32) -> i32;
}

/// Blocks until the 1-minute load average is at most `gate`, polling every 5 seconds.
#[allow(dead_code)]
pub fn wait_for_quiet(gate: f64) {
    if gate <= 0.0 {
        return;
    }
    let mut loads = [0.0f64; 3];
    while unsafe { getloadavg(loads.as_mut_ptr(), 3) } >= 1 && loads[0] > gate {
        thread::sleep(Duration::from_secs(5));
    }
}

#[derive(Clone, Debug)]
pub struct Cell {
    pub key: String,
    pub group: String,
    pub opt_level: String,
    pub path: PathBuf,
    pub reps: u32,
}

pub fn load(path: &Path) -> Result<Vec<Cell>, String> {
    let text = fs::read_to_string(path).map_err(|e| format!("{}: {e}", path.display()))?;
    let mut cells = Vec::new();
    for (index, line) in text.lines().enumerate().skip(1) {
        let fields: Vec<&str> = line.split(',').collect();
        if fields.len() != 5 {
            return Err(format!("{}:{}: expected 5 fields", path.display(), index + 1));
        }
        let reps: u32 = fields[4].parse().map_err(|e| format!("reps on line {}: {e}", index + 1))?;
        let raw_path = PathBuf::from(fields[3]);
        let resolved_path = if raw_path.exists() {
            raw_path
        } else if let Some(pos) = fields[3].find("kernels/") {
            let repo_root = Path::new(env!("CARGO_MANIFEST_DIR")).parent().unwrap();
            repo_root.join(&fields[3][pos..])
        } else {
            raw_path
        };
        cells.push(Cell {
            key: fields[0].to_string(),
            group: fields[1].to_string(),
            opt_level: fields[2].to_string(),
            path: resolved_path,
            reps,
        });
    }
    if cells.is_empty() {
        return Err(format!("{} contains no cells", path.display()));
    }
    Ok(cells)
}
