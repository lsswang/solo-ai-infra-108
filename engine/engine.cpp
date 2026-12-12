// SPDX-License-Identifier: Apache-2.0
#include "engine.hpp"

#include <algorithm>
#include <cstdio>
#include <cstring>

namespace cc {
namespace {

// 极简高速整数读取器, 避免 iostream 解析瓶颈
struct Scanner {
    const char* p;
    const char* end;
    explicit Scanner(const std::string& s) : p(s.data()), end(s.data() + s.size()) {}
    void ws() {
        while (p < end && (*p == ' ' || *p == '\t' || *p == '\r' || *p == '\n')) ++p;
    }
    bool eof() {
        ws();
        return p >= end;
    }
    bool token(std::string& out) {
        ws();
        const char* st = p;
        while (p < end && *p != ' ' && *p != '\t' && *p != '\r' && *p != '\n') ++p;
        if (p == st) return false;
        out.assign(st, p);
        return true;
    }
    bool take_i64(i64& v) {
        ws();
        bool neg = false;
        if (p < end && *p == '-') { neg = true; ++p; }
        if (p >= end || (*p < '0' || *p > '9')) return false;
        u64 x = 0;
        while (p < end && *p >= '0' && *p <= '9') { x = x * 10 + u64(*p - '0'); ++p; }
        v = neg ? -static_cast<i64>(x) : static_cast<i64>(x);
        return true;
    }
};

bool read_file(const std::string& path, std::string& out, std::string& err) {
    FILE* f = std::fopen(path.c_str(), "rb");
    if (!f) { err = "cannot open " + path; return false; }
    std::fseek(f, 0, SEEK_END);
    long sz = std::ftell(f);
    std::fseek(f, 0, SEEK_SET);
    out.resize(size_t(sz < 0 ? 0 : sz));
    size_t rd = std::fread(out.data(), 1, out.size(), f);
    out.resize(rd);
    std::fclose(f);
    return true;
}

}  // namespace

void Engine::build_csr(const std::vector<u32>& eu, const std::vector<u32>& ev) {
    off_.assign(n_ + 1, 0);
    ioff_.assign(n_ + 1, 0);
    for (u32 e = 0; e < static_edges_; ++e) {
        ++off_[eu[e] + 1];
        ++ioff_[ev[e] + 1];
    }
    for (u32 i = 0; i < n_; ++i) {
        off_[i + 1] += off_[i];
        ioff_[i + 1] += ioff_[i];
    }
    adj_.resize(static_edges_);
    iadj_.resize(static_edges_);
    std::vector<u32> pc(off_.begin(), off_.end()), ipc(ioff_.begin(), ioff_.end());
    for (u32 e = 0; e < static_edges_; ++e) {
        adj_[pc[eu[e]]++] = e;
        iadj_[ipc[ev[e]]++] = e;
    }
}

bool Engine::load(const std::string& path, std::string& err) {
    std::string data;
    if (!read_file(path, data, err)) return false;
    Scanner sc(data);
    std::string tag;
    if (!sc.token(tag) || tag != "CCGRAPH1") { err = "bad graph header"; return false; }
    i64 nv, ne;
    if (!sc.take_i64(nv) || !sc.take_i64(ne) || nv <= 0 || ne <= 0) { err = "bad graph size"; return false; }
    n_ = u32(nv);
    m_ = 0;
    version_ = 0;

    std::vector<u32> eu(ne), ev(ne);
    edges_.resize(size_t(ne));

    for (i64 e = 0; e < ne; ++e) {
        i64 u, v, base, dur, l, r;
        if (!sc.take_i64(u) || !sc.take_i64(v) || !sc.take_i64(base) || !sc.take_i64(dur) ||
            !sc.take_i64(l) || !sc.take_i64(r)) {
            err = "bad edge record at " + std::to_string(e);
            return false;
        }
        eu[e] = u32(u);
        ev[e] = u32(v);
        edges_[e] = {u32(u), u32(v), u32(base), i32(dur), l, r, 0};
    }
    static_edges_ = u32(ne);
    build_csr(eu, ev);
    xout_.assign(n_, {});
    xin_.assign(n_, {});
    fwd_.init(n_);
    rev_.init(n_);
    m_ = u64(ne);
    return true;
}

void Engine::cmd_window(u32 eid, i64 l, i64 r) {
    edges_[eid].wl = l;
    edges_[eid].wr = r;
    ++version_;
}
void Engine::cmd_close(u32 eid) {
    edges_[eid].flags |= 1u;
    ++version_;
}
void Engine::cmd_reopen(u32 eid) {
    edges_[eid].flags &= u8(~1u);
    ++version_;
}
u32 Engine::cmd_add(u32 u, u32 v, u32 base, i32 dur, i64 l, i64 r) {
    u32 eid = u32(edges_.size());
    edges_.push_back({u, v, base, dur, l, r, 0});
    xout_[u].push_back(eid);
    xin_[v].push_back(eid);
    ++m_;
    ++version_;
    return eid;
}

bool Engine::apply_commands(const std::string& path, std::string& err) {
    std::string data;
    if (!read_file(path, data, err)) return false;
    Scanner sc(data);
    std::string tag;
    if (!sc.token(tag) || tag != "CCWAVES1") { err = "bad wave header"; return false; }
    while (!sc.eof()) {
        std::string op;
        if (!sc.token(op)) break;
        if (op == "W") {
            i64 eid, l, r;
            if (!sc.take_i64(eid) || !sc.take_i64(l) || !sc.take_i64(r)) { err = "bad W"; return false; }
            cmd_window(u32(eid), l, r);
        } else if (op == "C") {
            i64 eid;
            if (!sc.take_i64(eid)) { err = "bad C"; return false; }
            cmd_close(u32(eid));
        } else if (op == "O") {
            i64 eid;
            if (!sc.take_i64(eid)) { err = "bad O"; return false; }
            cmd_reopen(u32(eid));
        } else if (op == "A") {
            i64 u, v, base, dur, l, r;
            if (!sc.take_i64(u) || !sc.take_i64(v) || !sc.take_i64(base) || !sc.take_i64(dur) ||
                !sc.take_i64(l) || !sc.take_i64(r)) {
                err = "bad A";
                return false;
            }
            cmd_add(u32(u), u32(v), u32(base), i32(dur), l, r);
        } else {
            err = "unknown op " + op;
            return false;
        }
    }
    return true;
}

// ---------------- 四叉堆 (节点 id, 键为 DirState 上的词典序标签) ----------------
bool Engine::h_less(const DirState& d, u32 x, u32 y) const {
    if (d.en[x] != d.en[y]) return d.en[x] < d.en[y];
    if (d.du[x] != d.du[y]) return d.du[x] < d.du[y];
    if (d.hop[x] != d.hop[y]) return d.hop[x] < d.hop[y];
    return x < y;  // 完全序, 与参考脚本展开顺序一致
}
void Engine::h_sift_up(DirState& d, u32 idx) {
    u32 cur = idx;
    while (cur > 0) {
        u32 par = (cur - 1) >> 2;
        if (h_less(d, d.heap[cur], d.heap[par])) {
            std::swap(d.heap[cur], d.heap[par]);
            d.pos[d.heap[cur]] = cur;
            d.pos[d.heap[par]] = par;
            cur = par;
        } else break;
    }
}
void Engine::h_sift_down(DirState& d, u32 idx) {
    u32 sz = u32(d.heap.size());
    u32 cur = idx;
    for (;;) {
        u32 best = cur;
        u32 ch = cur * 4 + 1;
        if (ch >= sz) break;
        u32 lim = std::min(sz, ch + 4);
        for (u32 c = ch; c < lim; ++c)
            if (h_less(d, d.heap[c], d.heap[best])) best = c;
        if (best == cur) break;
        std::swap(d.heap[cur], d.heap[best]);
        d.pos[d.heap[cur]] = cur;
        d.pos[d.heap[best]] = best;
        cur = best;
    }
}
void Engine::h_push(DirState& d, u32 v) {
    d.heap.push_back(v);
    u32 idx = u32(d.heap.size() - 1);
    d.pos[v] = idx;
    h_sift_up(d, idx);
}
u32 Engine::h_pop(DirState& d) {
    u32 top = d.heap[0];
    u32 last = d.heap.back();
    d.heap.pop_back();
    if (!d.heap.empty()) {
        d.heap[0] = last;
        d.pos[last] = 0;
        h_sift_down(d, 0);
    }
    d.pos[top] = -1;
    return top;
}
u32 Engine::d_pop(DirState& d) {
    if (use_radix_) {
        u64 k;
        return d.rheap.pop(*this, d, k);
    }
    return h_pop(d);
}
Lex Engine::d_top(const DirState& d) const {
    // 仅四叉堆路径用于终止裁决; 基数堆路径用各方向已出堆门槛 last 判断
    return {d.en[d.heap[0]], d.du[d.heap[0]], d.hop[d.heap[0]]};
}
i64 Engine::d_lower_en(const DirState& d) const {
    if (use_radix_) return i64(d.rheap.last >> 34);
    return d.en[d.heap[0]];
}
bool Engine::lex_improve(DirState& d, u32 v, const Lex& nd) const {
    if (!d.has(v)) return true;
    if (nd.en != d.en[v]) return nd.en < d.en[v];
    if (nd.du != d.du[v]) return nd.du < d.du[v];
    if (nd.hop != d.hop[v]) return nd.hop < d.hop[v];
    return false;
}

// ---------------- 基数堆实现 ----------------
void RadixHeap::redistribute(int b, const Engine& g, const DirState& d) {
    std::vector<u32> old;
    old.swap(bucket[b]);
    // 新门槛 = 该桶内当前最小键
    u64 mn = UINT64_MAX;
    for (u32 v : old) mn = std::min(mn, lex_key(d.en[v], d.du[v], d.hop[v]));
    last = mn;
    for (u32 v : old) {
        u64 k = lex_key(d.en[v], d.du[v], d.hop[v]);
        int nb = (k == last) ? 0 : bsr64(k ^ last) + 1;
        if (nb > 64) nb = 64;
        bucket[nb].push_back(v);
    }
    (void)g;
}

u32 RadixHeap::pop(const Engine& g, const DirState& d, u64& key_out) {
    // 跳过空桶
    int b = 0;
    while (b <= 64 && bucket[b].empty()) ++b;
    if (b > 0) redistribute(b, g, d);
    // bucket[0] 内键均等于 last, 逐个取出并丢弃过期/陈旧项
    for (;;) {
        u32 v = bucket[0].back();
        bucket[0].pop_back();
        --size_;
        u64 k = lex_key(d.en[v], d.du[v], d.hop[v]);
        if (k == last) { key_out = k; return v; }
        // 陈旧副本: 重新按当前 last 归桶
        int nb = (k == last) ? 0 : bsr64(k ^ last) + 1;
        if (nb > 64) nb = 64;
        bucket[nb].push_back(v);
    }
}

void Engine::relax(DirState& d, u32 u, u32 eid, u32 v, const Lex& w) {
    Lex nd{d.en[u] + w.en, d.du[u] + w.du, d.hop[u] + w.hop};
    if (!lex_improve(d, v, nd)) return;
    bool existed = d.has(v);
    d.ver[v] = d.stamp;
    d.en[v] = nd.en;
    d.du[v] = nd.du;
    d.hop[v] = nd.hop;
    d.par[v] = static_cast<i32>(u);
    d.pare[v] = static_cast<i32>(eid);
    if (!existed) {
        if (use_radix_) d.rheap.push(lex_key(nd.en, nd.du, nd.hop), v);
        else h_push(d, v);
    } else if (!use_radix_) {
        h_sift_up(d, u32(d.pos[v]));
    }
    // 基数堆允许同节点多副本共存, 陈旧项在 pop 时按 last 键丢弃, 无需 decrease-key
}

// 遍历 u 的出边(fwd) 或 入边(rev, 视作 u <- v 的反向弧 v->u, 原边 eid)
template <bool FWD>
struct Neigh {
    const Engine& g;
    u32 u;
    u32 lo, hi, xi;
    explicit Neigh(const Engine& eng, u32 node) : g(eng), u(node), xi(0) {
        if (FWD) { lo = g.off_[u]; hi = g.off_[u + 1]; }
        else { lo = g.ioff_[u]; hi = g.ioff_[u + 1]; }
    }
    bool next(u32& eid, u32& other) {
        if (lo < hi) {
            eid = FWD ? g.adj_[lo] : g.iadj_[lo];
            ++lo;
            other = FWD ? g.edges_[eid].to : g.edges_[eid].from;
            return true;
        }
        const auto& xv = FWD ? g.xout_[u] : g.xin_[u];
        if (xi < xv.size()) {
            eid = xv[xi++];
            other = FWD ? g.edges_[eid].to : g.edges_[eid].from;
            return true;
        }
        return false;
    }
};

// 单向四叉堆 Dijkstra (交叉校验用基准实现)
QueryResult Engine::query_uni(u32 s, u32 t, i64 depart, i64 cooling) {
    QueryResult qr;
    if (s == t) { qr.reachable = true; return qr; }
    DirState& d = fwd_;
    d.begin_query();
    d.ver[s] = d.stamp;
    d.en[s] = 0; d.du[s] = 0; d.hop[s] = 0; d.par[s] = -1; d.pare[s] = -1;
    d_push(d, s);
    while (!d_empty(d)) {
        u32 u = d_pop(d);
        if (u == t) break;
        Neigh<true> nb(*this, u);
        u32 eid, v;
        while (nb.next(eid, v)) {
            if (blocked(eid, depart)) continue;
            relax(d, u, eid, v, edge_cost(eid, cooling));
        }
    }
    if (!d.has(t)) return qr;
    qr.reachable = true;
    qr.cost = {d.en[t], d.du[t], d.hop[t]};
    // 沿父边数组 O(跳数) 回溯, 无需重扫邻接
    std::vector<u32> rev_path;
    u32 cur = t;
    while (cur != s) {
        rev_path.push_back(u32(d.pare[cur]));
        cur = u32(d.par[cur]);
    }
    qr.path.assign(rev_path.rbegin(), rev_path.rend());
    return qr;
}

// 双向 Dijkstra (基数堆 / 四叉堆可切换)
QueryResult Engine::query_bi(u32 s, u32 t, i64 depart, i64 cooling) {
    QueryResult qr;
    if (s == t) { qr.reachable = true; return qr; }
    DirState& F = fwd_;
    DirState& R = rev_;
    F.begin_query();
    R.begin_query();
    F.ver[s] = F.stamp; F.en[s] = 0; F.du[s] = 0; F.hop[s] = 0; F.par[s] = -1; F.pare[s] = -1;
    R.ver[t] = R.stamp; R.en[t] = 0; R.du[t] = 0; R.hop[t] = 0; R.par[t] = -1; R.pare[t] = -1;
    d_push(F, s);
    d_push(R, t);

    bool have = false;
    Lex best{kInf, 0, 0};
    u32 meet = UINT32_MAX;

    auto meet_at = [&](const DirState& A, u32 v) {
        const DirState& B = (&A == &F) ? R : F;
        if (!B.has(v)) return;
        Lex cand{A.en[v] + B.en[v], A.du[v] + B.du[v], A.hop[v] + B.hop[v]};
        if (!have || cand < best) { have = true; best = cand; meet = v; }
    };

    while (!d_empty(F) || !d_empty(R)) {
        // Pohl 终止: 两方向下一个出堆能量下界之和已不优于当前最优即收敛
        if (have) {
            i64 lf = d_empty(F) ? kInf : d_lower_en(F);
            i64 lr = d_empty(R) ? kInf : d_lower_en(R);
            if (lf + lr >= best.en) break;
        }
        bool go_fwd;
        if (d_empty(F)) go_fwd = false;
        else if (d_empty(R)) go_fwd = true;
        else if (use_radix_) go_fwd = F.rheap.last <= R.rheap.last;
        else go_fwd = h_less(F, F.heap[0], R.heap[0]);

        if (go_fwd) {
            u32 u = d_pop(F);
            meet_at(F, u);  // 仅出堆节点参与汇合裁决: 其标签已最终化, 与逐边松弛等价且更省
            Neigh<true> nb(*this, u);
            u32 eid, v;
            while (nb.next(eid, v)) {
                if (blocked(eid, depart)) continue;
                relax(F, u, eid, v, edge_cost(eid, cooling));
            }
        } else {
            u32 u = d_pop(R);
            meet_at(R, u);
            Neigh<false> nb(*this, u);
            u32 eid, v;  // 反向弧: v -> u, 原边 eid
            while (nb.next(eid, v)) {
                if (blocked(eid, depart)) continue;
                relax(R, u, eid, v, edge_cost(eid, cooling));
            }
        }
    }

    if (!have) return qr;
    qr.reachable = true;
    qr.cost = best;
    // 路径: s -> meet (F.pare) 拼接 meet -> t (R.pare), O(跳数) 回溯
    std::vector<u32> left;
    u32 cur = meet;
    while (cur != s) {
        left.push_back(u32(F.pare[cur]));
        cur = u32(F.par[cur]);
    }
    std::reverse(left.begin(), left.end());
    std::vector<u32> right;
    cur = meet;
    while (cur != t) {
        right.push_back(u32(R.pare[cur]));
        cur = u32(R.par[cur]);
    }
    qr.path = std::move(left);
    qr.path.insert(qr.path.end(), right.begin(), right.end());
    return qr;
}

QueryResult Engine::query(u32 s, u32 t, i64 depart, i64 cooling, bool bidir) {
    return bidir ? query_bi(s, t, depart, cooling) : query_uni(s, t, depart, cooling);
}

}  // namespace cc
