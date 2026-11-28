"""PODEM deterministic test generation for single stuck-at faults.

Classic PODEM (Goel, 1981): decisions are made only on (pseudo) primary inputs.
Each step picks an objective (activate the fault, or push a D through a gate
on the D-frontier), backtraces it to an unassigned input using SCOAP
controllability as the guide, assigns it, and re-implies good and faulty
machines in 3-valued logic (0/1/X). If the search space is exhausted the
fault is proven untestable (redundant); if the backtrack limit is hit it is
aborted.
"""
import heapq

X = 2


def _not(a):
    return X if a == X else 1 - a


def _and(a, b):
    if a == 0 or b == 0:
        return 0
    if a == 1 and b == 1:
        return 1
    return X


def _or(a, b):
    if a == 1 or b == 1:
        return 1
    if a == 0 and b == 0:
        return 0
    return X


def _xor(a, b):
    return X if X in (a, b) else a ^ b


def eval3(kind, ins):
    a = ins[0]
    b = ins[1] if len(ins) > 1 else X
    if kind == "AND":
        return _and(a, b)
    if kind == "NAND":
        return _not(_and(a, b))
    if kind == "OR":
        return _or(a, b)
    if kind == "NOR":
        return _not(_or(a, b))
    if kind == "XOR":
        return _xor(a, b)
    if kind == "XNOR":
        return _not(_xor(a, b))
    if kind == "ANDNOT":
        return _and(a, _not(b))
    if kind == "ORNOT":
        return _or(a, _not(b))
    if kind == "MUX":
        s = ins[2]
        if s == 0:
            return a
        if s == 1:
            return b
        return a if (a == b and a != X) else X
    if kind == "NOT":
        return _not(a)
    if kind == "BUF":
        return a
    raise ValueError(kind)


