# SPDX-License-Identifier: Apache-2.0
"""第三线把关: 单核隔离下的端到端性能与资源红线。

五轮重复, 每轮完整执行:
  建图 -> 八轮动态调窗 -> 300 趟批量重算 (含跨语言封送 + 派令落库)
两种视图:
  sequential 连续顺序; strided 逆序跳格 (从尾向头按步长抽样)
红线:
  * 单趟中位数与 P95 长尾 <= 100 ms
  * 相对解释型堆优化最短路快 >= 30 倍
  * 峰值物理内存 <= 128 MB
并分项给出建图 / 动态改窗 / 批量寻路耗时。

建议以 taskset -c 0 单核隔离运行 (run_line3.sh 已封装)。
"""
from __future__ import annotations

import os
import resource
import statistics
import time

from coldchain.datagen import generate
from coldchain.dispatch import DispatchDesk, Vehicle, DISPATCH_GO
from coldchain.native import NativeEngine
from coldchain.reference import RefEngine

FULL = os.path.join(os.path.dirname(__file__), "..", "data", "full")
ROUNDS = 5
LATENCY_BUDGET_MS = 100.0
SPEEDUP_FLOOR = 30.0
MEM_BUDGET_MB = 128.0


def _peak_rss_mb() -> float:
    # Linux ru_maxrss 单位 KB
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0


