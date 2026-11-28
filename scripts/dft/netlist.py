"""Gate-level netlist model built from a Yosys JSON netlist.

The synthesized MAC uses Yosys's internal gate cells ($_AND_, $_XOR_, $_MUX_ ...)
and plain $_DFF_P_ flops. Under full scan every flop is both a pseudo primary
input (its Q, loaded by the scan chain) and a pseudo primary output (its D,
captured and shifted out), so ATPG only has to handle combinational logic.

Net ids are the Yosys bit numbers; constants are the special nets CONST0/CONST1.
"""
import json
import re

CONST0, CONST1 = -1, -2

# gate type -> (yosys cell, input pin order)
YOSYS_GATES = {
    "$_NOT_": ("NOT", ["A"]),
    "$_BUF_": ("BUF", ["A"]),
    "$_AND_": ("AND", ["A", "B"]),
    "$_NAND_": ("NAND", ["A", "B"]),
    "$_OR_": ("OR", ["A", "B"]),
    "$_NOR_": ("NOR", ["A", "B"]),
    "$_XOR_": ("XOR", ["A", "B"]),
    "$_XNOR_": ("XNOR", ["A", "B"]),
    "$_ANDNOT_": ("ANDNOT", ["A", "B"]),   # A & ~B
    "$_ORNOT_": ("ORNOT", ["A", "B"]),     # A | ~B
    "$_MUX_": ("MUX", ["A", "B", "S"]),    # S ? B : A
}

# design blocks used for the per-block coverage report, in priority order:
# a gate belongs to the first block whose flop D-inputs it drives.
BLOCKS = [
    ("multiplier", re.compile(r"^p2\b")),
    ("accumulator", re.compile(r"^(acc3|acc_out)\b")),   # Yosys names acc3 after the port
    ("operand_regs", re.compile(r"^[ab]1\b")),
    ("control", re.compile(r"^[vfl][123]\b")),
]


class Gate:
    __slots__ = ("idx", "kind", "out", "ins", "name")

    def __init__(self, idx, kind, out, ins, name):
        self.idx, self.kind, self.out, self.ins, self.name = idx, kind, out, ins, name


class Flop:
    __slots__ = ("name", "d", "q")

    def __init__(self, name, d, q):
        self.name, self.d, self.q = name, d, q


class Netlist:
    def __init__(self):
        self.top = ""
        self.inputs = []      # [(port, [net ids])]  (clock excluded)
        self.outputs = []     # [(port, [net ids])]
        self.clock = None
        self.gates = []       # topologically sorted
        self.flops = []       # scan chain order
        self.driver = {}      # net -> gate index
        self.fanout = {}      # net -> [gate index]
        self.net_name = {}    # net -> readable name for reports

    # ------------------------------------------------------------- loading
    @classmethod
    def from_yosys_json(cls, path, top=None, clock="clk"):
        data = json.load(open(path))
        mods = data["modules"]
        top = top or next(iter(mods))
        m = mods[top]
        nl = cls()
        nl.top = top

        def bit(b):
            if b == "0" or b == "x" or b == "z":
                return CONST0
            if b == "1":
                return CONST1
            return int(b)

        for pname, p in m["ports"].items():
            bits = [bit(b) for b in p["bits"]]
            if pname == clock:
                nl.clock = bits[0]
                continue
            (nl.inputs if p["direction"] == "input" else nl.outputs).append((pname, bits))

        # readable names: prefer user-visible netnames, then hidden ones
        for name, n in sorted(m["netnames"].items(), key=lambda kv: kv[0].startswith("$")):
            for i, b in enumerate(n["bits"]):
                b = bit(b)
                if b < 0 or b in nl.net_name:
                    continue
                nl.net_name[b] = f"{name}[{i}]" if len(n["bits"]) > 1 else name
        reg_name = dict(nl.net_name)          # internal register names (acc3[5], not acc_out[5])
        port_names = set(m["ports"])
        for name, n in m["netnames"].items():
            if name.startswith("$") or name in port_names:
                continue
            for i, b in enumerate(n["bits"]):
                b = bit(b)
                if b >= 0:
                    reg_name[b] = f"{name}[{i}]" if len(n["bits"]) > 1 else name
        for pname, bits in nl.inputs + nl.outputs:
            for i, b in enumerate(bits):
                if b >= 0:
                    nl.net_name[b] = f"{pname}[{i}]" if len(bits) > 1 else pname

        raw_gates = []
        for cname, c in m["cells"].items():
            t = c["type"]
            conn = {k: [bit(b) for b in v] for k, v in c["connections"].items()}
            if t == "$_DFF_P_":
                if conn["C"][0] != nl.clock:
                    raise ValueError(f"flop {cname} not on {clock}")
                q = conn["Q"][0]
                nl.flops.append(Flop(reg_name.get(q, f"q{q}"), conn["D"][0], q))
            elif t in YOSYS_GATES:
                kind, pins = YOSYS_GATES[t]
                raw_gates.append((kind, conn["Y"][0], [conn[p][0] for p in pins], cname))
            else:
                raise ValueError(f"unsupported cell type {t} ({cname})")

        nl.flops.sort(key=lambda f: _natural_key(f.name))
        nl._toposort(raw_gates)
        return nl

    def _toposort(self, raw_gates):
        sources = set(self.pi_nets()) | {f.q for f in self.flops} | {CONST0, CONST1}
        drv = {g[1]: i for i, g in enumerate(raw_gates)}
        order, state = [], {}

        def visit(i):
            stack = [(i, 0)]
            while stack:
                gi, k = stack.pop()
                if k == 0:
                    if state.get(gi) == 2:
                        continue
                    if state.get(gi) == 1:
                        raise ValueError("combinational loop")
                    state[gi] = 1
                ins = raw_gates[gi][2]
                if k < len(ins):
                    stack.append((gi, k + 1))
                    n = ins[k]
                    if n not in sources and n in drv and state.get(drv[n]) != 2:
                        stack.append((drv[n], 0))
                else:
                    state[gi] = 2
                    order.append(gi)

        for i in range(len(raw_gates)):
            visit(i)
        for gi in order:
            kind, out, ins, name = raw_gates[gi]
            for n in ins:
                if n >= 0 and n not in sources and n not in drv:
                    raise ValueError(f"undriven net {n}")
            g = Gate(len(self.gates), kind, out, ins, name)
            self.gates.append(g)
            self.driver[out] = g.idx
            for n in ins:
                self.fanout.setdefault(n, []).append(g.idx)

    # -------------------------------------------------------------- views
    def pi_nets(self):
        return [b for _, bits in self.inputs for b in bits]

    def po_nets(self):
        return [b for _, bits in self.outputs for b in bits]

    def comb_inputs(self):
        """PIs then pseudo-PIs (flop Q) -- the ATPG input vector order."""
        return self.pi_nets() + [f.q for f in self.flops]

    def comb_outputs(self):
        """POs then pseudo-POs (flop D) -- the ATPG response vector order."""
        return self.po_nets() + [f.d for f in self.flops]

    def all_nets(self):
        nets = set(self.pi_nets()) | {f.q for f in self.flops} | {g.out for g in self.gates}
        return sorted(n for n in nets if n >= 0)

    def name(self, n):
        return self.net_name.get(n, f"n{n}")

    def block_of_nets(self):
        """Map every net to a design block (for per-block fault coverage)."""
        block = {}
        for bname, rx in BLOCKS:
            seeds = [f.d for f in self.flops if rx.match(f.name)]
            stack = list(seeds)
            while stack:
                n = stack.pop()
                if n in block or n < 0:
                    continue
                block[n] = bname
                if n in self.driver:
                    stack.extend(self.gates[self.driver[n]].ins)
        for f in self.flops:                         # flop outputs belong to their register
            for bname, rx in BLOCKS:
                if rx.match(f.name):
                    block[f.q] = bname
                    break
        for pname, bits in self.inputs:
            for b in bits:
                block[b] = "operand_regs" if pname in ("in_a", "in_b") else "control"
        for n in self.all_nets():
            block.setdefault(n, "control")
        return block


