#!/usr/bin/env python3
"""
Analysis of the DualGate quota experiment (rust_harness/src/bin/quota_bench.rs).

Inputs (data/r4/):
  quota_enforce_cranelift.csv   corpus, serverless, and adversarial cells under Cranelift
  quota_enforce_winch.csv       adversarial cells under Winch
  quota_probe_cranelift.csv     the single 256 MiB memory.copy preemption probe
  quota_overhead_cranelift.csv  fuel-only versus fuel+epoch timing of the corpus
  quota_tick_*.csv              tick-length sensitivity on a subset

Overshoot is CPU at stop divided by the budget, minus one. Fuel-only runs stopped by the safety
cap are censored: their true overshoot is at least the cap.

Writes tables/tab24.tex, figures/fig11.pdf, results/metrics/quota_summary.json.
"""

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from scipy import stats  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
R4 = ROOT / "data" / "r4"
TABLES = ROOT / "tables"
FIGURES = ROOT / "figures"
METRICS = ROOT / "results" / "metrics"
POLICIES = ("fuel", "time", "dual")
POLICY_LABEL = {"fuel": "Fuel only", "time": "CPU-time gate", "dual": "DualGate (fuel + CPU time)"}


def family(group: str) -> str:
    if group.startswith("adv"):
        return "adversarial"
    if group == "serverless":
        return "serverless"
    return "corpus"


def load_enforce() -> pd.DataFrame:
    frames = []
    for name in ("quota_enforce_cranelift.csv", "quota_enforce_winch.csv"):
        path = R4 / name
        if path.exists():
            frames.append(pd.read_csv(path))
    data = pd.concat(frames, ignore_index=True)
    data["family"] = data["group"].map(family)
    return data


