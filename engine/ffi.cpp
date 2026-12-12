// SPDX-License-Identifier: Apache-2.0
// 跨语言封送层: 暴露 C ABI 供 Python ctypes 调用
#include "engine.hpp"

#include <cstring>
#include <new>

using namespace cc;

extern "C" {

struct CResult {
    int64_t energy;
    int64_t duration;
    int32_t hops;
    int32_t reachable;
    uint64_t version;
};

void* cc_engine_new(void) {
    return new (std::nothrow) Engine();
}
void cc_engine_free(void* h) { delete static_cast<Engine*>(h); }

int cc_engine_load(void* h, const char* path, char* err, size_t errlen) {
    std::string e;
    bool ok = static_cast<Engine*>(h)->load(path, e);
    if (!ok && err && errlen) std::snprintf(err, errlen, "%s", e.c_str());
    return ok ? 0 : -1;
}
int cc_apply_commands(void* h, const char* path, char* err, size_t errlen) {
    std::string e;
    bool ok = static_cast<Engine*>(h)->apply_commands(path, e);
    if (!ok && err && errlen) std::snprintf(err, errlen, "%s", e.c_str());
    return ok ? 0 : -1;
}
uint64_t cc_version(void* h) { return static_cast<Engine*>(h)->version_; }
void cc_set_radix(void* h, int32_t on) { static_cast<Engine*>(h)->set_radix(on != 0); }
uint32_t cc_node_count(void* h) { return static_cast<Engine*>(h)->n_; }
uint64_t cc_edge_count(void* h) { return static_cast<Engine*>(h)->m_; }

int cc_query(void* h, uint32_t s, uint32_t t, int64_t depart, int64_t cooling,
             int32_t bidir, CResult* out, uint32_t* pathbuf, uint32_t pathcap,
             uint32_t* pathlen) {
    Engine* g = static_cast<Engine*>(h);
    if (s >= g->n_ || t >= g->n_) return -2;
    QueryResult qr = g->query(s, t, depart, cooling, bidir != 0);
    out->reachable = qr.reachable ? 1 : 0;
    out->version = g->version_;
    if (qr.reachable) {
        out->energy = qr.cost.en;
        out->duration = qr.cost.du;
        out->hops = qr.cost.hop;
    } else {
        out->energy = 0;
        out->duration = 0;
        out->hops = 0;
    }
    uint32_t need = uint32_t(qr.path.size());
    if (pathlen) *pathlen = need;
    if (pathbuf && need <= pathcap && need)
        std::memcpy(pathbuf, qr.path.data(), size_t(need) * sizeof(uint32_t));
    return need > pathcap ? 1 : 0;  // 1: 缓冲区不足(结果仍有效, 仅路径截断)
}

// 批量查询: 单次跨语言封送跑完整批, 摊薄 ctypes 逐趟调用开销
int cc_query_batch(void* h, const uint32_t* st, const int64_t* dep,
                   const int64_t* cool, uint32_t count, int32_t bidir,
                   CResult* outs, uint32_t* pathbuf, uint32_t pathcap,
                   uint32_t* pathlens) {
    Engine* g = static_cast<Engine*>(h);
    uint32_t cursor = 0;
    for (uint32_t i = 0; i < count; ++i) {
        QueryResult qr = g->query(st[2 * i], st[2 * i + 1], dep[i], cool[i], bidir != 0);
        outs[i].reachable = qr.reachable ? 1 : 0;
        outs[i].version = g->version_;
        if (qr.reachable) {
            outs[i].energy = qr.cost.en;
            outs[i].duration = qr.cost.du;
            outs[i].hops = qr.cost.hop;
        } else {
            outs[i].energy = 0;
            outs[i].duration = 0;
            outs[i].hops = 0;
        }
        uint32_t need = uint32_t(qr.path.size());
        pathlens[i] = need;
        if (need && cursor + need <= pathcap) {
            std::memcpy(pathbuf + cursor, qr.path.data(), size_t(need) * sizeof(uint32_t));
            cursor += need;
        }
    }
    return 0;
}

}  // extern "C"