def _natural_key(s):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s)]


# ------------------------------------------------------------ Verilog writer
CELL_OF = {
    "NOT": "DFT_INV", "BUF": "DFT_BUF", "AND": "DFT_AND2", "NAND": "DFT_NAND2",
    "OR": "DFT_OR2", "NOR": "DFT_NOR2", "XOR": "DFT_XOR2", "XNOR": "DFT_XNOR2",
    "ANDNOT": "DFT_ANDNOT2", "ORNOT": "DFT_ORNOT2", "MUX": "DFT_MUX2",
}
PINS_OF = {"MUX": ["A", "B", "S"]}


def write_scan_verilog(nl, path, module="mac_scan"):
    """Write the scan-inserted structural netlist.

    Every flop becomes a DFT_SDFF (mux-D scan flop). The chain is
    scan_in -> flops[0] -> flops[1] -> ... -> flops[N-1] -> scan_out.
    Every internal net is a wire named n<id> so the testbench can force
    stuck-at faults on it by name.
    """
    def w(n):
        return "1'b0" if n == CONST0 else "1'b1" if n == CONST1 else f"n{n}"

    L = []
    L.append(f"// Scan-inserted gate-level netlist of {nl.top} (generated by scripts/dft_flow.py)")
    L.append(f"// {len(nl.gates)} gates, {len(nl.flops)} scan flops in one chain")
    L.append("`timescale 1ns/1ps")
    ports = ["clk", "scan_en", "scan_in", "scan_out"]
    ports += [p for p, _ in nl.inputs] + [p for p, _ in nl.outputs]
    L.append(f"module {module} (")
    L.append("    " + ",\n    ".join(ports))
    L.append(");")
    L.append("  input clk, scan_en, scan_in;")
    L.append("  output scan_out;")
    for p, bits in nl.inputs:
        L.append(f"  input {'[%d:0] ' % (len(bits)-1) if len(bits) > 1 else ''}{p};")
    for p, bits in nl.outputs:
        L.append(f"  output {'[%d:0] ' % (len(bits)-1) if len(bits) > 1 else ''}{p};")
    L.append("  wire " + ", ".join(f"n{n}" for n in nl.all_nets()) + ";")
    for p, bits in nl.inputs:
        for i, b in enumerate(bits):
            ref = f"{p}[{i}]" if len(bits) > 1 else p
            L.append(f"  assign n{b} = {ref};")
    for p, bits in nl.outputs:
        for i, b in enumerate(bits):
            ref = f"{p}[{i}]" if len(bits) > 1 else p
            L.append(f"  assign {ref} = {w(b)};")
    for g in nl.gates:
        pins = PINS_OF.get(g.kind, ["A", "B"][:len(g.ins)])
        conns = ", ".join(f".{p}({w(n)})" for p, n in zip(pins, g.ins))
        L.append(f"  {CELL_OF[g.kind]} g{g.idx} ({conns}, .Y(n{g.out}));")
    prev = "scan_in"
    for i, f in enumerate(nl.flops):
        L.append(f"  DFT_SDFF sc{i} (.CK(clk), .D({w(f.d)}), .SI({prev}), .SE(scan_en), .Q(n{f.q}));  // {f.name}")
        prev = f"n{f.q}"
    L.append(f"  assign scan_out = {prev};")
    L.append("endmodule")
    open(path, "w", newline="\n").write("\n".join(L) + "\n")
