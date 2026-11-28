#!/usr/bin/env python3
"""Regression for the DFT mini-flow.

  flow     synth + scan insertion + ATPG            (scripts/dft_flow.py)
  equiv    RTL vs scan netlist (scan_en=0), N seeds (tb_equiv)
  scan     ATPG pattern replay on the gate netlist  (tb_scan)
  faults   every stuck-at fault injected in the gate netlist, detection
           compared against the Python fault simulator (tb_scan +FAULTS)
  tap      JTAG TAP vs reference FSM, IDCODE/BYPASS, MBIST over JTAG (tb_tap)
  mbist    March C- memory fault campaign            (tb_mbist)
  mutants  each injected BUG_* must make its test fail

Simulator: Vivado xsim (default on Windows) or Icarus Verilog (--sim iverilog).
Writes docs/test_results.md, docs/mutation_results.md, reports/junit.xml,
reports/regression.json.
"""
import argparse
import functools
import json
import os
import re
import shutil
import subprocess
import sys
import time
from xml.sax.saxutils import escape

print = functools.partial(print, flush=True)
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILD = os.path.join(ROOT, "build")
SIMDIR = os.path.join(BUILD, "sim")

RTL_SCAN = ["rtl/dft_cells.v", "build/mac_scan.v"]
TB_FILES = {
    "tb_scan": RTL_SCAN + ["tb/tb_scan.sv"],
    "tb_equiv": RTL_SCAN + ["rtl/mac_pipe.sv", "tb/tb_equiv.sv"],
    "tb_tap": ["rtl/mac_pipe.sv", "rtl/coef_sram.sv", "rtl/mbist_march.sv", "rtl/jtag_tap.sv",
               "rtl/dft_top.sv", "tb/tb_tap.sv"],
    "tb_mbist": ["rtl/coef_sram.sv", "rtl/mbist_march.sv", "tb/tb_mbist.sv"],
}
MEMS = ["pat_pi.mem", "pat_load.mem", "pat_po.mem", "pat_cap.mem", "fault_expect.mem"]

# (macro, testbench, plusargs, what it breaks)
MUTANTS = [
    ("BUG_SCAN_MUX_INV", "tb_scan", [], "scan flop shifts when it should capture (SE polarity)"),
    ("BUG_XOR_AS_OR", "tb_equiv", ["SEED=1", "CYCLES=3000"], "XOR cell behaves as OR in the gate netlist"),
    ("BUG_TAP_FSM", "tb_tap", ["SEED=1"], "Update-DR + TMS=1 goes to Select-IR"),
    ("BUG_TAP_IR_RESET", "tb_tap", ["SEED=1"], "reset instruction is BYPASS instead of IDCODE"),
    ("BUG_BYPASS_COMB", "tb_tap", ["SEED=1"], "BYPASS is a wire, not a 1-bit register"),
    ("BUG_MARCH_NO_DOWN", "tb_mbist", ["SEED=1", "INTER=100", "INTRA=20", "AFN=50"],
     "March C- descending elements run ascending"),
    ("BUG_MBIST_CMP_MASK", "tb_mbist", ["SEED=1", "INTER=10", "INTRA=10", "AFN=10"],
     "MBIST comparator ignores bit 15"),
    ("BUG_MBIST_ONE_BG", "tb_mbist", ["SEED=1", "INTER=20", "INTRA=100", "AFN=10"],
     "only the solid data background is used"),
]


