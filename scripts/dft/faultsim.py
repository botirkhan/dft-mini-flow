"""Bit-parallel stuck-at fault simulator for the full-scan combinational view.

Patterns are packed into Python ints (bit k = pattern k), so one pass over the
netlist simulates any number of patterns at once. A faulty machine only
re-evaluates gates in the fault's fanout cone whose inputs actually changed.
"""
from .netlist import CONST0, CONST1


def eval_gate(kind, a, b, s, mask):
    if kind == "AND":
        return a & b
    if kind == "NAND":
        return ~(a & b) & mask
    if kind == "OR":
        return a | b
    if kind == "NOR":
        return ~(a | b) & mask
    if kind == "XOR":
        return a ^ b
    if kind == "XNOR":
        return ~(a ^ b) & mask
    if kind == "ANDNOT":
        return a & ~b & mask
    if kind == "ORNOT":
        return (a | ~b) & mask
    if kind == "MUX":
        return (a & ~s | b & s) & mask
    if kind == "NOT":
        return ~a & mask
    if kind == "BUF":
        return a
    raise ValueError(kind)


class Fault:
    __slots__ = ("net", "sa", "block", "status", "pattern")

    def __init__(self, net, sa, block):
        self.net, self.sa, self.block = net, sa, block
        self.status = "UD"     # UD undetected, DT detected, DC detected by chain test,
        self.pattern = None    # UT proven untestable, AB aborted

    def key(self):
        return (self.net, self.sa)


class FaultSim:
    def __init__(self, nl):
        self.nl = nl
        self.inputs = nl.comb_inputs()
        self.outputs = nl.comb_outputs()
        self.out_set = set(self.outputs)
        self._cone = {}

    def fault_list(self):
        block = self.nl.block_of_nets()
        used = set(self.nl.fanout) | self.out_set
        faults = []
        for n in self.nl.all_nets():
            if n in used:
                for sa in (0, 1):
                    faults.append(Fault(n, sa, block[n]))
        return faults

    def cone(self, net):
        """Gates in the transitive fanout of net (topological order) + observed outputs."""
        c = self._cone.get(net)
        if c is None:
            seen, stack = set(), [net]
            gates = set()
            while stack:
                n = stack.pop()
                for gi in self.nl.fanout.get(n, ()):
                    if gi not in gates:
                        gates.add(gi)
                        stack.append(self.nl.gates[gi].out)
            gl = sorted(gates)
            outs = [o for o in set([net] + [self.nl.gates[g].out for g in gl]) if o in self.out_set]
            c = (gl, outs)
            self._cone[net] = c
        return c

    def good_sim(self, vectors):
        """vectors: list of dict-free bit lists aligned with self.inputs.
        Returns (values dict net->packed int, mask)."""
        npat = len(vectors)
        mask = (1 << npat) - 1
        val = {CONST0: 0, CONST1: mask}
        for i, n in enumerate(self.inputs):
            w = 0
            for k, v in enumerate(vectors):
                if v[i]:
                    w |= 1 << k
            val[n] = w
        for g in self.nl.gates:
            ins = g.ins
            a = val[ins[0]]
            b = val[ins[1]] if len(ins) > 1 else 0
            s = val[ins[2]] if len(ins) > 2 else 0
            val[g.out] = eval_gate(g.kind, a, b, s, mask)
        return val, mask

    def detect(self, fault, val, mask):
        """Packed bitmask of the patterns that detect the fault."""
        forced = mask if fault.sa else 0
        if val[fault.net] == forced:
            return 0
        gl, outs = self.cone(fault.net)
        fv = {fault.net: forced}
        gates = self.nl.gates
        for gi in gl:
            g = gates[gi]
            ins = g.ins
            if not any(n in fv for n in ins):
                continue
            a = fv.get(ins[0], val[ins[0]])
            b = fv.get(ins[1], val[ins[1]]) if len(ins) > 1 else 0
            s = fv.get(ins[2], val[ins[2]]) if len(ins) > 2 else 0
            r = eval_gate(g.kind, a, b, s, mask)
            if r != val[g.out]:
                fv[g.out] = r
        det = 0
        for o in outs:
            if o in fv:
                det |= fv[o] ^ val[o]
        return det

    def responses(self, vectors):
        """Expected responses (bit lists aligned with self.outputs) of the good machine."""
        val, _ = self.good_sim(vectors)
        return [[(val[o] >> k) & 1 for o in self.outputs] for k in range(len(vectors))]
