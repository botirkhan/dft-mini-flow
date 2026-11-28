#!/usr/bin/env python3
"""DFT mini-flow for the pipelined MAC:

  1. synth     Yosys -> generic gates + plain D flops      (build/mac_synth.json)
  2. scan      replace every flop with a mux-D scan flop,  (build/mac_scan.v)
               stitch one chain scan_in -> ... -> scan_out
  3. atpg      stuck-at fault list, random-pattern phase with fault dropping,
               PODEM for the rest, reverse-order compaction, final fault sim
  4. export    scan patterns + expected responses for the gate-level testbench,
               a fault-injection include (force/release per fault) and the
               fault simulator's detect/no-detect prediction for every fault
  5. report    reports/atpg.json, docs/atpg_report.md (coverage per block)

Usage: python scripts/dft_flow.py [--seed N] [--backtracks N] [--no-synth]
"""
import argparse
import functools
import json
import os
import random
import subprocess
import sys
import time

print = functools.partial(print, flush=True)
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from dft.netlist import Netlist, write_scan_verilog          # noqa: E402
from dft.faultsim import FaultSim                            # noqa: E402
from dft.podem import Podem                                  # noqa: E402
from dft.satatpg import sat_generate                         # noqa: E402

BUILD = os.path.join(ROOT, "build")


def run_yosys(script="scripts/synth.ys", log="build/synth.log"):
    os.makedirs(BUILD, exist_ok=True)
    args = ["-q", "-s", script, "-l", log]
    exe = os.environ.get("YOSYS")
    if exe:
        cmd = [exe] + args
    else:
        cmd = [sys.executable, "-c",
               "import sys, yowasp_yosys as y; sys.argv=['yosys']+sys.argv[1:]; y._run_yosys_argv()"] + args
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    if r.returncode != 0:
        print(r.stdout, r.stderr)
        raise SystemExit("yosys failed")


