# SPDX-License-Identifier: Apache-2.0
"""第一线把关: 图算语义与逐条零偏差。

覆盖:
  1. 单毫瓦时微差判别 (整数权, 不允许浮点混差)
  2. 左闭右开限行边界 (l 拦截 / r 放行)
  3. 同能耗次级优胜 (比时长, 再比跳数)
  4. 八轮改窗/封路/解封无脏缓存 (同边逆序操作)
  5. 起终点重合 / 限行隔断不可达
  6. 正反两路 300 趟批查, 基数堆与四叉堆双实现对参考脚本零偏差
"""
from __future__ import annotations

import os
import tempfile

from coldchain.native import NativeEngine
from coldchain.reference import RefEngine

TINY = os.path.join(os.path.dirname(__file__), "..", "data", "tiny")
FULL = os.path.join(os.path.dirname(__file__), "..", "data", "full")


def _write(tmp: str, name: str, content: str) -> str:
    p = os.path.join(tmp, name)
    with open(p, "w") as f:
        f.write(content)
    return p


def _sig(r: dict) -> tuple:
    return (r["reachable"], r["energy"], r["duration"], r["hops"],
            tuple(r["path"]) if r["path"] is not None else None)


def test_milliwatt_discrimination():
    """两条备选仅差 1 mWh, 必须精确区分, 不得被舍入混同。"""
    with tempfile.TemporaryDirectory() as tmp:
        g = _write(tmp, "g.txt", "CCGRAPH1\n2 2\n0 1 1000 5 0 0\n0 1 1001 5 0 0\n")
        w = _write(tmp, "w.txt", "CCWAVES1\n")
        ref = RefEngine().load(g)
        with NativeEngine() as nat:
            nat.load(g)
            for radix in (True, False):
                nat.set_radix(radix)
                r = ref.query(0, 1, 0, 0)
                n = nat.query(0, 1, 0, 0)
                assert _sig(r) == _sig(n)
                assert n["reachable"] and n["energy"] == 1000, n
                assert n["path"] == [0]  # 选中便宜 1mWh 的边 e0


def test_half_open_window_boundary():
    """限行窗 [l,r): depart==l 拦截, depart==r 放行, 严格左闭右开。"""
    with tempfile.TemporaryDirectory() as tmp:
        # e0: 直达但窗 [10,20); e1: 绕行常备
        g = _write(tmp, "g.txt",
                   "CCGRAPH1\n3 3\n0 1 10 2 10 20\n0 2 5 1 0 0\n2 1 5 1 0 0\n")
        w = _write(tmp, "w.txt", "CCWAVES1\n")
        ref = RefEngine().load(g)
        with NativeEngine() as nat:
            nat.load(g)
            for radix in (True, False):
                nat.set_radix(radix)
                # dep=10 落入窗 -> e0 拦截, 只能绕行 e1+e2=10
                r10 = nat.query(0, 1, 10, 0)
                assert _sig(r10) == _sig(ref.query(0, 1, 10, 0))
                assert r10["energy"] == 10 and r10["path"] == [1, 2], r10
                # dep=9 仍在窗外, 直达可用; 直达与绕行能耗同为 10, 直达仅 1 跳故胜出
                r9 = nat.query(0, 1, 9, 0)
                assert r9["path"] == [0], r9
                # dep=20 右开边界放行, 直达恢复
                r20 = nat.query(0, 1, 20, 0)
                assert _sig(r20) == _sig(ref.query(0, 1, 20, 0))
                assert r20["path"] == [0], r20


def test_lexicographic_tiebreak():
    """同能耗比时长, 再同比跳数。"""
    with tempfile.TemporaryDirectory() as tmp:
        # 0->1 两条: e0 能耗100 dur10; 路径 e1+e2 能耗100 dur 6 (更短时长应胜)
        g = _write(tmp, "g.txt",
                   "CCGRAPH1\n3 3\n"
                   "0 1 100 10 0 0\n"
                   "0 2 60 3 0 0\n"
                   "2 1 40 3 0 0\n")
        w = _write(tmp, "w.txt", "CCWAVES1\n")
        ref = RefEngine().load(g)
        with NativeEngine() as nat:
            nat.load(g)
            for radix in (True, False):
                nat.set_radix(radix)
                r = nat.query(0, 1, 0, 0)
                assert _sig(r) == _sig(ref.query(0, 1, 0, 0))
                assert r["energy"] == 100 and r["duration"] == 6 and r["path"] == [1, 2], r


def test_hop_tiebreak():
    """能耗与时长全同, 取跳数更少。"""
    with tempfile.TemporaryDirectory() as tmp:
        # 直达 e0: 能耗 100 dur 4 一跳; 两跳 e1+e2: 能耗 100 dur 4
        g = _write(tmp, "g.txt",
                   "CCGRAPH1\n3 3\n"
                   "0 1 100 4 0 0\n"
                   "0 2 50 2 0 0\n"
                   "2 1 50 2 0 0\n")
        w = _write(tmp, "w.txt", "CCWAVES1\n")
        with NativeEngine() as nat:
            nat.load(g)
            for radix in (True, False):
                nat.set_radix(radix)
                r = nat.query(0, 1, 0, 0)
                assert r["energy"] == 100 and r["duration"] == 4 and r["hops"] == 1, r


