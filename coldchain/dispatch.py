# SPDX-License-Identifier: Apache-2.0
"""冷链发车派令台: 接手寻路引擎结果, 结合余量/温控/月台拍板, 派令只读落库。"""
from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass

# 派令状态机
DISPATCH_GO = "GO"                 # 准予发车
DISPATCH_HOLD_BATTERY = "HOLD_BATTERY"   # 电量不足暂扣
DISPATCH_REJECT_THERMAL = "REJECT_THERMAL"  # 温控拒发
DISPATCH_WAIT_DOCK = "WAIT_DOCK"   # 排队候台
DISPATCH_UNREACHABLE = "UNREACHABLE"     # 限行隔断不可达
DISPATCH_STALE_VERSION = "STALE_VERSION"  # 旧路网版次误发拦截
DISPATCH_LOCKED = "ORDER_LOCKED"   # 派令已锁只读, 禁止改动


@dataclass
class Vehicle:
    trip_id: str
    battery_mwh: int          # 蓄电燃油余量 (mWh)
    thermal_ok: bool          # 冷机温控检定状态
    dock_ready: bool          # 目的仓月台空闲度
    route_version: int        # 派令台持有的路网限行版次


class DispatchDesk:
    def __init__(self, db_path: str):
        self.db_path = db_path
        self.conn = sqlite3.connect(db_path)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self._schema()

    def _schema(self) -> None:
        c = self.conn
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS route_snapshots (
                trip_id     TEXT PRIMARY KEY,
                reachable   INTEGER NOT NULL,
                energy      INTEGER,
                duration    INTEGER,
                hops        INTEGER,
                net_version INTEGER NOT NULL,
                created_ns  INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS dispatch_orders (
                order_code  TEXT PRIMARY KEY,          -- 唯一编码, 锁死只读
                trip_id     TEXT NOT NULL,
                status      TEXT NOT NULL,
                energy      INTEGER,
                net_version INTEGER NOT NULL,
                battery_mwh INTEGER NOT NULL,
                thermal_ok  INTEGER NOT NULL,
                dock_ready  INTEGER NOT NULL,
                issued_ns   INTEGER NOT NULL
            );
            """
        )
        # 派令一旦签发入库即锁死: 严禁事后 UPDATE / DELETE
        c.execute(
            "CREATE TRIGGER IF NOT EXISTS trg_order_no_update "
            "BEFORE UPDATE ON dispatch_orders BEGIN "
            "  SELECT RAISE(ABORT, 'dispatch order is read-only after issuance'); END"
        )
        c.execute(
            "CREATE TRIGGER IF NOT EXISTS trg_order_no_delete "
            "BEFORE DELETE ON dispatch_orders BEGIN "
            "  SELECT RAISE(ABORT, 'dispatch order is read-only after issuance'); END"
        )
        c.commit()

    def save_route(self, trip_id: str, result: dict) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO route_snapshots VALUES (?,?,?,?,?,?,?)",
            (trip_id, 1 if result["reachable"] else 0, result["energy"],
             result["duration"], result["hops"], result["version"],
             time.time_ns()),
        )
        self.conn.commit()

    def decide(self, vehicle: Vehicle, route: dict) -> str:
        """严格优先级裁决链。route 为引擎实时输出。"""
        if not route["reachable"]:
            return DISPATCH_UNREACHABLE
        if route["version"] != vehicle.route_version:
            # 引擎已升版而派令台仍持旧版: 拒绝凭旧路网派令发车
            return DISPATCH_STALE_VERSION
        if route["energy"] > vehicle.battery_mwh:
            return DISPATCH_HOLD_BATTERY
        if not vehicle.thermal_ok:
            return DISPATCH_REJECT_THERMAL
        if not vehicle.dock_ready:
            return DISPATCH_WAIT_DOCK
        return DISPATCH_GO

    def issue(self, order_code: str, vehicle: Vehicle, route: dict) -> dict:
        status = self.decide(vehicle, route)
        try:
            self.conn.execute(
                "INSERT INTO dispatch_orders VALUES (?,?,?,?,?,?,?,?,?)",
                (order_code, vehicle.trip_id, status, route["energy"],
                 route["version"], vehicle.battery_mwh,
                 1 if vehicle.thermal_ok else 0,
                 1 if vehicle.dock_ready else 0, time.time_ns()),
            )
            self.conn.commit()
        except sqlite3.IntegrityError as e:
            # 唯一编码冲突 = 派令已锁, 任何重发/改动一律拒绝
            return {"order_code": order_code, "status": DISPATCH_LOCKED,
                    "reason": str(e)}
        return {"order_code": order_code, "trip_id": vehicle.trip_id,
                "status": status, "energy": route["energy"],
                "net_version": route["version"]}

    def get_order(self, order_code: str) -> dict | None:
        cur = self.conn.execute(
            "SELECT order_code, trip_id, status, energy, net_version, "
            "battery_mwh, thermal_ok, dock_ready, issued_ns "
            "FROM dispatch_orders WHERE order_code=?", (order_code,))
        row = cur.fetchone()
        if not row:
            return None
        keys = ("order_code", "trip_id", "status", "energy", "net_version",
                "battery_mwh", "thermal_ok", "dock_ready", "issued_ns")
        return dict(zip(keys, row))

    def attempt_alter(self, order_code: str, new_status: str) -> str:
        """合规自检: 试图改写已签发派令, 必须被触发器拦截。"""
        try:
            self.conn.execute(
                "UPDATE dispatch_orders SET status=? WHERE order_code=?",
                (new_status, order_code))
            self.conn.commit()
            return "ALTER_ACCEPTED"  # 绝不允许出现
        except sqlite3.IntegrityError:
            return "ALTER_BLOCKED"

    def close(self) -> None:
        self.conn.close()