def bits_str(bits):
    """MSB-first string so that $readmemb gives vec[i] = bits[i]."""
    return "".join(str(b) for b in reversed(bits))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--backtracks", type=int, default=2000)
    ap.add_argument("--batch", type=int, default=64)
    ap.add_argument("--no-synth", action="store_true")
    a = ap.parse_args()
    rng = random.Random(a.seed)
    t0 = time.time()

    # ---------------------------------------------------------- 1. synth
    if not a.no_synth:
        print("[synth] yosys scripts/synth.ys")
        run_yosys()
        run_yosys("scripts/synth_ctrl.ys", "build/synth_ctrl.log")      # TAP + MBIST size check
    nl = Netlist.from_yosys_json(os.path.join(BUILD, "mac_synth.json"))
    kinds = {}
    for g in nl.gates:
        kinds[g.kind] = kinds.get(g.kind, 0) + 1
    print(f"[synth] {len(nl.gates)} gates, {len(nl.flops)} flops, {len(nl.all_nets())} nets")

    # ----------------------------------------------------------- 2. scan
    write_scan_verilog(nl, os.path.join(BUILD, "mac_scan.v"))
    print(f"[scan]  1 chain, {len(nl.flops)} scan flops -> build/mac_scan.v")

    # ----------------------------------------------------------- 3. atpg
    fs = FaultSim(nl)
    faults = fs.fault_list()
    nin = len(fs.inputs)
    print(f"[atpg]  {len(faults)} stuck-at faults ({len(faults)//2} nets x SA0/SA1), "
          f"{nin} inputs ({len(nl.pi_nets())} PI + {len(nl.flops)} PPI), {len(fs.outputs)} outputs")

    patterns = []        # fully specified input vectors
    remaining = list(faults)

    # random phase: keep a pattern only if it is the first to catch some fault
    idle = 0
    rnd_batches = 0
    while remaining and idle < 2 and rnd_batches < 64:
        vecs = [[rng.getrandbits(1) for _ in range(nin)] for _ in range(a.batch)]
        val, mask = fs.good_sim(vecs)
        first = {}
        still = []
        for f in remaining:
            d = fs.detect(f, val, mask)
            if d:
                k = (d & -d).bit_length() - 1
                first.setdefault(k, []).append(f)
            else:
                still.append(f)
        keep = sorted(first)
        for k in keep:
            patterns.append(vecs[k])
        rnd_batches += 1
        idle = idle + 1 if len(remaining) - len(still) < 1 else 0
        remaining = still
    n_random = len(patterns)
    print(f"[atpg]  random phase: {rnd_batches} batches, kept {n_random} patterns, "
          f"{len(faults) - len(remaining)} faults detected, {len(remaining)} left")

    # deterministic phase
    pod = Podem(nl, fs, backtrack_limit=a.backtracks)
    status = {}
    n_pod = n_sat = n_sat_ut = 0
    t1 = time.time()
    queue = list(remaining)
    remaining_set = {f.key() for f in queue}
    for f in queue:
        if f.key() not in remaining_set:
            continue
        res, cube = pod.generate(f)
        if res == "AB":                       # PODEM gave up: SAT decides it
            res, cube = sat_generate(nl, fs, f)
            n_sat += res == "DT"
            n_sat_ut += res == "UT"
        if res != "DT":
            status[f.key()] = res
            remaining_set.discard(f.key())
            continue
        vec = [cube.get(n, rng.getrandbits(1)) for n in fs.inputs]
        val, mask = fs.good_sim([vec])
        if not fs.detect(f, val, mask):
            raise SystemExit(f"PODEM cube does not detect {nl.name(f.net)} SA{f.sa}")
        n_pod += 1
        patterns.append(vec)
        for g in queue:
            if g.key() in remaining_set and fs.detect(g, val, mask):
                remaining_set.discard(g.key())
    n_ut = sum(1 for v in status.values() if v == "UT")
    n_ab = sum(1 for v in status.values() if v == "AB")
    print(f"[atpg]  PODEM: {n_pod} patterns, {n_ut} proven untestable, {n_ab} aborted "
          f"(SAT fallback: {n_sat} tests, {n_sat_ut} proven untestable; {time.time() - t1:.1f}s)")

    # reverse-order compaction
    before = len(patterns)
    val, mask = fs.good_sim(patterns)
    det_mask = {f.key(): fs.detect(f, val, mask) for f in faults}
    needed = set()
    covered = set()
    for k in reversed(range(len(patterns))):
        bit = 1 << k
        new = [key for key, d in det_mask.items() if key not in covered and d & bit]
        if new:
            needed.add(k)
            covered.update(new)
    patterns = [p for k, p in enumerate(patterns) if k in needed]
    print(f"[atpg]  compaction: {before} -> {len(patterns)} patterns")

    # final fault simulation, no dropping
    val, mask = fs.good_sim(patterns)
    q_nets = {fl.q for fl in nl.flops}
    for f in faults:
        d = fs.detect(f, val, mask)
        if d:
            f.status = "DT"
            f.pattern = (d & -d).bit_length() - 1
        elif f.net in q_nets:
            f.status = "DC"            # caught by the chain flush test
        else:
            f.status = status.get(f.key(), "UD")
    responses = fs.responses(patterns)

    # --------------------------------------------------------- 4. export
    npi, npo, nch = len(nl.pi_nets()), len(nl.po_nets()), len(nl.flops)
    with open(os.path.join(BUILD, "pat_pi.mem"), "w", newline="\n") as fpi, \
         open(os.path.join(BUILD, "pat_load.mem"), "w", newline="\n") as fld, \
         open(os.path.join(BUILD, "pat_po.mem"), "w", newline="\n") as fpo, \
         open(os.path.join(BUILD, "pat_cap.mem"), "w", newline="\n") as fcp:
        for vec, resp in zip(patterns, responses):
            fpi.write(bits_str(vec[:npi]) + "\n")
            fld.write(bits_str(vec[npi:]) + "\n")
            fpo.write(bits_str(resp[:npo]) + "\n")
            fcp.write(bits_str(resp[npo:]) + "\n")
    with open(os.path.join(BUILD, "fault_expect.mem"), "w", newline="\n") as fe:
        for f in faults:
            fe.write(("1" if f.status in ("DT", "DC") else "0") + "\n")

    pi_cat = ", ".join(p for p, _ in reversed(nl.inputs))
    po_cat = ", ".join(p for p, _ in reversed(nl.outputs))
    L = ["// generated by scripts/dft_flow.py -- do not edit",
         f"`define NCHAIN {nch}", f"`define NPI {npi}", f"`define NPO {npo}",
         f"`define NPAT {len(patterns)}", f"`define NFAULT {len(faults)}",
         f"`define PI_CONCAT {{{pi_cat}}}", f"`define PO_CONCAT {{{po_cat}}}"]
    open(os.path.join(BUILD, "scan_params.svh"), "w", newline="\n").write("\n".join(L) + "\n")

    # DUT port declarations + instance for the testbenches
    D = ["// generated by scripts/dft_flow.py -- MAC scan netlist ports and instance"]
    for p, bits in nl.inputs + nl.outputs:
        D.append(f"wire {'[%d:0] ' % (len(bits)-1) if len(bits) > 1 else ''}{p};")
    D.append(f"assign {{{pi_cat}}} = pi_vec;")
    D.append(f"assign po_vec = {{{po_cat}}};")
    conns = ", ".join(f".{p}({p})" for p, _ in nl.inputs + nl.outputs)
    D.append(f"mac_scan dut (.clk(clk), .scan_en(scan_en), .scan_in(scan_in), .scan_out(scan_out), {conns});")
    open(os.path.join(BUILD, "scan_dut.svh"), "w", newline="\n").write("\n".join(D) + "\n")

    F = ["// generated by scripts/dft_flow.py: one stuck-at fault per id",
         "task inject_fault(input integer id);", "  case (id)"]
    R = ["task release_fault(input integer id);", "  case (id)"]
    for i, f in enumerate(faults):
        F.append(f"    {i}: force dut.n{f.net} = 1'b{f.sa};")
        R.append(f"    {i}: release dut.n{f.net};")
    F += ["    default: ;", "  endcase", "endtask"]
    R += ["    default: ;", "  endcase", "endtask"]
    open(os.path.join(BUILD, "fault_inject.svh"), "w", newline="\n").write("\n".join(F + R) + "\n")
    with open(os.path.join(BUILD, "fault_list.txt"), "w", newline="\n") as fl:
        fl.write("# id net_id net_name stuck_at block status first_pattern\n")
        for i, f in enumerate(faults):
            fl.write(f"{i} n{f.net} {nl.name(f.net)} SA{f.sa} {f.block} {f.status} "
                     f"{'-' if f.pattern is None else f.pattern}\n")

    # --------------------------------------------------------- 5. report
    def tally(fl):
        c = {s: 0 for s in ("DT", "DC", "UT", "AB", "UD")}
        for f in fl:
            c[f.status] += 1
        tot = len(fl)
        det = c["DT"] + c["DC"]
        c["total"] = tot
        c["fault_coverage"] = round(100.0 * det / tot, 2) if tot else 0.0
        c["test_coverage"] = round(100.0 * det / (tot - c["UT"]), 2) if tot - c["UT"] else 0.0
        return c

    blocks = {}
    for b in ("operand_regs", "multiplier", "accumulator", "control"):
        blocks[b] = tally([f for f in faults if f.block == b])
    summary = tally(faults)
    rep = {
        "design": nl.top,
        "gates": len(nl.gates), "gate_kinds": kinds, "flops": len(nl.flops), "nets": len(nl.all_nets()),
        "scan_chains": 1, "chain_length": nch,
        "faults": summary, "blocks": blocks,
        "patterns": len(patterns), "random_patterns_kept": n_random, "podem_patterns": n_pod, "sat_tests": n_sat, "sat_proven_untestable": n_sat_ut,
        "patterns_before_compaction": before,
        "shift_cycles_per_pattern": nch, "test_cycles": (len(patterns) + 1) * (nch + 1),
        "seed": a.seed, "backtrack_limit": a.backtracks,
        "untestable": [f"{nl.name(f.net)} SA{f.sa}" for f in faults if f.status == "UT"],
        "aborted": [f"{nl.name(f.net)} SA{f.sa}" for f in faults if f.status == "AB"],
        "runtime_s": round(time.time() - t0, 1),
    }
    for ctl in ("jtag_tap", "mbist_march"):
        st = os.path.join(BUILD, f"stat_{ctl}.txt")
        if os.path.exists(st):
            import re
            m = re.search(r"(\d+)\s+cells", open(st).read())
            rep.setdefault("controller_cells", {})[ctl] = int(m.group(1)) if m else None
    os.makedirs(os.path.join(ROOT, "reports"), exist_ok=True)
    json.dump(rep, open(os.path.join(ROOT, "reports", "atpg.json"), "w"), indent=2)

    md = ["# ATPG report (stuck-at, full scan)", "",
          f"Generated by `scripts/dft_flow.py --seed {a.seed}`.", "",
          f"- Netlist: {len(nl.gates)} gates + {len(nl.flops)} flops (Yosys generic cells)",
          f"- Scan: 1 chain x {nch} mux-D scan flops",
          f"- Fault universe: {summary['total']} stuck-at faults (SA0/SA1 on every net)",
          f"- Patterns: {len(patterns)} after compaction ({n_random} random-phase + {n_pod} PODEM = {before} before)",
          f"- Test length: {rep['test_cycles']} clock cycles (shift + capture)", "",
          "| Block | Faults | Detected (ATPG) | Detected (chain test) | Untestable | Aborted | Fault cov. | Test cov. |",
          "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for b, c in list(blocks.items()) + [("**total**", summary)]:
        md.append(f"| {b} | {c['total']} | {c['DT']} | {c['DC']} | {c['UT']} | {c['AB']} | "
                  f"{c['fault_coverage']:.2f}% | {c['test_coverage']:.2f}% |")
    md += ["", "Fault coverage = detected / all faults. Test coverage = detected / (all - proven untestable).",
           "A fault is marked untestable only when it is proven redundant: PODEM exhausted its search, or the",
           "SAT miter (good vs faulty cone) was UNSAT. The chain test is a 0011 flush through all scan flops;",
           "it is credited only for flop-output faults that no ATPG pattern caught."]
    if rep["untestable"]:
        md += ["", "Proven untestable: " + ", ".join(f"`{s}`" for s in rep["untestable"][:40])
               + (" ..." if len(rep["untestable"]) > 40 else "")]
    if rep["aborted"]:
        md += ["", "Aborted: " + ", ".join(f"`{s}`" for s in rep["aborted"])]
    os.makedirs(os.path.join(ROOT, "docs"), exist_ok=True)
    open(os.path.join(ROOT, "docs", "atpg_report.md"), "w", newline="\n").write("\n".join(md) + "\n")

    print(f"[atpg]  fault coverage {summary['fault_coverage']:.2f}%, test coverage "
          f"{summary['test_coverage']:.2f}%, {len(patterns)} patterns ({rep['runtime_s']}s)")
    for b, c in blocks.items():
        print(f"        {b:13s} {c['total']:5d} faults  FC {c['fault_coverage']:6.2f}%  TC {c['test_coverage']:6.2f}%")
    return 0


if __name__ == "__main__":
    sys.exit(main())