class Podem:
    def __init__(self, nl, fsim, backtrack_limit=2000):
        self.nl = nl
        self.fsim = fsim
        self.limit = backtrack_limit
        self.inputs = nl.comb_inputs()
        self.input_set = set(self.inputs)
        self._scoap()
        # baseline 3-valued state with every input at X
        self.base = {n: X for n in self.inputs}
        from .netlist import CONST0, CONST1
        self.base[CONST0], self.base[CONST1] = 0, 1
        for g in nl.gates:
            self.base[g.out] = eval3(g.kind, [self.base[n] for n in g.ins])

    # ------------------------------------------------------------ SCOAP
    def _scoap(self):
        from .netlist import CONST0, CONST1
        cc0, cc1 = {}, {}
        for n in self.inputs:
            cc0[n] = cc1[n] = 1
        big = 10 ** 6
        cc0[CONST0], cc1[CONST0] = 0, big
        cc0[CONST1], cc1[CONST1] = big, 0
        for g in self.nl.gates:
            i0 = [cc0[n] for n in g.ins]
            i1 = [cc1[n] for n in g.ins]
            k = g.kind
            if k in ("AND", "NAND"):
                z, o = min(i0) + 1, sum(i1) + 1
            elif k in ("OR", "NOR"):
                z, o = sum(i0) + 1, min(i1) + 1
            elif k in ("XOR", "XNOR"):
                z = min(i0[0] + i0[1], i1[0] + i1[1]) + 1
                o = min(i0[0] + i1[1], i1[0] + i0[1]) + 1
            elif k == "ANDNOT":
                z, o = min(i0[0], i1[1]) + 1, i1[0] + i0[1] + 1
            elif k == "ORNOT":
                z, o = i0[0] + i1[1] + 1, min(i1[0], i0[1]) + 1
            elif k == "MUX":
                z = min(i0[0] + i0[2], i0[1] + i1[2]) + 1
                o = min(i1[0] + i0[2], i1[1] + i1[2]) + 1
            else:  # NOT / BUF
                z, o = i0[0] + 1, i1[0] + 1
            if k in ("NAND", "NOR", "XNOR", "NOT"):
                z, o = o, z
            cc0[g.out], cc1[g.out] = min(z, big), min(o, big)
        self.cc = (cc0, cc1)

    def cost(self, n, v):
        return self.cc[v][n]

    # --------------------------------------------------------- implication
    def _propagate(self, starts):
        gates, good, bad, fnet = self.nl.gates, self.good, self.bad, self.fnet
        heap = []
        queued = set()
        for n in starts:
            for gi in self.nl.fanout.get(n, ()):
                if gi not in queued:
                    queued.add(gi)
                    heapq.heappush(heap, gi)
        while heap:
            gi = heapq.heappop(heap)
            queued.discard(gi)
            g = gates[gi]
            gv = eval3(g.kind, [good[n] for n in g.ins])
            bv = self.sa if g.out == fnet else eval3(g.kind, [bad[n] for n in g.ins])
            if gv != good[g.out] or bv != bad[g.out]:
                good[g.out], bad[g.out] = gv, bv
                for gj in self.nl.fanout.get(g.out, ()):
                    if gj not in queued:
                        queued.add(gj)
                        heapq.heappush(heap, gj)

    def _assign(self, n, v):
        self.good[n] = v
        self.bad[n] = self.sa if n == self.fnet else v
        self._propagate([n])

    # ----------------------------------------------------------- objective
    def _is_d(self, n):
        g, b = self.good[n], self.bad[n]
        return g != X and b != X and g != b

    def _detected(self):
        return any(self._is_d(o) for o in self.outs)

    def _objective(self):
        f = self.fnet
        if self.good[f] == X:
            return (f, 1 - self.sa)
        if self.good[f] == self.sa:
            return None
        gates = self.nl.gates
        for gi in reversed(self.cone):                 # closest to the outputs first
            g = gates[gi]
            if self.good[g.out] != X and self.bad[g.out] != X:
                continue
            ins = g.ins
            dpos = [i for i, n in enumerate(ins) if self._is_d(n)]
            if not dpos:
                continue
            obj = self._side_input(g, dpos)
            if obj is not None:
                return obj
        return None

    def _side_input(self, g, dpos):
        good, ins, k = self.good, g.ins, g.kind
        if k == "MUX":
            a, b, s = ins
            if 2 in dpos:                               # D on select: need A != B
                if good[a] == X:
                    return (a, 1 - good[b] if good[b] != X else 0)
                if good[b] == X:
                    return (b, 1 - good[a])
                return None
            want = 0 if 0 in dpos else 1
            if good[s] == X:
                return (s, want)
            return None
        noncontrol = {
            "AND": (1, 1), "NAND": (1, 1), "OR": (0, 0), "NOR": (0, 0),
            "XOR": (0, 0), "XNOR": (0, 0), "ANDNOT": (1, 0), "ORNOT": (0, 1),
        }.get(k)
        if noncontrol is None:
            return None
        for i, n in enumerate(ins):
            if i not in dpos and good[n] == X:
                return (n, noncontrol[i])
        return None

    # ----------------------------------------------------------- backtrace
    def _backtrace(self, n, v):
        good, gates, cost = self.good, self.nl.gates, self.cost
        while n not in self.input_set:
            g = gates[self.nl.driver[n]]
            k, ins = g.kind, g.ins
            if k in ("NOT", "NAND", "NOR", "XNOR"):
                v = 1 - v
            if k in ("NOT", "BUF"):
                n = ins[0]
                continue
            if k == "MUX":
                a, b, s = ins
                if good[s] == 0:
                    n = a
                elif good[s] == 1:
                    n = b
                elif good[a] == v:
                    n, v = s, 0
                elif good[b] == v:
                    n, v = s, 1
                elif good[a] == X and (good[b] != X or cost(a, v) <= cost(b, v)):
                    n = a
                elif good[b] == X:
                    n = b
                else:
                    n, v = s, (0 if good[a] == X else 1)
                continue
            if k in ("XOR", "XNOR"):
                a, b = ins
                if good[a] == X and good[b] != X:
                    n, v = a, v ^ good[b]
                elif good[b] == X and good[a] != X:
                    n, v = b, v ^ good[a]
                else:
                    n = a if cost(a, v) <= cost(b, v) else b
                continue
            # AND-like / OR-like, with ANDNOT/ORNOT inverting input B
            inv = [0, 1] if k in ("ANDNOT", "ORNOT") else [0, 0]
            and_like = k in ("AND", "NAND", "ANDNOT")
            cand = [i for i in range(2) if good[ins[i]] == X]
            if not cand:
                raise RuntimeError("backtrace hit a fully specified gate")
            # AND output 1 / OR output 0 needs every input; otherwise one input is enough
            all_needed = (v == 1) if and_like else (v == 0)
            need = v                                   # value at the (un-inverted) gate input
            scored = sorted((cost(ins[i], need ^ inv[i]), ins[i], need ^ inv[i]) for i in cand)
            _, n, v = scored[-1] if all_needed else scored[0]
        return n, v

    # -------------------------------------------------------------- driver
    def generate(self, fault):
        """Returns ('DT', {input net: value}) or ('UT', None) or ('AB', None)."""
        self.fnet, self.sa = fault.net, fault.sa
        gl, outs = self.fsim.cone(fault.net)
        self.cone, self.outs = gl, outs
        if not outs:
            return "UT", None
        self.good = dict(self.base)
        self.bad = dict(self.base)
        self.bad[self.fnet] = self.sa
        self._propagate([self.fnet])
        stack = []          # [input net, value, flipped]
        backtracks = 0
        while True:
            if self._detected():
                return "DT", {n: v for n, v, _ in stack}
            obj = self._objective()
            if obj is not None:
                pi, v = self._backtrace(*obj)
                stack.append([pi, v, False])
                self._assign(pi, v)
                continue
            # conflict: backtrack
            while stack and stack[-1][2]:
                pi, _, _ = stack.pop()
                self._assign(pi, X)
            if not stack:
                return "UT", None
            backtracks += 1
            if backtracks > self.limit:
                return "AB", None
            top = stack[-1]
            top[1], top[2] = 1 - top[1], True
            self._assign(top[0], top[1])