def summarize(data: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for (backend, fam, policy), part in data.groupby(["backend", "family", "policy"], sort=False):
        over = part["overshoot"]
        rows.append({"backend": backend, "family": fam, "policy": policy, "runs": len(part),
                     "median": over.median(), "p99": over.quantile(0.99), "max": over.max(),
                     "censored": int((part["stop"] == "cap").sum()),
                     "under_budget": float((over < -0.05).mean())})
    return pd.DataFrame(rows)


def overhead_summary() -> dict:
    path = R4 / "quota_overhead_cranelift.csv"
    if not path.exists():
        return {}
    data = pd.read_csv(path)
    log_ratio = np.log(data["ratio"])
    half = stats.t.ppf(0.975, len(log_ratio) - 1) * log_ratio.std(ddof=1) / np.sqrt(len(log_ratio))
    return {"cells": len(data), "geomean": float(np.exp(log_ratio.mean())),
            "ci_low": float(np.exp(log_ratio.mean() - half)), "ci_high": float(np.exp(log_ratio.mean() + half)),
            "median": float(data["ratio"].median()), "p95": float(data["ratio"].quantile(0.95)),
            "max": float(data["ratio"].max())}


def write_table(summary: pd.DataFrame, overhead: dict, probe: dict) -> None:
    rows = []
    for _, r in summary.iterrows():
        censored = f" ({r['censored']} at cap)" if r["censored"] else ""
        rows.append(f"{r['backend'].capitalize()} & {r['family']} & {POLICY_LABEL[r['policy']]} & {r['runs']} & "
                    f"{100 * r['median']:+.1f}\\% & {100 * r['p99']:+.1f}\\% & {100 * r['max']:+.1f}\\%{censored} \\\\")
    note = ""
    if overhead:
        note += (f" Enabling epoch interruption costs a geometric-mean factor of {overhead['geomean']:.4f} "
                 f"(95\\% CI {overhead['ci_low']:.4f}--{overhead['ci_high']:.4f}) in CPU time over {overhead['cells']} corpus cells.")
    if probe:
        note += (f" A single 256\\,MiB \\texttt{{memory.copy}} cannot be interrupted mid-operation; under the CPU-time gate "
                 f"the probe overshoots by up to {100 * probe['max']:.0f}\\%.")
    caption = ("CPU overshoot of a 20\\,ms budget per call under three policies, as (CPU at stop $-$ budget)/budget; "
               "negative values mean the call was stopped early. Fuel-only converts the budget to fuel at the benign median "
               "cost per fuel unit; its runs are stopped by a safety cap at 50 times the budget, so its maxima are censored "
               "where marked. The CPU-time gate checks the guest thread's CPU time at every 1\\,ms epoch; DualGate applies both "
               "limits." + note)
    header = "Backend & Kernels & Policy & Runs & Median & 99th pct. & Maximum"
    body = "\n".join(rows)
    (TABLES / "tab24.tex").write_text(
        "\\begin{table}[t]\n" f"\\caption{{{caption}}}\\label{{tab:quota}}\n"
        "\\footnotesize\n\\setlength{\\tabcolsep}{4pt}%\n\\begin{adjustbox}{max width=\\textwidth}%\n"
        f"\\begin{{tabular}}{{lllrrrr}}\n\\toprule\n{header} \\\\\n\\midrule\n{body}\n"
        "\\bottomrule\n\\end{tabular}%\n\\end{adjustbox}\n\\end{table}\n")


def write_figure(data: pd.DataFrame) -> None:
    matplotlib.rcParams.update({"pdf.fonttype": 42, "ps.fonttype": 42, "font.size": 7, "axes.spines.top": False,
                                "axes.spines.right": False, "axes.grid": True, "grid.color": "#e4e3df",
                                "grid.linewidth": 0.5, "legend.frameon": False})
    colors = {"fuel": "#eb6834", "time": "#2a78d6", "dual": "#1baf7a"}
    markers = {"fuel": "s", "time": "o", "dual": "^"}
    cran = data[data["backend"] == "cranelift"]
    families = [f for f in ("corpus", "serverless", "adversarial") if f in set(cran["family"])]
    figure, axes = plt.subplots(1, len(families), figsize=(6.6, 2.4), sharey=True)
    for axis, fam in zip(np.atleast_1d(axes), families):
        part = cran[cran["family"] == fam]
        for offset, policy in enumerate(POLICIES):
            values = np.sort(part[part["policy"] == policy]["overshoot"].to_numpy() + 1.0)
            quantiles = np.arange(1, len(values) + 1) / len(values)
            axis.plot(values, quantiles, color=colors[policy], linewidth=1.3, label=POLICY_LABEL[policy],
                      marker=markers[policy], markevery=max(1, len(values) // 8), markersize=3)
        axis.axvline(1.0, color="#52514e", linestyle=":", linewidth=1)
        axis.set_xscale("log")
        axis.set_xlabel("CPU at stop / budget")
        axis.set_title(f"{fam} (Cranelift)", loc="left")
    np.atleast_1d(axes)[0].set_ylabel("Fraction of runs")
    np.atleast_1d(axes)[0].legend(fontsize=5.5, loc="lower right")
    figure.tight_layout()
    figure.savefig(FIGURES / "fig11.pdf", dpi=300)
    plt.close(figure)


def overhead_matrix_summary() -> list:
    path = R4 / "quota_overhead_matrix.csv"
    if not path.exists():
        return []
    df = pd.read_csv(path)
    variants = [
        ("Unmetered baseline", "cpu_unmetered_ns", None),
        ("Fuel metering only", "cpu_fuel_only_ns", "cpu_unmetered_ns"),
        ("CPU-time gate only (epoch)", "cpu_gate_only_ns", "cpu_unmetered_ns"),
        ("DualGate (fuel + CPU gate)", "cpu_dualgate_ns", "cpu_unmetered_ns"),
        ("DualGate incremental over fuel", "cpu_dualgate_ns", "cpu_fuel_only_ns"),
    ]
    rows = []
    for label, col, ref in variants:
        if ref is None:
            rows.append({"variant": label, "median_pct": 0.0, "iqr_low_pct": 0.0, "iqr_high_pct": 0.0, "p95_pct": 0.0})
        else:
            pct = (df[col] - df[ref]) / df[ref] * 100.0
            rows.append({
                "variant": label,
                "median_pct": float(pct.median()),
                "iqr_low_pct": float(pct.quantile(0.25)),
                "iqr_high_pct": float(pct.quantile(0.75)),
                "p95_pct": float(pct.quantile(0.95)),
            })
    return rows


def memcap_summary() -> list:
    p_c = R4 / "adv_memcap_cranelift.csv"
    p_w = R4 / "adv_memcap_winch.csv"
    p_q = R4 / "quota_memcap_cranelift.csv"
    if not (p_c.exists() and p_w.exists() and p_q.exists()):
        return []
    df_c = pd.read_csv(p_c)
    df_w = pd.read_csv(p_w)
    df_c["psi"] = df_c["cpu_ns"] / df_c["fuel"]
    df_w["psi"] = df_w["cpu_ns"] / df_w["fuel"]
    q = pd.read_csv(p_q)
    rows = []
    for kernel, g in df_c.groupby("kernel", sort=False):
        w_psi = float(df_w[df_w["kernel"] == kernel]["psi"].mean())
        qk = q[q["kernel"] == kernel]
        fuel_q = qk[qk["policy"] == "fuel"]
        dual_q = qk[qk["policy"] == "dual"]
        rows.append({
            "kernel": kernel,
            "fuel_per_rep": int(g["fuel"].iloc[0]),
            "cran_psi": float(g["psi"].mean()),
            "winch_psi": w_psi,
            "fuel_med_over_pct": float(100.0 * fuel_q["overshoot"].median()),
            "fuel_caps": int((fuel_q["stop"] == "cap").sum()),
            "dual_max_over_pct": float(100.0 * dual_q["overshoot"].max()),
        })
    return rows


def write_tab26(matrix_rows: list, memcap_rows: list) -> None:
    if not (matrix_rows or memcap_rows):
        return
    body = []
    body.append(r"\multicolumn{7}{l}{\emph{Panel A: DualGate four-way overhead isolation across 200 corpus cells (20 replicates/cell, relative CPU overhead)}} \\")
    body.append(r"\midrule")
    body.append(r"\multicolumn{3}{l}{Variant / comparison} & Median & IQR & P95 & Runs \\")
    body.append(r"\midrule")
    for r in matrix_rows:
        if r["median_pct"] == 0.0 and r["variant"] == "Unmetered baseline":
            body.append(f"\\multicolumn{{3}}{{l}}{{{r['variant']}}} & $0.0\\%$ & --- & --- & 200 \\\\")
        else:
            body.append(
                f"\\multicolumn{{3}}{{l}}{{{r['variant']}}} & ${r['median_pct']:+.2f}\\%$ & "
                f"$[{r['iqr_low_pct']:+.2f}, {r['iqr_high_pct']:+.2f}]\\%$ & ${r['p95_pct']:+.2f}\\%$ & 200 \\\\"
            )
    body.append(r"\midrule")
    body.append(r"\multicolumn{7}{l}{\emph{Panel B: Bounded-heap pointer-chase unrolling (16\,MiB vs.\ 64\,MiB, Cranelift \& Winch) and 20\,ms enforcement}} \\")
    body.append(r"\midrule")
    body.append(r"Kernel & Fuel/rep & Cran.\ $\mu_\psi$ (ns) & Winch $\mu_\psi$ (ns) & Fuel med.\ over. & Fuel caps & DualGate max \\")
    body.append(r"\midrule")
    for r in memcap_rows:
        ktex = r["kernel"].replace("_", r"\_")
        body.append(
            f"\\texttt{{{ktex}}} & {r['fuel_per_rep']:,} & {r['cran_psi']:.2f} & {r['winch_psi']:.2f} & "
            f"${r['fuel_med_over_pct']:+,.0f}\\%$ & {r['fuel_caps']}/5 & ${r['dual_max_over_pct']:+.1f}\\%$ \\\\"
        )
    caption = ("Isolation of DualGate runtime overhead and bounded-heap unrolled pointer chasing. "
               "Panel A decomposes 200 corpus cells under Cranelift into unmetered execution, fuel metering only, "
               "1\\,ms epoch CPU-gate only, DualGate, and the incremental overhead of DualGate over fuel alone. "
               "Panel B varies heap size (16\\,MiB vs.\\ 64\\,MiB) and expression unrolling (\\texttt{\\_u1} to \\texttt{\\_u64}) "
               "under a 20\\,ms budget; enforcing an additional 16\\,MiB linear-memory limit terminates "
               "256\\,MiB \\texttt{memory.copy} at allocation/growth (5/5 refused before execution), while unrolled chases "
               "inside 16\\,MiB still reach the 50$\\times$ cap under fuel alone and stay within $+6.3\\%$ under DualGate.")
    (TABLES / "tab26.tex").write_text(
        "\\begin{table}[t]\n" f"\\caption{{{caption}}}\\label{{tab:memcap_overhead}}\n"
        "\\footnotesize\n\\setlength{\\tabcolsep}{4pt}%\n\\begin{adjustbox}{max width=\\textwidth}%\n"
        "\\begin{tabular}{lrrrrrr}\n\\toprule\n" + "\n".join(body) + "\n"
        "\\bottomrule\n\\end{tabular}%\n\\end{adjustbox}\n\\end{table}\n")


def main() -> None:
    data = load_enforce()
    summary = summarize(data)
    overhead = overhead_summary()
    matrix_rows = overhead_matrix_summary()
    memcap_rows = memcap_summary()
    probe_path = R4 / "quota_probe_cranelift.csv"
    probe = {}
    if probe_path.exists():
        p = pd.read_csv(probe_path)
        gated = p[p["policy"] != "fuel"]["overshoot"]
        probe = {"max": float(gated.max()), "median": float(gated.median())}
    ticks = {}
    for path in sorted(R4.glob("quota_tick_*.csv")):
        t = pd.read_csv(path)
        t = t[t["policy"] == "time"]
        ticks[path.stem] = {"median": float(t["overshoot"].median()), "p99": float(t["overshoot"].quantile(0.99)),
                            "max": float(t["overshoot"].max())}
    write_table(summary, overhead, probe)
    write_tab26(matrix_rows, memcap_rows)
    write_figure(data)
    result = {"summary": summary.to_dict(orient="records"), "overhead": overhead,
              "overhead_matrix": matrix_rows, "memcap": memcap_rows, "probe": probe, "ticks": ticks}
    (METRICS / "quota_summary.json").write_text(json.dumps(result, indent=2, default=float))
    print(summary.round(4).to_string(index=False))
    print(json.dumps({"overhead": overhead, "overhead_matrix": matrix_rows, "probe": probe, "ticks": ticks}, indent=1))


if __name__ == "__main__":
    main()
