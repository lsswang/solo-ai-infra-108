# SPDX-License-Identifier: Apache-2.0
"""第二线把关: 嵌入式数据库派令台裁决链与只读锁。

场景:
  * 封路绕行超耗 -> 电量不足暂扣
  * 持旧路网版次 -> 误发断链拦截
  * 仅改温控检定失效 -> 温控拒发
  * 仅锁闭月台 -> 排队候台
  * 邻近宽裕班次 -> 照常发车
  * 派令签发后 UPDATE/DELETE 一律被触发器拒绝
"""
from __future__ import annotations

import os
import sqlite3
import tempfile

import pytest

from coldchain.dispatch import (DispatchDesk, Vehicle, DISPATCH_GO,
                                DISPATCH_HOLD_BATTERY, DISPATCH_REJECT_THERMAL,
                                DISPATCH_WAIT_DOCK, DISPATCH_UNREACHABLE,
                                DISPATCH_STALE_VERSION, DISPATCH_LOCKED)
from coldchain.native import NativeEngine

FULL = os.path.join(os.path.dirname(__file__), "..", "data", "full")


@pytest.fixture()
def engine():
    nat = NativeEngine()
    nat.load(os.path.join(FULL, "graph.txt"))
    nat.apply(os.path.join(FULL, "waves.txt"))
    yield nat
    nat.close()


@pytest.fixture()
def desk():
    with tempfile.TemporaryDirectory() as tmp:
        d = DispatchDesk(os.path.join(tmp, "dispatch.db"))
        yield d
        d.close()


def _route(engine, s, t, dep=0, cool=5):
    return engine.query(s, t, dep, cool)


def test_four_way_dispatch(engine, desk):
    """同一干线 OD 的四向对照裁决。"""
    s, t = 100, 900
    route = _route(engine, s, t)
    assert route["reachable"]
    ver = route["version"]
    desk.save_route("TRUNK-1", route)

    energy = route["energy"]

    # 1) 全绿: 电量宽裕 + 温控合格 + 月台就绪 + 版次一致 -> GO
    ok = Vehicle("TRUNK-1", battery_mwh=energy * 10, thermal_ok=True,
                 dock_ready=True, route_version=ver)
    r = desk.issue("ORD-001", ok, route)
    assert r["status"] == DISPATCH_GO

    # 2) 电量余量低于路线能耗 -> HOLD_BATTERY
    low = Vehicle("TRUNK-1", battery_mwh=energy - 1, thermal_ok=True,
                  dock_ready=True, route_version=ver)
    r = desk.issue("ORD-002", low, route)
    assert r["status"] == DISPATCH_HOLD_BATTERY

    # 3) 寻路数据未变, 仅温控失效 -> REJECT_THERMAL (电量仍够)
    bad_thermal = Vehicle("TRUNK-1", battery_mwh=energy * 10, thermal_ok=False,
                          dock_ready=True, route_version=ver)
    r = desk.issue("ORD-003", bad_thermal, route)
    assert r["status"] == DISPATCH_REJECT_THERMAL

    # 4) 仅月台锁闭 -> WAIT_DOCK
    no_dock = Vehicle("TRUNK-1", battery_mwh=energy * 10, thermal_ok=True,
                      dock_ready=False, route_version=ver)
    r = desk.issue("ORD-004", no_dock, route)
    assert r["status"] == DISPATCH_WAIT_DOCK


def test_detour_overbudget_intercept(engine, desk):
    """封路迫使绕行抬高能耗, 超过车载余量 -> 暂扣。"""
    s, t = 100, 900
    before = _route(engine, s, t)
    base_energy = before["energy"]
    # 用临时封路模拟升版: 封掉当前路径首边, 触发绕行
    first_edge = before["path"][0]
    import tempfile as _tf
    with _tf.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
        f.write("CCWAVES1\n")
        f.write(f"C {first_edge}\n")
        wpath = f.name
    try:
        engine.apply(wpath)
    finally:
        os.unlink(wpath)
    after = _route(engine, s, t)
    assert after["version"] == before["version"] + 1
    if after["reachable"]:
        # 封一条边后最优能耗只增不减
        assert after["energy"] >= base_energy
        tight = Vehicle("TRUNK-1", battery_mwh=after["energy"] - 1,
                        thermal_ok=True, dock_ready=True,
                        route_version=after["version"])
        r = desk.issue("ORD-DETOUR", tight, after)
        assert r["status"] == DISPATCH_HOLD_BATTERY


