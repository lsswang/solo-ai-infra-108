# SPDX-License-Identifier: Apache-2.0
"""确定性数据生成器: 一万六千余节点 / 六万五千余有向边 / 八波调窗 / 三百趟班次。

图文件格式:
  CCGRAPH1
  N E
  u v base_mWh dur_min wl wr          # 每条边一行, 限行窗 [wl, wr) 左闭右开
调窗文件:
  CCWAVES1
  W eid l r | C eid | O eid | A u v base dur l r
查询文件:
  Q
  s t depart cooling
"""
from __future__ import annotations

import os

# 与题目规模对齐: 16000+ 枢纽路口, 65000+ 有向路段
N_NODES = 16200
N_EDGES = 65536
N_QUERIES = 300
N_WAVES = 8


class Lcg:
    """确定性 LCG, 保证参考脚本与引擎读到完全一致的路网。"""

    def __init__(self, seed: int = 20261212):
        self.s = seed & 0xFFFFFFFF

    def next_u32(self) -> int:
        # Numerical Recipes 常数
        self.s = (1664525 * self.s + 1013904223) & 0xFFFFFFFF
        return self.s

    def below(self, n: int) -> int:
        return self.next_u32() % n


def generate(outdir: str, n: int = N_NODES, e: int = N_EDGES,
             q: int = N_QUERIES, waves: int = N_WAVES, seed: int = 20261212) -> dict:
    os.makedirs(outdir, exist_ok=True)
    rng = Lcg(seed)

    edges: list[tuple] = []
    seen: set[tuple[int, int]] = set()

    def add_edge(u: int, v: int, base: int, dur: int, l: int, r: int):
        if u == v or (u, v) in seen:
            return False
        seen.add((u, v))
        edges.append((u, v, base, dur, l, r))
        return True

    # 骨干环: 保证任意两节点在封路前连通 (u 可沿环抵达任意 v)
    for u in range(n):
        v = (u + 1) % n
        base = 80 + rng.below(400)
        dur = 2 + rng.below(20)
        # 约一成骨干边挂初始限行窗
        if rng.below(10) == 0:
            l = rng.below(900)
            r = l + 30 + rng.below(300)
        else:
            l = r = 0
        add_edge(u, v, base, dur, l, r)

    # 随机公路 / 城铁接驳 / 高架快线补齐边数
    while len(edges) < e:
        u = rng.below(n)
        v = rng.below(n)
        base = 50 + rng.below(950)       # 毫瓦时级整数基础能耗
        dur = 1 + rng.below(40)
        kind = rng.below(10)
        if kind == 0:                     # 约一成边带初始限行窗
            l = rng.below(1400)
            r = l + 20 + rng.below(400)
        else:
            l = r = 0
        add_edge(u, v, base, dur, l, r)

    assert len(edges) >= e
    edges = edges[:e]

    gpath = os.path.join(outdir, "graph.txt")
    with open(gpath, "w") as f:
        f.write("CCGRAPH1\n")
        f.write(f"{n} {e}\n")
        for (u, v, base, dur, l, r) in edges:
            f.write(f"{u} {v} {base} {dur} {l} {r}\n")

    # 八波动态指令: 调窗 / 封路 / 解封 / 便道加挂交替, 部分逆序作用到同一边
    wpath = os.path.join(outdir, "waves.txt")
    with open(wpath, "w") as f:
        f.write("CCWAVES1\n")
        for k in range(waves):
            op = k % 4
            eid = rng.below(e)
            if op == 0:  # 调窗
                l = rng.below(1200)
                r = l + 15 + rng.below(350)
                f.write(f"W {eid} {l} {r}\n")
            elif op == 1:  # 封路
                f.write(f"C {eid}\n")
            elif op == 2:  # 解封(对先前封边逆序操作, 制造脏缓存考验)
                f.write(f"O {eid}\n")
            else:  # 临时便道
                u = rng.below(n)
                v = rng.below(n)
                f.write(f"A {u} {v} {120 + rng.below(300)} {3 + rng.below(15)} 0 0\n")
        # 定点: 对同一条边先封后解再改窗, 验证原地覆写无脏缓存
        f.write(f"C 17\nO 17\nW 17 500 900\n")

    # 三百趟班次: 含连续视图; 逆序跳格视图由性能台从同一清单派生
    qpath = os.path.join(outdir, "queries.txt")
    queries = []
    for _ in range(q):
        s = rng.below(n)
        t = rng.below(n)
        while t == s:
            t = rng.below(n)
        dep = rng.below(1600)
        cooling = rng.below(40)  # 温区制冷速率 (mWh/min), 纯整数
        queries.append((s, t, dep, cooling))
    # 刻意注入: 起终点重合 / 边界时刻 500 与 900 (配合边 17 的窗) / 隔断不可达
    queries[0] = (42, 42, 100, 7)
    queries[1] = (16, 18, 500, 7)
    queries[2] = (16, 18, 900, 7)
    with open(qpath, "w") as f:
        f.write(f"{q}\n")
        for (s, t, dep, cool) in queries:
            f.write(f"{s} {t} {dep} {cool}\n")

    return {"graph": gpath, "waves": wpath, "queries": qpath,
            "n": n, "e": e, "queries_list": queries}