def test_unreachable_and_self():
    """限行/封路隔断 -> 不可达; 起终点重合 -> 零成本空路径。"""
    with tempfile.TemporaryDirectory() as tmp:
        g = _write(tmp, "g.txt",
                   "CCGRAPH1\n3 2\n0 1 10 1 0 0\n1 2 10 1 0 0\n")
        # 封掉唯一串联边 e1, 且给 e0 上全时段窗, 0 无法到 2
        w = _write(tmp, "w.txt", "CCWAVES1\nC 1\nW 0 0 1000000\n")
        ref = RefEngine().load(g); ref.apply(w)
        with NativeEngine() as nat:
            nat.load(g); nat.apply(w)
            assert nat.version == ref.version == 2
            r = nat.query(0, 2, 5, 0)
            assert _sig(r) == _sig(ref.query(0, 2, 5, 0))
            assert r["reachable"] is False
            s = nat.query(2, 2, 99, 3)
            assert s["reachable"] and s["energy"] == 0 and s["hops"] == 0 and s["path"] == []


def test_eight_waves_no_dirty_cache():
    """同一边先封后解再反复改窗, 原地覆写不得残留脏状态。"""
    with tempfile.TemporaryDirectory() as tmp:
        g = _write(tmp, "g.txt", "CCGRAPH1\n2 1\n0 1 50 5 0 0\n")
        waves = [
            "C 0",          # 封
            "W 0 10 20",    # 改窗(封态下)
            "O 0",          # 解 -> 仅窗生效
            "W 0 30 40",    # 再改窗
            "C 0",          # 再封
            "O 0",          # 再解
            "W 0 0 0",      # 清除窗
            "W 0 50 60",    # 第八波
        ]
        w = _write(tmp, "w.txt", "CCWAVES1\n" + "\n".join(waves) + "\n")
        ref = RefEngine().load(g); ref.apply(w)
        with NativeEngine() as nat:
            nat.load(g); nat.apply(w)
            assert nat.version == 8
            # dep=55 落入最终窗 [50,60) -> 不可达
            assert nat.query(0, 1, 55, 0)["reachable"] is False
            # dep=60 右开放行
            r60 = nat.query(0, 1, 60, 0)
            assert r60["reachable"] and r60["energy"] == 50
            # 与参考逐条
            for dep in (0, 49, 50, 55, 60):
                assert _sig(nat.query(0, 1, dep, 0)) == _sig(ref.query(0, 1, dep, 0))


def test_cooling_changes_edge_cost():
    """边能耗 = 基础 + 时长 * 制冷速率, 换温区应能改变最优路径。"""
    with tempfile.TemporaryDirectory() as tmp:
        # e0 直达 base200 dur1 (制冷系数高时吃亏小); e1+e2 base100 dur 20
        g = _write(tmp, "g.txt",
                   "CCGRAPH1\n3 3\n"
                   "0 1 200 1 0 0\n"
                   "0 2 50 10 0 0\n"
                   "2 1 50 10 0 0\n")
        w = _write(tmp, "w.txt", "CCWAVES1\n")
        with NativeEngine() as nat:
            nat.load(g)
            # cooling=0: 绕行 100 胜
            assert nat.query(0, 1, 0, 0)["energy"] == 100
            # cooling=20: 绕行 100+20*20=500, 直达 200+20=220 -> 直达胜
            r = nat.query(0, 1, 0, 20)
            assert r["energy"] == 220 and r["path"] == [0], r


def test_full_300_zero_divergence():
    """全量 300 趟: 基数堆/四叉堆 x 双向/单向 全部对参考脚本零偏差。"""
    qs = [tuple(map(int, l.split()))
          for l in open(os.path.join(FULL, "queries.txt")).read().splitlines()[1:]]
    ref = RefEngine().load(os.path.join(FULL, "graph.txt"))
    ref.apply(os.path.join(FULL, "waves.txt"))
    ref_sig = [_sig(ref.query(*q)) for q in qs]
    with NativeEngine() as nat:
        nat.load(os.path.join(FULL, "graph.txt"))
        nat.apply(os.path.join(FULL, "waves.txt"))
        for radix in (True, False):
            nat.set_radix(radix)
            for bidir in (True, False):
                got = [_sig(nat.query(*q, bidir=bidir)) for q in qs]
                assert got == ref_sig, f"radix={radix} bidir={bidir} 出现偏差"
        # 批量封送路径同样零偏差
        batch = [_sig(r) for r in nat.query_batch(qs, bidir=True)]
        assert batch == ref_sig


def test_tiny_fixture_matches_reference():
    qs = [tuple(map(int, l.split()))
          for l in open(os.path.join(TINY, "queries.txt")).read().splitlines()[1:]]
    ref = RefEngine().load(os.path.join(TINY, "graph.txt"))
    ref.apply(os.path.join(TINY, "waves.txt"))
    with NativeEngine() as nat:
        nat.load(os.path.join(TINY, "graph.txt"))
        nat.apply(os.path.join(TINY, "waves.txt"))
        for q in qs:
            assert _sig(nat.query(*q, True)) == _sig(ref.query(*q))
            assert _sig(nat.query(*q, False)) == _sig(ref.query(*q))
