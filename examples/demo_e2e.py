# SPDX-License-Identifier: Apache-2.0
"""端到端演示: 数据生成 -> 原生寻路 -> 派令台四向裁决 -> 只读落库。

运行: PYTHONPATH=. python3 examples/demo_e2e.py
"""
from __future__ import annotations

import os
import tempfile

from coldchain.datagen import build_tiny
from coldchain.dispatch import (DispatchDesk, Vehicle, DISPATCH_GO,
                                DISPATCH_HOLD_BATTERY, DISPATCH_REJECT_THERMAL,
                                DISPATCH_WAIT_DOCK, DISPATCH_STALE_VERSION)
from coldchain.native import NativeEngine

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main() -> None:
    work = os.path.join(ROOT, "data", "tiny")
    build_tiny(work)
    with tempfile.TemporaryDirectory() as tmp:
        db = os.path.join(tmp, "dispatch.db")
        desk = DispatchDesk(db)

        with NativeEngine() as eng:
            eng.load(os.path.join(work, "graph.txt"))
            eng.apply(os.path.join(work, "waves.txt"))
            print(f"路网版次: {eng.version}  节点/边: {eng.n}/{eng.edge_count()}")

            s, t, dep, cool = 0, 5, 0, 6
            route = eng.query(s, t, dep, cool)
            print(f"班次 {s}->{t} dep={dep} cool={cool}: "
                  f"能耗={route['energy']}mWh 时长={route['duration']}min "
                  f"跳数={route['hops']} 边序列={route['path']}")
            ver = route["version"]
            energy = route["energy"]

            cases = [
                ("全绿", Vehicle("T1", energy * 5, True, True, ver), DISPATCH_GO),
                ("电量不足", Vehicle("T1", energy - 1, True, True, ver),
                 DISPATCH_HOLD_BATTERY),
                ("温控失效", Vehicle("T1", energy * 5, False, True, ver),
                 DISPATCH_REJECT_THERMAL),
                ("月台锁闭", Vehicle("T1", energy * 5, True, False, ver),
                 DISPATCH_WAIT_DOCK),
                ("旧版次", Vehicle("T1", energy * 5, True, True, ver - 1),
                 DISPATCH_STALE_VERSION),
            ]
            for name, veh, expect in cases:
                order = desk.issue(f"ORD-{name}", veh, route)
                flag = "✔" if order["status"] == expect else "✘"
                print(f"  {flag} {name:6s} -> {order['status']}")

            # 只读锁验证
            desk.issue("ORD-LOCK", Vehicle("T1", energy * 5, True, True, ver), route)
            print("改写已签发派令 ->", desk.attempt_alter("ORD-LOCK", "HACKED"))
            print("库内状态保持 ->", desk.get_order("ORD-LOCK")["status"])
            desk.close()


if __name__ == "__main__":
    main()