class Sim:
    def __init__(self, kind):
        self.kind = kind
        if kind == "xsim" and not shutil.which("xvlog"):
            for d in (r"C:\AMDDesignTools\2026.1\Vivado\bin",):
                if os.path.isdir(d):
                    os.environ["PATH"] = d + os.pathsep + os.environ["PATH"]
        self.cache = {}

    def _run(self, cmd, cwd, log):
        with open(log, "w") as f:
            r = subprocess.run(cmd, cwd=cwd, stdout=f, stderr=subprocess.STDOUT,
                               shell=(os.name == "nt"))
        return r.returncode

    def build(self, top, defines=()):
        key = (top, tuple(defines))
        if key in self.cache:
            return self.cache[key]
        name = top + ("_" + "_".join(d.lower() for d in defines) if defines else "")
        d = os.path.join(SIMDIR, name)
        os.makedirs(d, exist_ok=True)
        for m in MEMS:
            src = os.path.join(BUILD, m)
            if os.path.exists(src):
                shutil.copy(src, d)
        files = [os.path.join(ROOT, f) for f in TB_FILES[top]]
        if self.kind == "xsim":
            cmd = ["xvlog", "-sv", "-i", BUILD] + sum((["-d", x] for x in defines), []) + files
            if self._run(cmd, d, os.path.join(d, "compile.txt")):
                raise RuntimeError(f"xvlog failed for {name}: see {d}\\compile.txt")
            cmd = ["xelab", top, "-s", "snap", "-timescale", "1ns/1ps", "-debug", "off"]
            if self._run(cmd, d, os.path.join(d, "elab.txt")):
                raise RuntimeError(f"xelab failed for {name}: see {d}\\elab.txt")
        else:
            cmd = ["iverilog", "-g2012", "-I", BUILD, "-s", top, "-o", "sim.vvp"] + \
                  [f"-D{x}" for x in defines] + files
            if self._run(cmd, d, os.path.join(d, "compile.txt")):
                print(open(os.path.join(d, "compile.txt"), errors="replace").read()[-3000:])
                raise RuntimeError(f"iverilog failed for {name}: see {d}/compile.txt")
        self.cache[key] = d
        return d

    def run(self, top, plusargs=(), defines=(), tag="run"):
        try:
            d = self.build(top, defines)
        except RuntimeError as e:
            return f"BUILD FAILED: {e}", 0.0
        log = os.path.join(d, f"{tag}.txt")
        t0 = time.time()
        if self.kind == "xsim":
            opts = ["-R"] + [x for p in plusargs for x in ("-testplusarg", p)]
            with open(os.path.join(d, f"{tag}_opts.txt"), "w") as f:
                f.write("\n".join(opts) + "\n")
            self._run(["xsim", "snap", "-f", f"{tag}_opts.txt"], d, log)
        else:
            self._run(["vvp", "-n", "sim.vvp"] + [f"+{p}" for p in plusargs], d, log)
        out = open(log, errors="replace").read()
        return out, time.time() - t0