def test_stale_version_rejected(engine, desk):
    """派令台持旧版次, 引擎已升版 -> STALE_VERSION, 拒绝凭旧路网发车。"""
    route = _route(engine, 100, 900)
    old_ver = route["version"]
    import tempfile as _tf
    with _tf.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
        f.write("CCWAVES1\nW 5 100 200\n")
        wpath = f.name
    try:
        engine.apply(wpath)
    finally:
        os.unlink(wpath)
    new_route = _route(engine, 100, 900)
    assert new_route["version"] == old_ver + 1
    stale = Vehicle("TRUNK-1", battery_mwh=10 ** 12, thermal_ok=True,
                    dock_ready=True, route_version=old_ver)
    r = desk.issue("ORD-STALE", stale, new_route)
    assert r["status"] == DISPATCH_STALE_VERSION


def test_unreachable_dispatch(engine, desk):
    """隔断不可达 -> UNREACHABLE, 不进入后续电量/温控判断。"""
    # 构造孤岛: 选一个只有入边没有出边的目标不易, 直接用自构小图
    import tempfile as _tf
    with _tf.TemporaryDirectory() as tmp:
        g = os.path.join(tmp, "g.txt")
        w = os.path.join(tmp, "w.txt")
        with open(g, "w") as f:
            f.write("CCGRAPH1\n2 1\n0 1 10 1 0 0\n")
        with open(w, "w") as f:
            f.write("CCWAVES1\nC 0\n")
        iso = NativeEngine(); iso.load(g); iso.apply(w)
        route = iso.query(0, 1, 0, 0)
        v = Vehicle("X", 10 ** 9, True, True, route["version"])
        r = desk.issue("ORD-UNREACH", v, route)
        assert r["status"] == DISPATCH_UNREACHABLE
        iso.close()


def test_neighbor_trip_still_goes(engine, desk):
    """邻近电量宽裕、月台就绪的班次不受前序暂扣影响, 照常发车。"""
    route = _route(engine, 200, 800)
    ver = route["version"]
    # 先发一条被暂扣的
    held = Vehicle("TRUNK-2", route["energy"] - 1, True, True, ver)
    desk.issue("ORD-HOLD", held, route)
    # 邻近班次一切正常
    fine = Vehicle("TRUNK-3", route["energy"] * 5, True, True, ver)
    r = desk.issue("ORD-GO", fine, route)
    assert r["status"] == DISPATCH_GO
    assert desk.get_order("ORD-GO")["status"] == DISPATCH_GO


def test_order_is_read_only(engine, desk):
    """派令签发入库即凭唯一编码锁死, UPDATE/DELETE 必须被拦截。"""
    route = _route(engine, 100, 900)
    ver = route["version"]
    v = Vehicle("TRUNK-1", route["energy"] * 5, True, True, ver)
    issued = desk.issue("ORD-LOCK", v, route)
    assert issued["status"] == DISPATCH_GO

    # 触发器拦截改写
    assert desk.attempt_alter("ORD-LOCK", DISPATCH_HOLD_BATTERY) == "ALTER_BLOCKED"
    # 记录原样未动
    assert desk.get_order("ORD-LOCK")["status"] == DISPATCH_GO

    # 直接 SQL DELETE 也被拦截
    with pytest.raises(sqlite3.IntegrityError):
        desk.conn.execute("DELETE FROM dispatch_orders WHERE order_code=?",
                          ("ORD-LOCK",))
    # 同编码重发 -> 唯一约束, 返回 LOCKED 而非覆盖
    again = desk.issue("ORD-LOCK", v, route)
    assert again["status"] == DISPATCH_LOCKED
    assert desk.get_order("ORD-LOCK")["status"] == DISPATCH_GO
