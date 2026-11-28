# DFT Mini-Flow: Scan, ATPG, JTAG & MBIST on a Pipelined MAC

[![ci](https://github.com/botirkhan/dft-mini-flow/actions/workflows/ci.yml/badge.svg)](https://github.com/botirkhan/dft-mini-flow/actions/workflows/ci.yml)

This repo is a small open-source design-for-test flow built around the 3-stage pipelined MAC from [mac-asic-sky130](https://github.com/botirkhan/mac-asic-sky130). It covers:

- **Synthesis**: Yosys maps the MAC to generic gates and plain D flops.
- **Scan insertion**: a Python script swaps every flop for a mux-D scan flop and stitches them into one chain.
- **Stuck-at ATPG**: written from scratch in Python. It runs random patterns with fault dropping, then **PODEM** (SCOAP-guided), then a **SAT** fallback for faults PODEM gives up on, then reverse-order compaction. It reports coverage per block.
- **Gate-level validation in Vivado xsim**: the patterns are replayed on the scan netlist, and **every stuck-at fault is injected** with `force`. Each fault's detected/not-detected result must match the Python fault simulator.
- **IEEE 1149.1 JTAG TAP**: 16-state FSM with IDCODE, BYPASS and an MBIST instruction.
- **March C- MBIST** for a 64×16 coefficient SRAM, run against a memory fault model (stuck-at, transition, coupling and address-decoder faults).

Eight bugs are injected on purpose (`ifdef BUG_*`) to show that the checks catch real defects.

## Results

All numbers come from `run_sim.bat` on Vivado xsim 2026.1: **20/20 regression cases pass** ([test_results.md](docs/test_results.md), [mutation_results.md](docs/mutation_results.md)).

### ATPG (stuck-at, full scan) — [atpg_report.md](docs/atpg_report.md)

| | |
|---|---|
| Netlist | 2,164 gates + 112 flops (Yosys generic cells), 1 scan chain × 112 |
| Fault universe | **4,624** stuck-at faults (SA0/SA1 on every net) |
| Patterns | **48** after compaction (74 random + 5 PODEM = 79 before); 5,537 test cycles |
| Fault coverage | **99.98%** (4,623 / 4,624) |
| Test coverage | **100.00%**: the one undetected fault was proven redundant by the SAT fallback (UNSAT) after PODEM aborted |
| Runtime | ~5 s in Python (synthesis + scan + ATPG) |

| Block | Faults | Fault cov. | Test cov. |
|---|---:|---:|---:|
| operand_regs | 192 | 100.00% | 100.00% |
| multiplier | 3,522 | 99.97% | 100.00% |
| accumulator | 868 | 100.00% | 100.00% |
| control | 42 | 100.00% | 100.00% |

### Gate-level validation (xsim)

| Check | Result |
|---|---|
| RTL vs scan netlist (`scan_en=0`), 4 seeds × 20,000 cycles | **3,358,832** output-bit checks, 59,130 MAC results, **0 mismatches** |
| ATPG pattern replay on the scan netlist (flush + 48 patterns) | 7,408 bit checks, **0 mismatches** |
| Every stuck-at fault injected with `force` | **4,624 / 4,624** agree with the Python fault simulator (4,623 detected, plus the 1 redundant fault not detected, as predicted). 757 s |

### JTAG TAP and MBIST (xsim)

| Check | Result |
|---|---|
| TAP vs reference 1149.1 FSM, 4 seeds | 22,881 checks, 0 errors, **32/32 state arcs** covered every seed |
| IDCODE / Capture-IR / BYPASS / unused opcode | `0x10DF70A3` read after reset, IR captures `0101`, BYPASS is a 1-bit delay |
| MBIST over JTAG | fault-free SRAM passes; SA1 at word 10 bit 3 fails (13 read errors) |
| March C-, 5 backgrounds, 64×16 SRAM | 3,202 cycles per run; fault-free run passes |
| Memory fault campaign | **5,196 / 5,196** detected: SAF 2,048/2,048, TF 2,048/2,048, coupling between words 600/600, coupling within a word 300/300, address-decoder 200/200 |
| Controller size (Yosys `synth`) | TAP 149 cells, MBIST 251 cells |

### Injected bugs: 8/8 caught

| Macro | What it breaks | Caught by |
|---|---|---|
| `BUG_SCAN_MUX_INV` | scan flop SE polarity inverted | chain flush in `tb_scan` |
| `BUG_XOR_AS_OR` | XOR cell computes OR | RTL-vs-netlist `tb_equiv` |
| `BUG_TAP_FSM` | Update-DR + TMS=1 goes to Select-IR | reference FSM in `tb_tap` |
| `BUG_TAP_IR_RESET` | reset instruction is BYPASS, not IDCODE | IDCODE check in `tb_tap` |
| `BUG_BYPASS_COMB` | BYPASS is a wire instead of a flop | BYPASS delay check in `tb_tap` |
| `BUG_MARCH_NO_DOWN` | descending March elements run ascending | coupling-fault escapes in `tb_mbist` |
| `BUG_MBIST_CMP_MASK` | comparator ignores bit 15 | stuck-at escapes in `tb_mbist` |
| `BUG_MBIST_ONE_BG` | only the solid data background | intra-word coupling escapes in `tb_mbist` |

CI (GitHub Actions, Ubuntu) runs Verilator `-Wall` lint, the full Python flow, and the same regression on Icarus Verilog with every 10th fault injected.

## How it works

### 1. Synthesis and scan insertion

`scripts/synth.ys` runs `synth -flatten`, then `dfflegalize -cell $_DFF_P_` (clock enables and the sync reset become logic in front of plain flops), then `abc -g AND,NAND,OR,NOR,XOR,XNOR,ANDNOT,ORNOT,MUX`. `scripts/dft/netlist.py` reads the JSON netlist, sorts the gates topologically and writes `build/mac_scan.v`:

- each of the 112 flops becomes a `DFT_SDFF`: `Q <= SE ? SI : D`
- the chain is `scan_in → a1[0] … acc_out[39] … v3 → scan_out`, in name order
- every net is a named wire `n<id>`, so the testbench can force a fault on it by name

The cell library is `rtl/dft_cells.v`, with one module per gate type.

### 2. ATPG (`scripts/dft_flow.py`, `scripts/dft/`)

Under full scan, every flop Q is a pseudo-primary input and every flop D is a pseudo-primary output. That gives a combinational problem with 148 inputs (36 PI + 112 PPI) and 154 outputs (42 PO + 112 PPO).

| Step | File | What it does |
|---|---|---|
| Fault list | `faultsim.py` | SA0 + SA1 on every net that drives something (stem faults), tagged with its block |
| Fault simulation | `faultsim.py` | bit-parallel: patterns are packed into Python ints, and each faulty machine re-evaluates only the changed gates in its fanout cone |
| Random phase | `dft_flow.py` | batches of 64 random patterns; a pattern is kept only if it is the first to detect some fault |
| PODEM | `podem.py` | 3-valued good/faulty implication, D-frontier objectives, backtrace guided by SCOAP CC0/CC1, 2,000-backtrack limit |
| SAT fallback | `satatpg.py` | for aborted faults: a Tseitin miter of the good circuit vs the faulty cone (CaDiCaL via `python-sat`). SAT gives a test; UNSAT proves the fault redundant |
| Compaction | `dft_flow.py` | reverse-order fault simulation drops patterns that detect nothing new |
| Export | `dft_flow.py` | `pat_*.mem` load/PI/PO/capture vectors, `fault_inject.svh` (force/release per fault), `fault_expect.mem` (the simulator's prediction) |

I cross-checked the SAT engine against the fault simulator on 300 random faults: every SAT-generated cube detected its fault.

### 3. Scan test protocol (`tb/tb_scan.sv`)

The test starts with a chain flush (0011… through all 112 cells). Then, for each pattern: shift the load vector in with `scan_en=1` while the previous capture shifts out and is compared, set `scan_en=0`, apply the PIs, compare the POs, and pulse one capture clock. In `+FAULTS` mode the same sequence runs once per injected fault and stops at the first mismatch.

### 4. JTAG TAP (`rtl/jtag_tap.sv`)

- **TAP FSM**: all 16 states, async `TRST_N`, and TMS=1 ×5 resets from any state.
- **Instruction register**: 4 bits. Capture-IR loads `0101`, and the IR resets to IDCODE.
- **Instructions**: `0001` IDCODE (`0x10DF70A3`, a made-up part number), `1111` BYPASS (also every unused opcode), and `1000` MBIST. MBIST is a 16-bit DR: Update starts a run, and Capture reads `{err_count, fail, done, busy}`.
- **Timing**: shift registers move on the rising TCK edge, while TDO and the IR/DR update registers change on the falling edge.
- **Clock crossing**: TCK and CLK are asynchronous. The start request crosses as a toggle through a 2-flop synchronizer, and the status bits come back through 2-flop synchronizers (they are quasi-static once a run finishes).

### 5. MBIST (`rtl/mbist_march.sv`, `rtl/coef_sram.sv`)

March C- is `{⇕(w0); ⇑(r0,w1); ⇑(r1,w0); ⇓(r0,w1); ⇓(r1,w0); ⇕(r0)}`, which is 10N operations per data background. It runs with 5 backgrounds (`0000, 5555, 3333, 0F0F, 00FF`) so it also catches coupling between bits of the same word. The controller issues one operation per clock and checks each read one cycle later, because the SRAM has 1-cycle read latency. A run over 64 words takes 3,202 cycles.

`coef_sram.sv` is a behavioral SRAM with one injectable fault:

- SA0/SA1
- transition up/down
- inversion coupling (CFin ↑/↓)
- idempotent coupling (CFid ↑0/↑1/↓0/↓1), between words and within a word
- address-decoder fault: address v lands on address a

## Running it

```
run_sim.bat                     # Windows + Vivado 2026.1: full regression (~20 min), writes docs/ and reports/
quick_sim.bat                   # 1 seed, every 20th fault, small MBIST campaign (~2 min)
python scripts/dft_flow.py      # synthesis + scan + ATPG only (needs: pip install yowasp-yosys python-sat)
python scripts/run_regression.py --sim iverilog --fault-stride 10    # Linux / CI with Icarus Verilog
```

## Files

```
rtl/mac_pipe.sv          3-stage pipelined MAC (the core under test)
rtl/dft_cells.v          generic gate cells + mux-D scan flop (BUG_SCAN_MUX_INV, BUG_XOR_AS_OR)
rtl/jtag_tap.sv          IEEE 1149.1 TAP + IR + IDCODE/BYPASS/MBIST DRs (BUG_TAP_FSM, BUG_TAP_IR_RESET, BUG_BYPASS_COMB)
rtl/mbist_march.sv       March C- controller, 5 backgrounds (BUG_MARCH_NO_DOWN, BUG_MBIST_CMP_MASK, BUG_MBIST_ONE_BG)
rtl/coef_sram.sv         64x16 SRAM model with injectable memory faults (simulation only)
rtl/dft_top.sv           MAC + SRAM + MBIST + TAP, TCK/CLK synchronizers
scripts/synth.ys         Yosys synthesis of the MAC for DFT
scripts/synth_ctrl.ys    Yosys synthesis check of the TAP and MBIST controllers
scripts/dft/             netlist model, fault simulator, PODEM, SAT ATPG
scripts/dft_flow.py      synth -> scan -> ATPG -> pattern/fault export -> reports
scripts/run_regression.py    xsim / Icarus regression + mutants -> docs/, reports/junit.xml
tb/tb_scan.sv            pattern replay + fault-injection campaign on the gate netlist
tb/tb_equiv.sv           RTL vs scan netlist (scan_en=0), constrained random
tb/tb_tap.sv             TAP vs reference FSM, IDCODE/BYPASS, MBIST over JTAG
tb/tb_mbist.sv           memory fault campaign
ci/ci.yml                GitHub Actions (copied to .github/workflows by push.bat)
```

## Limits

- **Fault model**: single stuck-at faults on nets (stems), not on every gate pin, and no transition-delay (at-speed) ATPG.
- **Scan**: one chain and one clock domain. The TAP and MBIST logic is not on the scan chain; they are verified functionally instead.
- **SRAM**: behavioral, with one fault at a time. Linked faults and neighbourhood-pattern-sensitive faults are not modelled.
- **Not on silicon**: this is a flow on a generic gate library. It was not run through a commercial DFT tool or on silicon.

MIT License.