def _strided_order(k: int) -> list[int]:
    """逆序跳格视图: 从末尾向前按黄金步长抽样, 覆盖全部索引且无重复。"""
    step = max(1, k // 37)
    order = list(range(k - 1, -1, -step))
    seen = set(order)
    # 补足未被步长命中的索引, 保持逆序倾向
    for i in range(k - 1, -1, -1):
        if i not in seen:
            order.append(i)
            seen.add(i)
    return order


def _measure_native_round(queries, order, db_path, radix: bool):
    t0 = time.perf_counter()
    nat = NativeEngine()
    nat.load(os.path.join(FULL, "graph.txt"))
    t1 = time.perf_counter()
    nat.apply(os.path.join(FULL, "waves.txt"))
    nat.set_radix(radix)
    t2 = time.perf_counter()

    desk = DispatchDesk(db_path)
    ordered = [queries[i] for i in order]
    # 跨语言封送批量寻路
    results = nat.query_batch(ordered, bidir=True)
    t3 = time.perf_counter()

    # 派令落库 (只对可达且预算充足者签发), 计入端到端
    ver = results[0]["version"]
    issued = 0
    for i, (q, r) in enumerate(zip(ordered, results)):
        if r["reachable"]:
            v = Vehicle(f"TRIP-{order[i]}", r["energy"] * 5, True, True, ver)
            if desk.issue(f"ORD-{r['version']}-{order[i]}", v, r)["status"] == DISPATCH_GO:
                issued += 1
    desk.close()
    t4 = time.perf_counter()
    nat.close()

    return {
        "build_ms": (t1 - t0) * 1000,
        "waves_ms": (t2 - t1) * 1000,
        "query_ms": (t3 - t2) * 1000,
        "dispatch_ms": (t4 - t3) * 1000,
        "total_ms": (t4 - t0) * 1000,
        "per_query_ms": (t3 - t2) * 1000 / len(queries),
        "issued": issued,
    }


def _p95(xs: list[float]) -> float:
    s = sorted(xs)
    idx = min(len(s) - 1, int(round(0.95 * (len(s) - 1))))
    return s[idx]


def run() -> dict:
    if not os.path.exists(os.path.join(FULL, "graph.txt")):
        generate(FULL)
    queries = [tuple(map(int, l.split()))
               for l in open(os.path.join(FULL, "queries.txt")).read().splitlines()[1:]]
    k = len(queries)

    # 解释型基线: 参考脚本整批一次, 取单趟均值 (纯图算, 不含落库)
    ref = RefEngine().load(os.path.join(FULL, "graph.txt"))
    ref.apply(os.path.join(FULL, "waves.txt"))
    t = time.perf_counter()
    ref_results = [ref.query(*q) for q in queries]
    ref_per_ms = (time.perf_counter() - t) * 1000 / k

    report = {"rounds": [], "views": {}, "ref_per_query_ms": ref_per_ms}
    for view, order in (("sequential", list(range(k))),
                        ("strided", _strided_order(k))):
        rounds = []
        for rnd in range(ROUNDS):
            db = os.path.join(FULL, f"perf_{view}_{rnd}.db")
            if os.path.exists(db):
                os.unlink(db)
            rounds.append(_measure_native_round(queries, order, db, radix=True))
        per_q = [r["per_query_ms"] for r in rounds]
        report["views"][view] = {
            "rounds": rounds,
            "median_per_query_ms": statistics.median(per_q),
            "p95_per_query_ms": _p95(per_q),
            "median_build_ms": statistics.median([r["build_ms"] for r in rounds]),
            "median_waves_ms": statistics.median([r["waves_ms"] for r in rounds]),
            "median_query_batch_ms": statistics.median([r["query_ms"] for r in rounds]),
            "median_dispatch_ms": statistics.median([r["dispatch_ms"] for r in rounds]),
        }
    report["peak_rss_mb"] = _peak_rss_mb()
    return report, ref_results


def assert_redlines(report: dict) -> None:
    failures = []
    ref_ms = report["ref_per_query_ms"]
    for view, m in report["views"].items():
        if m["median_per_query_ms"] > LATENCY_BUDGET_MS:
            failures.append(f"{view} 中位 {m['median_per_query_ms']:.3f}ms > {LATENCY_BUDGET_MS}ms")
        if m["p95_per_query_ms"] > LATENCY_BUDGET_MS:
            failures.append(f"{view} P95 {m['p95_per_query_ms']:.3f}ms > {LATENCY_BUDGET_MS}ms")
        speedup = ref_ms / m["median_per_query_ms"]
        m["speedup_vs_python"] = speedup
        if speedup < SPEEDUP_FLOOR:
            failures.append(f"{view} 加速比 {speedup:.1f}x < {SPEEDUP_FLOOR}x")
    if report["peak_rss_mb"] > MEM_BUDGET_MB:
        failures.append(f"峰值内存 {report['peak_rss_mb']:.1f}MB > {MEM_BUDGET_MB}MB")
    if failures:
        raise AssertionError("性能红线未达标:\n  - " + "\n  - ".join(failures))


def main() -> int:
    report, _ = run()
    print("=" * 72)
    print("第三线 单核隔离端到端性能 (5 轮: 建图 -> 八调窗 -> 300 趟批查 + 落库)")
    print("=" * 72)
    print(f"解释型堆优化基线: {report['ref_per_query_ms']:.3f} ms/趟")
    for view, m in report["views"].items():
        print(f"\n[{view} 视图]")
        print(f"  建图中位        : {m['median_build_ms']:8.3f} ms")
        print(f"  八轮改窗中位    : {m['median_waves_ms']:8.3f} ms")
        print(f"  批量寻路中位    : {m['median_query_batch_ms']:8.3f} ms "
              f"(单趟 {m['median_per_query_ms']:.4f} ms, P95 {m['p95_per_query_ms']:.4f} ms)")
        print(f"  派令落库中位    : {m['median_dispatch_ms']:8.3f} ms")
    assert_redlines(report)
    for view, m in report["views"].items():
        print(f"[{view}] 加速比 {m['speedup_vs_python']:.1f}x  "
              f"中位 {m['median_per_query_ms']:.4f}ms  P95 {m['p95_per_query_ms']:.4f}ms")
    print(f"\n峰值物理内存: {report['peak_rss_mb']:.1f} MB (红线 {MEM_BUDGET_MB:.0f} MB)")
    print("全部性能红线达标 ✔")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
