#!/usr/bin/env python3
"""Re-runs every non-privileged Paper 1 cell whose load window exceeded 3.0, verifying max load <= 3.0."""
import csv
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import pandas as pd
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from load_summary import GATE, RUNNERS, cell_window_loads

DATA = ROOT / "data"
R4 = DATA / "r4"
PLAN = DATA / "timing_plan.csv"
SL_PLAN = DATA / "serverless_plan.csv"
REL = ROOT / "rust_harness" / "target" / "release"
WINDOWS_CSV = R4 / "strict_rerun_windows.csv"


def load1() -> float:
    out = subprocess.check_output(["sysctl", "-n", "vm.loadavg"], text=True).strip()
    # format: "{ 2.36 2.44 2.41 }"
    return float(out.strip("{} ").split()[0])


def wait_quiet(thresh: float = 2.70, timeout_s: int = 240) -> float:
    t0 = time.time()
    l = load1()
    while l > thresh and (time.time() - t0) < timeout_s:
        time.sleep(5)
        l = load1()
    return l


def runner_cmd(runner: str, plan_path: Path, out_path: Path) -> list:
    if runner in ("wasmtime-cranelift", "wasmtime-winch", "wasmer-cranelift", "wasmer-llvm"):
        return [str(REL / "r3bench"), "--runtime", runner, "--plan", str(plan_path),
                "--out", str(out_path), "--replicates", "100", "--warmup", "2", "--load-gate", "2.60"]
    if runner == "wasmer-singlepass":
        return [str(REL / "r3bench"), "--runtime", runner, "--plan", str(plan_path),
                "--out", str(out_path), "--replicates", "10", "--warmup", "2", "--load-gate", "2.60"]
    if runner.endswith("-metered"):
        backend = runner.split("-")[1]
        reps = "10" if backend == "singlepass" else "100"
        return [str(REL / "wasmer_fuel"), "--backend", backend, "--plan", str(plan_path),
                "--out", str(out_path), "--replicates", reps, "--load-gate", "2.60"]
    if runner == "wamr-interp":
        return [str(ROOT / "c_harness" / "wamr_runner"), "--runtime", runner, "--plan", str(plan_path),
                "--out", str(out_path), "--replicates", "10", "--warmup", "2"]
    if runner == "wasmedge-interp":
        return [str(ROOT / "c_harness" / "wasmedge_runner"), "--runtime", runner, "--plan", str(plan_path),
                "--out", str(out_path), "--replicates", "3", "--warmup", "1", "--run-mode", "interpreter"]
    raise ValueError(f"Unsupported runner {runner}")


