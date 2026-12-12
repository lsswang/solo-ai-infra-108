# SPDX-License-Identifier: Apache-2.0
"""随机化对抗压测: 随机小图 + 随机调窗/封路/便道, 双堆双方向对 oracle 零偏差,
并独立复核返回路径的连通性、限行合规性与成本自洽。不属于三线门禁, 属加固验证。
"""
from __future__ import annotations

import os
import random
import tempfile

from coldchain.native import NativeEngine
from coldchain.reference import RefEngine


def _sig(r):
    return (r["reachable"], r["energy"], r["duration"], r["hops"],
            tuple(r["path"]) if r["path"] is not None else None)


def _validate_path(all_edges, closed, window, r, s, t, dep, cool):
    if not r["reachable"]:
        return
    if s == t:
        assert r["path"] == [] and r["energy"] == 0
        return
    assert r["path"], "可达路径不应为空"
    cur, en, du, hops = s, 0, 0, 0
    for eid in r["path"]:
        u, v, base, dur, _, _ = all_edges[eid]
        assert u == cur, "路径边端点不连通"
        assert eid not in closed, "路径穿过封闭边"
        wl, wr = window[eid]
        assert not (wl <= dep < wr), "路径在发车时刻撞限行窗"
        en += base + cool * dur
        du += dur
        hops += 1
        cur = v
    assert cur == t, "路径未抵达终点"
    assert (en, du, hops) == (r["energy"], r["duration"], r["hops"]), "成本与标签不符"


def main(trials: int = 200, q_per_graph: int = 8):
    rng = random.Random(99)
    total = 0
    with tempfile.TemporaryDirectory() as tmp:
        for trial in range(trials):
            n = rng.randint(2, 12)
            edges, seen = [], set()
            for u in range(n):  # 环保证连通基底
                v = (u + 1) % n
                seen.add((u, v))
                edges.append((u, v, rng.randint(1, 50), rng.randint(1, 8), 0, 0))
            for _ in range(rng.randint(0, n * 2)):
                u, v = rng.randrange(n), rng.randrange(n)
                if u != v and (u, v) not in seen:
                    seen.add((u, v))
                    l = r = 0
                    if rng.random() < 0.3:
                        l = rng.randint(0, 12); r = l + rng.randint(1, 8)
                    edges.append((u, v, rng.randint(1, 50), rng.randint(1, 8), l, r))

            g = os.path.join(tmp, "g.txt")
            with open(g, "w") as f:
                f.write("CCGRAPH1\n")
                f.write(f"{n} {len(edges)}\n")
                for row in edges:
                    f.write(" ".join(map(str, row)) + "\n")

            w = os.path.join(tmp, "w.txt")
            with open(w, "w") as f:
                f.write("CCWAVES1\n")
                closed: set[int] = set()
                for _ in range(rng.randint(0, 10)):
                    op = rng.choice("WCOA")
                    if op == "W":
                        eid = rng.randrange(len(edges))
                        l = rng.randint(0, 14); r = l + rng.randint(1, 8)
                        f.write(f"W {eid} {l} {r}\n")
                    elif op == "C":
                        eid = rng.randrange(len(edges))
                        f.write(f"C {eid}\n"); closed.add(eid)
                    elif op == "O" and closed:
                        eid = rng.choice(tuple(closed))
                        f.write(f"O {eid}\n"); closed.discard(eid)
                    else:
                        u, v = rng.randrange(n), rng.randrange(n)
                        if u != v:
                            f.write(f"A {u} {v} {rng.randint(1,40)} {rng.randint(1,6)} 0 0\n")

            ref = RefEngine().load(g); ref.apply(w)
            all_edges = list(zip(ref.src, ref.dst, ref.base, ref.dur, ref.wl, ref.wr))
            eff_closed = {i for i, c in enumerate(ref.closed) if c}
            eff_window = {i: (ref.wl[i], ref.wr[i]) for i in range(len(all_edges))}

            with NativeEngine() as nat:
                nat.load(g); nat.apply(w)
                for _ in range(q_per_graph):
                    s, t = rng.randrange(n), rng.randrange(n)
                    dep, cool = rng.randint(0, 20), rng.randint(0, 9)
                    oracle = _sig(ref.query(s, t, dep, cool))  # 每查询仅一次
                    for radix in (True, False):
                        nat.set_radix(radix)
                        for bidir in (True, False):
                            got = _sig(nat.query(s, t, dep, cool, bidir))
                            assert got == oracle, (
                                f"trial {trial} radix={radix} bi={bidir} "
                                f"q=({s},{t},{dep},{cool}) oracle={oracle} got={got}")
                    _validate_path(all_edges, eff_closed, eff_window,
                                   nat.query(s, t, dep, cool, True), s, t, dep, cool)
                    total += 1
    print(f"对抗压测通过: {trials} 张随机图, {total} 条查询 × 双堆×双向, 零偏差且路径自洽")


if __name__ == "__main__":
    main()
