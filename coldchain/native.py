# SPDX-License-Identifier: Apache-2.0
"""ctypes 封送层: 加载 libcoldpath.so, 提供与 RefEngine 同形的 query 接口。"""
from __future__ import annotations

import ctypes
import os

_LIB_PATH = os.path.join(os.path.dirname(__file__), "..", "build", "libcoldpath.so")


class _CResult(ctypes.Structure):
    _fields_ = [
        ("energy", ctypes.c_int64),
        ("duration", ctypes.c_int64),
        ("hops", ctypes.c_int32),
        ("reachable", ctypes.c_int32),
        ("version", ctypes.c_uint64),
    ]


class NativeEngine:
    def __init__(self, lib_path: str | None = None):
        self.lib = ctypes.CDLL(lib_path or os.path.abspath(_LIB_PATH))
        self._bind()
        self.handle = self.lib.cc_engine_new()
        if not self.handle:
            raise MemoryError("cc_engine_new failed")
        self.n = 0
        self.version = 0

    def _bind(self) -> None:
        L = self.lib
        L.cc_engine_new.restype = ctypes.c_void_p
        L.cc_engine_free.argtypes = [ctypes.c_void_p]
        L.cc_engine_load.argtypes = [ctypes.c_void_p, ctypes.c_char_p,
                                     ctypes.c_char_p, ctypes.c_size_t]
        L.cc_engine_load.restype = ctypes.c_int
        L.cc_apply_commands.argtypes = [ctypes.c_void_p, ctypes.c_char_p,
                                        ctypes.c_char_p, ctypes.c_size_t]
        L.cc_apply_commands.restype = ctypes.c_int
        L.cc_version.restype = ctypes.c_uint64
        L.cc_version.argtypes = [ctypes.c_void_p]
        L.cc_set_radix.argtypes = [ctypes.c_void_p, ctypes.c_int32]
        L.cc_set_radix.restype = None
        L.cc_node_count.restype = ctypes.c_uint32
        L.cc_node_count.argtypes = [ctypes.c_void_p]
        L.cc_edge_count.restype = ctypes.c_uint64
        L.cc_edge_count.argtypes = [ctypes.c_void_p]
        L.cc_query.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32,
                               ctypes.c_int64, ctypes.c_int64, ctypes.c_int32,
                               ctypes.POINTER(_CResult),
                               ctypes.POINTER(ctypes.c_uint32), ctypes.c_uint32,
                               ctypes.POINTER(ctypes.c_uint32)]
        L.cc_query.restype = ctypes.c_int
        L.cc_query_batch.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32),
            ctypes.POINTER(ctypes.c_int64), ctypes.POINTER(ctypes.c_int64),
            ctypes.c_uint32, ctypes.c_int32, ctypes.POINTER(_CResult),
            ctypes.POINTER(ctypes.c_uint32), ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_uint32)]
        L.cc_query_batch.restype = ctypes.c_int

    def _errbuf(self) -> ctypes.Array:
        return ctypes.create_string_buffer(1024)

    def load(self, path: str) -> "NativeEngine":
        eb = self._errbuf()
        rc = self.lib.cc_engine_load(self.handle, path.encode(), eb, len(eb))
        if rc != 0:
            raise RuntimeError(eb.value.decode())
        self.n = self.lib.cc_node_count(self.handle)
        return self

    def apply(self, path: str) -> None:
        eb = self._errbuf()
        rc = self.lib.cc_apply_commands(self.handle, path.encode(), eb, len(eb))
        if rc != 0:
            raise RuntimeError(eb.value.decode())
        self.version = self.lib.cc_version(self.handle)

    def query(self, s: int, t: int, depart: int, cooling: int,
              bidir: bool = True) -> dict:
        cap = max(64, self.n)  # 路径不会超过节点数
        pathbuf = (ctypes.c_uint32 * cap)()
        pathlen = ctypes.c_uint32(0)
        out = _CResult()
        rc = self.lib.cc_query(self.handle, s, t, depart, cooling,
                               1 if bidir else 0, ctypes.byref(out),
                               pathbuf, cap, ctypes.byref(pathlen))
        if rc == -2:
            raise ValueError("node id out of range")
        if out.reachable:
            path = [pathbuf[i] for i in range(pathlen.value)]
            return {"reachable": True, "energy": out.energy,
                    "duration": out.duration, "hops": out.hops,
                    "path": path, "version": out.version}
        return {"reachable": False, "energy": None, "duration": None,
                "hops": None, "path": None, "version": out.version}

    def query_batch(self, queries: list[tuple], bidir: bool = True) -> list[dict]:
        """一次封送整批 (s,t,depart,cooling), 避免逐趟 ctypes 开销。"""
        k = len(queries)
        st = (ctypes.c_uint32 * (2 * k))()
        dep = (ctypes.c_int64 * k)()
        cool = (ctypes.c_int64 * k)()
        for i, (s, t, d, c) in enumerate(queries):
            st[2 * i], st[2 * i + 1] = s, t
            dep[i], cool[i] = d, c
        outs = (_CResult * k)()
        # 路径总长有界: 每趟最多 n 跳, 按 n*k 分配上限
        cap = max(64, self.n) * k
        pathbuf = (ctypes.c_uint32 * cap)()
        lens = (ctypes.c_uint32 * k)()
        self.lib.cc_query_batch(self.handle, st, dep, cool, k,
                                1 if bidir else 0, outs, pathbuf, cap, lens)
        results = []
        cursor = 0
        for i in range(k):
            if outs[i].reachable:
                ln = lens[i]
                path = [pathbuf[cursor + j] for j in range(ln)]
                cursor += ln
                results.append({"reachable": True, "energy": outs[i].energy,
                                "duration": outs[i].duration, "hops": outs[i].hops,
                                "path": path, "version": outs[i].version})
            else:
                results.append({"reachable": False, "energy": None,
                                "duration": None, "hops": None, "path": None,
                                "version": outs[i].version})
        return results

    def edge_count(self) -> int:
        return self.lib.cc_edge_count(self.handle)

    def set_radix(self, on: bool) -> None:
        """True=基数堆(默认), False=四叉堆(A/B 对照)。"""
        self.lib.cc_set_radix(self.handle, 1 if on else 0)

    def close(self) -> None:
        if self.handle:
            self.lib.cc_engine_free(self.handle)
            self.handle = None

    def __enter__(self) -> "NativeEngine":
        return self

    def __exit__(self, *exc) -> None:
        self.close()