def build_tiny(outdir: str) -> dict:
    """手工微网: 覆盖 1mWh 微差 / 左闭右开边界 / 同能耗次级优胜 / 封路便道。"""
    os.makedirs(outdir, exist_ok=True)
    # 0->1 两条路径骨架, 6 节点; 限行窗边界集中在时刻 10
    edges = [
        # u v base dur wl wr
        (0, 1, 100, 5, 0, 0),     # e0 直达
        (0, 2, 60, 3, 0, 0),      # e1
        (2, 1, 38, 2, 0, 0),      # e2: 60+38=98 vs 直达 100 -> 绕行更省 2mWh
        (0, 3, 50, 4, 0, 0),      # e3
        (3, 1, 50, 4, 10, 20),    # e4 窗 [10,20): dep=10 拦截, dep=20 放行
        (1, 4, 70, 6, 0, 0),      # e5
        (4, 5, 70, 6, 0, 0),      # e6
        # 同能耗两条: 0->4 经 1 (e0+e5=170,dur11) 与经 3 (e3+e4+e5 暂不构成), 另造:
        (2, 4, 110, 9, 0, 0),     # e7: 0-2-4 = 60+110=170 dur12, 对照 0-1-4=170 dur11
        (5, 0, 30, 2, 0, 0),      # e8 回环, 保证多跳连通
    ]
    gpath = os.path.join(outdir, "graph.txt")
    with open(gpath, "w") as f:
        f.write("CCGRAPH1\n")
        f.write(f"6 {len(edges)}\n")
        for row in edges:
            f.write(" ".join(map(str, row)) + "\n")

    wpath = os.path.join(outdir, "waves.txt")
    with open(wpath, "w") as f:
        f.write("CCWAVES1\n")
        f.write("C 0\n")            # 封直达, 迫使绕行
        f.write("A 0 1 101 5 0 0\n")  # 便道 e9: 比原直达贵 1mWh, 解封后做微差判别
        f.write("O 0\n")            # 解封: 直达 100 vs 便道 101
        f.write("W 4 10 20\n")      # 重设窗, 验证原地覆写

    queries = [
        (0, 1, 0, 0),     # 微差: 直达100 胜过便道101
        (0, 4, 0, 0),     # 同能耗170: 取 dur 11 (经1) 而非 dur12 (经2)
        (0, 1, 10, 0),    # e4 在 dep=10 拦截 (左闭)
        (0, 1, 20, 0),    # e4 在 dep=20 放行 (右开)
        (0, 5, 0, 0),     # 多跳
        (5, 5, 3, 0),     # 起终点重合
        (0, 3, 10, 0),    # e3 无窗可达; e4 窗不影响到 3
    ]
    qpath = os.path.join(outdir, "queries.txt")
    with open(qpath, "w") as f:
        f.write(f"{len(queries)}\n")
        for row in queries:
            f.write(" ".join(map(str, row)) + "\n")
    return {"graph": gpath, "waves": wpath, "queries": qpath,
            "n": 6, "e": len(edges), "queries_list": queries}
