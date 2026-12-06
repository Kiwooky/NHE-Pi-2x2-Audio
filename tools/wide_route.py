# Builds the starting point for the "wide" layout (ADC socket on the left edge, DAC on the right,
# GPIO along the bottom): keeps the buffer-area tracks from docs/vr_layout.json, routes the rest on
# the grid, and writes /tmp/wide_place2.json for tools/vr_place. Experimental.
import json, collections, heapq
d = json.load(open('docs/vr_layout.json'))          # Niels's layout
P = json.load(open('/tmp/wide_place.json'))['pos']  # new pin positions
ROWS, COLS, SH, CUT = 29, 35, -4, 13
# netlist
nets = {}; cur = None; inn = False
for l in open('docs/nhe-2x2-audio.net').read().split('\n'):
    if l == '(': inn = True; cur = None; continue
    if l == ')': inn = False; continue
    if inn:
        if cur is None: cur = l; nets[cur] = []
        else: nets[cur].append(l)
def ref_name(r):
    name, n = r.rsplit('-', 1); n = int(n)
    return (name, n) if name in P and len(P[name]) > 1 or (name in P and n == 1 and name not in ('PIN','PADC','POUT','PDAC','PS3','PADCP')) else (f'{name}_{n}', 1)
def newpos(r):
    nm, n = ref_name(r); return tuple(P[nm][n - 1])
# old node id -> net (from Niels's pins)
oc = {c['name']: c for c in d['comps']}
def oldpin(r):
    nm, n = ref_name(r); return oc[nm]['pins'][n - 1]
nid2net = {}
for net, refs in nets.items():
    for r in refs: nid2net[oldpin(r)[2]] = net
# all pins at new positions (including unused pins: they block)
pinnet = {}
for nm, pl in P.items():
    for i, (r, k) in enumerate(pl): pinnet[(r, k)] = None
for net, refs in nets.items():
    for r in refs: pinnet[newpos(r)] = net
# base tracks: Niels's cells in the buffer area, shifted
cell = {}
for l, r, k, nid, w in d['cells']:
    if nid < 0 or r > CUT: continue
    net = nid2net.get(nid)
    k2 = k + SH
    if net is None or not (0 <= k2 < COLS): continue
    if pinnet.get((r, k2), net) not in (net,): continue        # would land on another net's pin
    cell[(r, k2)] = net
for p, net in pinnet.items():
    if net: cell[p] = net
def groups(net):
    par = {}
    def f(a):
        par.setdefault(a, a)
        while par[a] != a: par[a] = par[par[a]]; a = par[a]
        return a
    cs = [p for p, n in cell.items() if n == net]
    for (r, k) in cs:
        for dr, dk in ((1, 0), (0, 1)):
            if cell.get((r + dr, k + dk)) == net: par[f((r, k))] = f((r + dr, k + dk))
    for ln, a_, b_ in LINKS_NOW:
        if ln == net: par[f(newpos(a_))] = f(newpos(b_))
    gr = collections.defaultdict(set)
    for r in nets[net]: gr[f(newpos(r))].add(r)
    return gr, f
VIRT = {n: [r for r in nets[n] if r.startswith('JP')] for n in ('GND', 'P5V')}   # the Pi joins its own GND pins and its two 5 V pins
def blocked(p, net):
    r, k = p
    if not (0 <= r < ROWS and 0 <= k < COLS): return True
    if p in pinnet and pinnet[p] != net: return True
    n = cell.get(p)
    return n is not None and n != net
def route(net, src_cells, dst_cells):
    # Dijkstra; cost 1 per new cell, 0 through own net; avoid hugging other nets slightly
    dst = set(dst_cells)
    pq = [(0, c) for c in src_cells]; dist = {c: 0 for c in src_cells}; prev = {}
    heapq.heapify(pq)
    while pq:
        dcur, c = heapq.heappop(pq)
        if c in dst:
            path = [c]
            while path[-1] in prev: path.append(prev[path[-1]])
            return path
        if dcur > dist.get(c, 1e9): continue
        for dr, dk in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            n = (c[0] + dr, c[1] + dk)
            if blocked(n, net): continue
            w = 0 if cell.get(n) == net else 1
            # discourage running right next to other nets' pins (bridging risk) a little
            w += 0.2 * sum(1 for a, b in ((1,0),(-1,0),(0,1),(0,-1)) if pinnet.get((n[0]+a, n[1]+b), net) not in (net, None))
            nd = dcur + w
            if nd < dist.get(n, 1e9):
                dist[n] = nd; prev[n] = c; heapq.heappush(pq, (nd, n))
    return None
import copy, itertools, random
BASE = dict(cell)
LINKS_NOW = []
def run(ORDER):
    global cell, LINKS_NOW
    cell = dict(BASE)
    LINKS_NOW = []
    links = LINKS_NOW
    for net in ORDER:
        for _ in range(80):
            gr, f = groups(net)
            roots = list(gr)
            if net in VIRT:   # groups holding Pi pins of this net are joined by the Pi
                pig = [rt for rt in roots if any(x in VIRT[net] for x in gr[rt])]
                nonpig = [rt for rt in roots if rt not in pig]
                if not nonpig: break
                src_root = max(nonpig, key=lambda rt: len(gr[rt]))
                target_roots = set(rt for rt in roots if rt != src_root)
                main = (pig or [rt for rt in roots if rt != src_root])[0]
            else:
                if len(roots) <= 1: break
                main = max(roots, key=lambda rt: len(gr[rt])); target_roots = {main}
                src_root = [rt for rt in roots if rt != main][0]
            cs = [p for p, n in cell.items() if n == net]
            src = [p for p in cs if f(p) == src_root]
            dst = [p for p in cs if f(p) in target_roots]
            path = route(net, src, dst)
            if not path:
                a_ = sorted(gr[src_root])[0]; b_ = sorted(gr[main])[0]
                links.append((net, a_, b_)); LINKS_NOW.append((net, a_, b_)); continue
            for p in path: cell[p] = net
    
    return links, cell

digital = ['MCK', 'BCK', 'LRCK', 'DATA', 'DOUT', 'P5V', 'GND']
rest = [n for n in nets if n not in digital]
best = None
random.seed(1)
orders = [list(p) for p in itertools.permutations(digital)]
random.shuffle(orders)
for o in orders[:700]:
    L, C = run(rest + o)
    U = sorted(set(L))
    ln = sum(abs(newpos(a_)[0]-newpos(b_)[0]) + abs(newpos(a_)[1]-newpos(b_)[1]) for n_, a_, b_ in U)
    score = (len(U), ln, sum(1 for v in C.values()))
    L = U
    if best is None or score < best[0]:
        best = (score, o, L, C); print('best so far', score, o, L)
links, cell = best[2], best[3]
LINKS_NOW = list(links)
# final check
bad = {}
for net in nets:
    gr, f = groups(net)
    n = len(gr)
    if net in VIRT:
        pig = [rt for rt in gr if any(x in VIRT[net] for x in gr[rt])]
        n = len([rt for rt in gr if rt not in pig]) + 1
    bad[net] = n
print('pieces per net (1 = connected):', {k: v for k, v in bad.items() if v != 1} or 'all connected', '| links:', links)
tracks = collections.defaultdict(list)
for p, n in cell.items(): tracks[n].append(list(p))
json.dump({'rows': ROWS, 'cols': COLS, 'pos': P, 'tracks': [[n, c] for n, c in tracks.items()], 'links': links}, open('/tmp/wide_place2.json', 'w'))
gr, f = groups('GND')
for rt, refs in gr.items(): print('GND group', sorted(refs)[:8], len(refs))
