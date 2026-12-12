# SPDX-License-Identifier: Apache-2.0
"""参考脚本 (oracle): 纯 Python 堆优化 Dijkstra, 与原生引擎同语义逐条对齐。

语义要点:
  * 能耗全程 Python 任意精度整数 (mWh), 不做任何浮点归一化;
  * 边能耗 = 基础能耗 + 通行时长 * 温区制冷速率;
  * 封闭边剔除; 限行窗 [wl, wr) 左闭右开, 以班次发车时刻判定;
  * 词典序: 总能耗 -> 总时长 -> 跳数, 平手再按节点 id 保证完全序;
  * 调窗 / 封路 / 解封原地覆写, 便道挂动态邻接; 每次查询重新松弛。
"""
from __future__ import annotations

import heapq
from dataclasses import dataclass, field

INF = 1 << 62


@dataclass
class RefEngine:
    n: int = 0
    out: dict[int, list[int]] = field(default_factory=dict)   # u -> [eid]
    inn: dict[int, list[int]] = field(default_factory=dict)
    src: list[int] = field(default_factory=list)
    dst: list[int] = field(default_factory=list)
    base: list[int] = field(default_factory=list)
    dur: list[int] = field(default_factory=list)
    wl: list[int] = field(default_factory=list)
    wr: list[int] = field(default_factory=list)
    closed: list[bool] = field(default_factory=list)
    version: int = 0

    def load(self, path: str) -> "RefEngine":
        with open(path) as f:
            assert f.readline().strip() == "CCGRAPH1"
            n, e = map(int, f.readline().split())
        self.n = n
        self.out = {i: [] for i in range(n)}
        self.inn = {i: [] for i in range(n)}
        self.src, self.dst, self.base, self.dur = [], [], [], []
        self.wl, self.wr, self.closed = [], [], []
        self.version = 0
        with open(path) as f:
            f.readline(); f.readline()
            for line in f:
                u, v, b, d, l, r = map(int, line.split())
                eid = len(self.src)
                self.src.append(u); self.dst.append(v)
                self.base.append(b); self.dur.append(d)
                self.wl.append(l); self.wr.append(r); self.closed.append(False)
                self.out[u].append(eid)
                self.inn[v].append(eid)
        return self

    def apply(self, path: str) -> None:
        with open(path) as f:
            assert f.readline().strip() == "CCWAVES1"
            for line in f:
                p = line.split()
                if not p:
                    continue
                op = p[0]
                if op == "W":
                    eid, l, r = map(int, p[1:])
                    self.wl[eid], self.wr[eid] = l, r
                elif op == "C":
                    self.closed[int(p[1])] = True
                elif op == "O":
                    self.closed[int(p[1])] = False
                elif op == "A":
                    u, v, b, d, l, r = map(int, p[1:])
                    eid = len(self.src)
                    self.src.append(u); self.dst.append(v)
                    self.base.append(b); self.dur.append(d)
                    self.wl.append(l); self.wr.append(r); self.closed.append(False)
                    self.out[u].append(eid)
                    self.inn[v].append(eid)
                else:
                    raise ValueError(f"unknown op {op}")
                self.version += 1

    def blocked(self, eid: int, depart: int) -> bool:
        if self.closed[eid]:
            return True
        return self.wl[eid] <= depart < self.wr[eid]

    def edge_cost(self, eid: int, cooling: int) -> tuple[int, int, int]:
        return (self.base[eid] + cooling * self.dur[eid], self.dur[eid], 1)

    def query(self, s: int, t: int, depart: int, cooling: int) -> dict:
        if s == t:
            return {"reachable": True, "energy": 0, "duration": 0,
                    "hops": 0, "path": [], "version": self.version}
        # (energy, duration, hops, node) 完全序堆
        dist = {s: (0, 0, 0)}
        parent: dict[int, tuple[int, int]] = {}  # v -> (u, eid)
        pq = [(0, 0, 0, s)]
        done = set()
        while pq:
            en, du, hp, u = heapq.heappop(pq)
            if u in done:
                continue
            done.add(u)
            if u == t:
                break
            for eid in self.out[u]:
                if self.blocked(eid, depart):
                    continue
                v = self.dst[eid]
                we, wd, wh = self.edge_cost(eid, cooling)
                nd = (en + we, du + wd, hp + wh)
                if v not in dist or nd < dist[v]:
                    dist[v] = nd
                    parent[v] = (u, eid)
                    heapq.heappush(pq, (nd[0], nd[1], nd[2], v))
        if t not in dist:
            return {"reachable": False, "energy": None, "duration": None,
                    "hops": None, "path": None, "version": self.version}
        path = []
        cur = t
        while cur != s:
            pu, eid = parent[cur]
            path.append(eid)
            cur = pu
        path.reverse()
        en, du, hp = dist[t]
        return {"reachable": True, "energy": en, "duration": du,
                "hops": hp, "path": path, "version": self.version}


def run_batch(graph: str, waves: str, queries: list[tuple]) -> list[dict]:
    g = RefEngine().load(graph)
    g.apply(waves)
    return [g.query(s, t, dep, cool) for (s, t, dep, cool) in queries]