def run_with_load_monitor(cmd: list, cwd: Path) -> tuple:
    samples = []
    stop = threading.Event()

    def sampler():
        while not stop.is_set():
            samples.append(load1())
            stop.wait(1.0)

    th = threading.Thread(target=sampler, daemon=True)
    t_start = int(time.time())
    samples.append(load1())
    th.start()
    try:
        subprocess.run(cmd, cwd=cwd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    finally:
        samples.append(load1())
        stop.set()
        th.join(timeout=2.0)
    t_end = int(time.time())
    return t_start, t_end, max(samples)


def patch_cell_csv(csv_path: Path, opt_level: str, kernel: str, new_rows_df: pd.DataFrame) -> None:
    df = pd.read_csv(csv_path, keep_default_na=False)
    mask = (df["opt_level"] == opt_level) & (df["kernel"] == kernel)
    first_idx = df.index[mask].min() if mask.any() else len(df)
    kept_before = df.loc[:first_idx - 1] if first_idx > 0 else df.iloc[0:0]
    kept_before = kept_before[~((kept_before["opt_level"] == opt_level) & (kept_before["kernel"] == kernel))]
    kept_after = df.loc[first_idx:]
    kept_after = kept_after[~((kept_after["opt_level"] == opt_level) & (kept_after["kernel"] == kernel))]
    merged = pd.concat([kept_before, new_rows_df, kept_after], ignore_index=True)
    merged.to_csv(csv_path, index=False)


def main():
    samples = pd.read_csv(R4 / "load_samples.csv")
    plan = pd.read_csv(PLAN)
    existing_win = {}
    if WINDOWS_CSV.exists():
        for _, r in pd.read_csv(WINDOWS_CSV).iterrows():
            existing_win[(r["runner"], r["opt_level"], r["kernel"])] = dict(r)

    # 1. Fix serverless_winch sl_base64 replicates > 3.0
    sw_path = R4 / "serverless_winch.csv"
    sw = pd.read_csv(sw_path)
    if (sw["load1"].astype(float) > GATE).any():
        bad_kernels = sw[sw["load1"].astype(float) > GATE]["kernel"].unique().tolist()
        sl_plan = pd.read_csv(SL_PLAN)
        for kern in bad_kernels:
            sub = sl_plan[sl_plan["kernel"] == kern]
            for _, row in sub.iterrows():
                wait_quiet(2.65)
                with tempfile.NamedTemporaryFile(mode="w", suffix=".csv", delete=False) as fp:
                    pd.DataFrame([row]).to_csv(fp.name, index=False)
                    sub_p = Path(fp.name)
                out_tmp = Path(tempfile.mkstemp(suffix=".csv")[1])
                for attempt in range(4):
                    wait_quiet(2.65)
                    t0, t1, mx = run_with_load_monitor(
                        [str(REL / "pmu_bench"), "--pmu", "0", "--backend", "winch",
                         "--plan", str(sub_p), "--out", str(out_tmp), "--replicates", "100", "--load-gate", "2.60"],
                        ROOT,
                    )
                    new_df = pd.read_csv(out_tmp)
                    if (new_df["load1"].astype(float) <= GATE).all() and mx <= GATE:
                        patch_cell_csv(sw_path, row["opt_level"], row["kernel"], new_df)
                        print(f"[serverless_winch] fixed {row['opt_level']} {row['kernel']} max_load={mx:.2f}", flush=True)
                        break
                    print(f"[serverless_winch] retry {attempt+1} {row['opt_level']} {row['kernel']} max_load={mx:.2f}", flush=True)
                sub_p.unlink(missing_ok=True)
                out_tmp.unlink(missing_ok=True)

    # 2. Fix all offending cross-runtime cell windows
    for runner in RUNNERS:
        if runner == "v8" or not (ROOT / "results" / "logs" / "r4" / f"{runner}.err").exists():
            continue
        loads = cell_window_loads(runner, samples)
        if len(loads) != 200:
            continue
        bad_idxs = [i for i, v in enumerate(loads) if v > GATE]
        for idx in bad_idxs:
            row = plan.iloc[idx]
            key = (runner, row["opt_level"], row["kernel"])
            if key in existing_win and float(existing_win[key]["max_load1"]) <= GATE:
                continue
            with tempfile.NamedTemporaryFile(mode="w", suffix=".csv", delete=False) as fp:
                pd.DataFrame([row]).to_csv(fp.name, index=False)
                sub_p = Path(fp.name)
            out_tmp = Path(tempfile.mkstemp(suffix=".csv")[1])
            for attempt in range(4):
                wait_quiet(2.65)
                t0, t1, mx = run_with_load_monitor(runner_cmd(runner, sub_p, out_tmp), ROOT)
                if mx <= GATE:
                    new_df = pd.read_csv(out_tmp)
                    patch_cell_csv(R4 / f"rq1_{runner}.csv", row["opt_level"], row["kernel"], new_df)
                    patch_cell_csv(DATA / f"rq1_{runner}.csv", row["opt_level"], row["kernel"], new_df)
                    existing_win[key] = {
                        "runner": runner, "opt_level": row["opt_level"], "kernel": row["kernel"],
                        "unix_start": t0, "unix_end": t1, "max_load1": round(mx, 2),
                    }
                    pd.DataFrame(existing_win.values()).to_csv(WINDOWS_CSV, index=False)
                    print(f"[{runner}] fixed idx={idx} {row['opt_level']} {row['kernel']} max_load={mx:.2f}", flush=True)
                    break
                print(f"[{runner}] retry {attempt+1} idx={idx} {row['opt_level']} {row['kernel']} max_load={mx:.2f}", flush=True)
            sub_p.unlink(missing_ok=True)
            out_tmp.unlink(missing_ok=True)

    print("STRICT GATE RERUN COMPLETE.", flush=True)


if __name__ == "__main__":
    main()
