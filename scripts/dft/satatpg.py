"""SAT-based ATPG fallback for faults PODEM aborts on.

Builds a miter: the good circuit (fanin of the fault's observable outputs) and a
faulty copy of the fault's fanout cone, with the fault site tied to the stuck
value, and asks a SAT solver for an input vector where some observed output
differs. UNSAT is a proof that the fault is untestable (redundant logic).
"""
from pysat.solvers import Cadical153

from .netlist import CONST0, CONST1


def _gate_clauses(kind, y, ins):
    a = ins[0]
    b = ins[1] if len(ins) > 1 else None
    if kind == "BUF":
        return [[-y, a], [y, -a]]
    if kind == "NOT":
        return [[-y, -a], [y, a]]
    if kind == "MUX":
        s = ins[2]
        return [[-s, -b, y], [-s, b, -y], [s, -a, y], [s, a, -y]]
    inv_b = kind in ("ANDNOT", "ORNOT")
    if inv_b:
        b = -b
    if kind in ("AND", "NAND", "ANDNOT"):
        z = y if kind != "NAND" else -y
        return [[-z, a], [-z, b], [z, -a, -b]]
    if kind in ("OR", "NOR", "ORNOT"):
        z = y if kind != "NOR" else -y
        return [[z, -a], [z, -b], [-z, a, b]]
    if kind in ("XOR", "XNOR"):
        z = y if kind == "XOR" else -y
        return [[-z, a, b], [-z, -a, -b], [z, -a, b], [z, a, -b]]
    raise ValueError(kind)


def sat_generate(nl, fsim, fault):
    gl, outs = fsim.cone(fault.net)
    if not outs:
        return "UT", None
    # good-circuit support: transitive fanin of every observed output
    need, stack = set(), list(outs)
    while stack:
        n = stack.pop()
        if n in need:
            continue
        need.add(n)
        if n in nl.driver:
            stack.extend(nl.gates[nl.driver[n]].ins)
    var = {}
    counter = [0]

    def new():
        counter[0] += 1
        return counter[0]

    def v(n):
        if n not in var:
            var[n] = new()
        return var[n]

    fvar = {}

    def fv(n):                      # faulty-machine variable (shared with good outside the cone)
        return fvar.get(n, v(n))

    s = Cadical153()
    s.add_clause([v(CONST1)])
    s.add_clause([-v(CONST0)])
    for g in nl.gates:
        if g.out in need:
            for c in _gate_clauses(g.kind, v(g.out), [v(n) for n in g.ins]):
                s.add_clause(c)
    site = new()
    fvar[fault.net] = site
    s.add_clause([site] if fault.sa else [-site])
    for gi in gl:
        g = nl.gates[gi]
        if g.out == fault.net:
            continue
        fvar[g.out] = new()
        for c in _gate_clauses(g.kind, fvar[g.out], [fv(n) for n in g.ins]):
            s.add_clause(c)
    diffs = []
    for o in outs:
        d = new()
        a, b = v(o), fv(o)
        s.add_clause([-d, a, b])
        s.add_clause([-d, -a, -b])
        diffs.append(d)
    s.add_clause(diffs)
    if not s.solve():
        s.delete()
        return "UT", None
    model = set(x for x in s.get_model() if x > 0)
    s.delete()
    cube = {n: (1 if var[n] in model else 0) for n in fsim.inputs if n in var}
    return "DT", cube