def grab(rx, text):
    m = re.search(rx, text)
    return {k: (int(v) if v.isdigit() else v) for k, v in m.groupdict().items()} if m else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sim", choices=["xsim", "iverilog"], default="xsim" if os.name == "nt" else "iverilog")
    ap.add_argument("--seeds", type=int, default=4)
    ap.add_argument("--cycles", type=int, default=20000)
    ap.add_argument("--fault-stride", type=int, default=1, help="inject every k-th fault (1 = all)")
    ap.add_argument("--no-faults", action="store_true")
    ap.add_argument("--inter", type=int, default=100)
    ap.add_argument("--intra", type=int, default=50)
    ap.add_argument("--afn", type=int, default=200)
    ap.add_argument("--no-mutants", action="store_true")
    ap.add_argument("--only", default="", help="comma list of steps")
    a = ap.parse_args()
    steps = set(a.only.split(",")) if a.only else {"flow", "equiv", "scan", "faults", "tap", "mbist", "mutants"}
    if a.no_faults:
        steps.discard("faults")
    if a.no_mutants:
        steps.discard("mutants")
    sim = Sim(a.sim)
    cases = []          # (suite, name, passed, seconds, details dict, log tail)
    t_start = time.time()

    def record(suite, name, passed, secs, details, out=""):
        cases.append({"suite": suite, "name": name, "passed": bool(passed), "seconds": round(secs, 1),
                      "details": details, "tail": "\n".join(out.strip().splitlines()[-15:]) if not passed else ""})
        print(f"[{'PASS' if passed else 'FAIL'}] {suite}/{name} ({secs:.1f}s) {details}")

    # ------------------------------------------------------------ flow
    atpg = None
    if "flow" in steps or not os.path.exists(os.path.join(ROOT, "reports", "atpg.json")):
        t0 = time.time()
        r = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "dft_flow.py")], cwd=ROOT,
                           capture_output=True, text=True)
        print(r.stdout)
        ok = r.returncode == 0
        atpg = json.load(open(os.path.join(ROOT, "reports", "atpg.json"))) if ok else None
        record("flow", "synth_scan_atpg", ok and atpg["faults"]["test_coverage"] >= 99.0, time.time() - t0,
               {"fault_coverage": atpg and atpg["faults"]["fault_coverage"],
                "test_coverage": atpg and atpg["faults"]["test_coverage"],
                "patterns": atpg and atpg["patterns"]}, r.stdout + r.stderr)
    atpg = atpg or json.load(open(os.path.join(ROOT, "reports", "atpg.json")))

    # ----------------------------------------------------------- equiv
    if "equiv" in steps:
        for s in range(1, a.seeds + 1):
            out, secs = sim.run("tb_equiv", [f"SEED={s}", f"CYCLES={a.cycles}"], tag=f"seed{s}")
            r = grab(r"EQUIV_RESULT seed=(?P<seed>\d+) cycles=(?P<cycles>\d+) results=(?P<results>\d+) "
                     r"checks=(?P<checks>\d+) mismatches=(?P<mismatches>\d+)", out)
            record("equiv", f"seed{s}", r and "TEST PASSED" in out, secs, r or {}, out)

    # ------------------------------------------------------------ scan
    if "scan" in steps:
        out, secs = sim.run("tb_scan", [], tag="patterns")
        r = grab(r"SCAN_RESULT patterns=(?P<patterns>\d+) chain=(?P<chain>\d+) checks=(?P<checks>\d+) "
                 r"mismatches=(?P<mismatches>\d+)", out)
        record("scan", "pattern_replay", r and "TEST PASSED" in out, secs, r or {}, out)

    if "faults" in steps:
        plus = ["FAULTS", f"STRIDE={a.fault_stride}"]
        out, secs = sim.run("tb_scan", plus, tag="faults")
        r = grab(r"FAULT_RESULT injected=(?P<injected>\d+) detected=(?P<detected>\d+) predicted=(?P<predicted>\d+) "
                 r"agree=(?P<agree>\d+) disagree=(?P<disagree>\d+)", out)
        record("scan", "fault_injection", r and "TEST PASSED" in out, secs, r or {}, out)

    # ------------------------------------------------------------- tap
    if "tap" in steps:
        for s in range(1, a.seeds + 1):
            out, secs = sim.run("tb_tap", [f"SEED={s}"], tag=f"seed{s}")
            r = grab(r"TAP_RESULT seed=(?P<seed>\d+) checks=(?P<checks>\d+) errors=(?P<errors>\d+) "
                     r"arcs=(?P<arcs>\d+)/32", out)
            record("tap", f"seed{s}", r and "TEST PASSED" in out, secs, r or {}, out)

    # ----------------------------------------------------------- mbist
    if "mbist" in steps:
        out, secs = sim.run("tb_mbist", ["SEED=1", f"INTER={a.inter}", f"INTRA={a.intra}", f"AFN={a.afn}"],
                            tag="seed1")
        r = grab(r"MBIST_RESULT seed=(?P<seed>\d+) cycles_per_run=(?P<cycles>\d+) fault_free_fail=(?P<ff_fail>\d+) "
                 r"injected=(?P<injected>\d+) escapes=(?P<escapes>\d+)", out) or {}
        r["classes"] = {m.group(1): [int(m.group(2)), int(m.group(3))] for m in
                        re.finditer(r"MBIST_CLASS (\w+) injected=(\d+) detected=(\d+)", out)}
        record("mbist", "march_c_campaign", "TEST PASSED" in out, secs, r, out)

    # --------------------------------------------------------- mutants
    if "mutants" in steps:
        for macro, top, plus, what in MUTANTS:
            try:
                out, secs = sim.run(top, plus, defines=[macro], tag="mutant")
                caught = "TEST PASSED" not in out and not out.startswith("BUILD FAILED")
            except RuntimeError as e:
                out, secs, caught = str(e), 0.0, False
            record("mutants", macro, caught, secs, {"test": top, "breaks": what,
                                                   "result": "caught" if caught else "ESCAPED"}, out)

    # --------------------------------------------------------- reports
    total = len(cases)
    npass = sum(c["passed"] for c in cases)
    os.makedirs(os.path.join(ROOT, "reports"), exist_ok=True)
    os.makedirs(os.path.join(ROOT, "docs"), exist_ok=True)
    summary = {"simulator": a.sim, "cases": total, "passed": npass, "failed": total - npass,
               "runtime_s": round(time.time() - t_start, 1), "atpg": atpg, "results": cases}
    json.dump(summary, open(os.path.join(ROOT, "reports", "regression.json"), "w"), indent=2)

    suites = {}
    for c in cases:
        suites.setdefault(c["suite"], []).append(c)
    J = ['<?xml version="1.0" encoding="UTF-8"?>',
         f'<testsuites tests="{total}" failures="{total - npass}">']
    for s, cs in suites.items():
        J.append(f'  <testsuite name="{s}" tests="{len(cs)}" failures="{sum(not c["passed"] for c in cs)}">')
        for c in cs:
            J.append(f'    <testcase classname="{s}" name="{c["name"]}" time="{c["seconds"]}">')
            if not c["passed"]:
                J.append(f'      <failure message="failed">{escape(c["tail"])}</failure>')
            J.append("    </testcase>")
        J.append("  </testsuite>")
    J.append("</testsuites>")
    open(os.path.join(ROOT, "reports", "junit.xml"), "w", newline="\n").write("\n".join(J) + "\n")

    md = [f"# Test results ({a.sim})", "",
          f"{npass}/{total} cases passed. Runtime {summary['runtime_s']} s.", ""]
    f = atpg["faults"]
    md += ["## ATPG", "",
           f"- {atpg['gates']} gates, {atpg['flops']} scan flops (1 chain), {f['total']} stuck-at faults",
           f"- {atpg['patterns']} patterns, {atpg['test_cycles']} test cycles",
           f"- Fault coverage {f['fault_coverage']:.2f}%, test coverage {f['test_coverage']:.2f}% "
           f"({f['UT']} proven untestable, {f['AB']} aborted)", "",
           "Full table: [atpg_report.md](atpg_report.md)", ""]
    for s, cs in suites.items():
        if s == "mutants":
            continue
        md += [f"## {s}", "", "| Case | Result | Time (s) | Details |", "|---|---|---:|---|"]
        for c in cs:
            det = ", ".join(f"{k}={v}" for k, v in c["details"].items() if k != "classes")
            md.append(f"| {c['name']} | {'PASS' if c['passed'] else '**FAIL**'} | {c['seconds']} | {det} |")
            if "classes" in c["details"]:
                md += ["", "| Memory fault class | Injected | Detected |", "|---|---:|---:|"]
                md += [f"| {k} | {v[0]} | {v[1]} |" for k, v in c["details"]["classes"].items()]
        md.append("")
    open(os.path.join(ROOT, "docs", "test_results.md"), "w", newline="\n").write("\n".join(md) + "\n")

    if "mutants" in suites:
        mu = suites["mutants"]
        mm = ["# Mutation results", "",
              f"{sum(c['passed'] for c in mu)}/{len(mu)} injected bugs caught ({a.sim}).", "",
              "| Macro | Breaks | Caught by | Result |", "|---|---|---|---|"]
        for c in mu:
            mm.append(f"| `{c['name']}` | {c['details']['breaks']} | {c['details']['test']} | "
                      f"{'caught' if c['passed'] else '**ESCAPED**'} |")
        open(os.path.join(ROOT, "docs", "mutation_results.md"), "w", newline="\n").write("\n".join(mm) + "\n")

    print(f"\nREGRESSION {npass}/{total} passed in {summary['runtime_s']} s")
    return 0 if npass == total else 1


if __name__ == "__main__":
    sys.exit(main())
