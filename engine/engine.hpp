// SPDX-License-Identifier: Apache-2.0
// 多式联运冷链动态时窗限行最短能耗原生寻路引擎
// 存储权衡: CSR 紧凑主阵列(高缓存命中, 改窗/封路原地常数覆写) + 溢出邻接表(临时便道免重排)
// 算法权衡: 四叉堆双向 Dijkstra + 递增时间戳版本数组(免全量清零, 对调窗/温区变化天然免疫)
#pragma once

#include <cstdint>
#include <string>
#include <vector>

namespace cc {

using i32 = int32_t;
using i64 = int64_t;
using u32 = uint32_t;
using u64 = uint64_t;
using u8 = uint8_t;

constexpr i64 kInf = (1LL << 62);

struct DirState;
class Engine;

// 严格词典序三元组标签: (总能耗 mWh, 总时长 min, 跳数)
struct Lex {
    i64 en = 0;
    i64 du = 0;
    i32 hop = 0;

    bool operator<(const Lex& o) const {
        if (en != o.en) return en < o.en;
        if (du != o.du) return du < o.du;
        return hop < o.hop;
    }
    bool operator<=(const Lex& o) const { return !(o < *this); }
    bool operator>=(const Lex& o) const { return !(*this < o); }
    Lex operator+(const Lex& o) const { return {en + o.en, du + o.du, hop + o.hop}; }
};

// 词典序标签打包为单个单调复合键, 供基数堆使用。
// 布局: 能量 30 位(bit34..63) | 时长 26 位(bit8..33) | 跳数 8 位(bit0..7)。
// 冷链实测能量 < 2^14、单趟时长/跳数远低于位宽; 此处再做饱和钳制, 杜绝极端值串位。
inline u64 lex_key(i64 en, i64 du, i32 hop) {
    constexpr u64 MASK_EN = (1ULL << 30) - 1;
    constexpr u64 MASK_DU = (1ULL << 26) - 1;
    u64 a = static_cast<u64>(en < 0 ? 0 : (u64(en) > MASK_EN ? MASK_EN : en));
    u64 b = static_cast<u64>(du < 0 ? 0 : (u64(du) > MASK_DU ? MASK_DU : du));
    u64 c = static_cast<u64>(hop < 0 ? 0 : (hop > 255 ? 255 : hop));
    return (a << 34) | (b << 8) | c;
}

// 单调基数堆: 65 个按 MSB 分层的桶, push O(1) 摊还, pop 摊还 O(log C), 无 sift-down
class RadixHeap {
public:
    std::vector<u32> bucket[65];
    u64 last = 0;
    u64 size_ = 0;

    void clear() {
        for (auto& b : bucket) b.clear();
        last = 0;
        size_ = 0;
    }
    void reserve(size_t cap) {
        for (auto& b : bucket) b.reserve(cap / 8 + 4);
    }
    bool empty() const { return size_ == 0; }
    static int bsr64(u64 x) { return 63 - __builtin_clzll(x); }

    void push(u64 key, u32 node) {
        int b = (key == last || (key ^ last) == 0) ? 0 : bsr64(key ^ last) + 1;
        if (b > 64) b = 64;
        bucket[b].push_back(node);
        ++size_;
    }
    u32 pop(const Engine& g, const DirState& d, u64& key_out);

private:
    void redistribute(int b, const Engine& g, const DirState& d);
};

struct QueryResult {
    Lex cost{};
    bool reachable = false;
    std::vector<u32> path;  // 边 id 序列, 起终点重合时为空
};

// 单方向搜索状态: 版本戳数组, 跨查询复用, 免全量清零
struct DirState {
    std::vector<i64> en, du;
    std::vector<i32> hop, par, pare, pos;
    std::vector<u32> ver;
    std::vector<u32> heap;          // 四叉堆, 存节点 id
    RadixHeap rheap;                // 基数堆 (热路径默认)
    u32 stamp = 0;

    void init(u32 n) {
        en.assign(n, 0);
        du.assign(n, 0);
        hop.assign(n, 0);
        par.assign(n, -1);
        pare.assign(n, -1);
        pos.assign(n, -1);
        ver.assign(n, 0);
        heap.reserve(n);
        rheap.reserve(n);
    }
    void begin_query() {
        ++stamp;  // 递增时间戳: 旧 ver 自然失效, 无需 O(n) 清零
        heap.clear();
        rheap.clear();
    }
    bool has(u32 v) const { return ver[v] == stamp; }
};

// 单条边的全部静态/动态属性, 32 字节紧凑排列: 松弛时一次缓存行取回
struct alignas(32) EdgeAttr {
    u32 from;
    u32 to;
    u32 base;   // 基础能耗 mWh
    i32 dur;    // 通行分钟
    i64 wl;     // 限行窗左界 (闭)
    i64 wr;     // 限行窗右界 (开)
    u8 flags;   // bit0: 封闭
};

class Engine {
public:
    u32 n_ = 0;
    u64 m_ = 0;                 // 含动态便道在内的边总数
    u64 version_ = 0;           // 路网限行版次, 每波指令 +1
    u32 static_edges_ = 0;      // 建图时装入 CSR 的边数

    // CSR 出边 / 入边(反向搜索用), 槽内放边 id
    std::vector<u32> off_, ioff_;
    std::vector<u32> adj_, iadj_;
    // 溢出邻接: 动态加挂的临时便道
    std::vector<std::vector<u32>> xout_, xin_;

    // 原地限行属性表 (下标为边 id), 改窗/封路常数级原地覆写
    std::vector<EdgeAttr> edges_;

    DirState fwd_, rev_;

    bool load(const std::string& path, std::string& err);
    bool apply_commands(const std::string& path, std::string& err);

    // 单条指令 (版次 +1)
    void cmd_window(u32 eid, i64 l, i64 r);
    void cmd_close(u32 eid);
    void cmd_reopen(u32 eid);
    u32 cmd_add(u32 u, u32 v, u32 base, i32 dur, i64 l, i64 r);

    // 边在班次 depart 时刻是否不可用: 封闭 或 落入左闭右开限行窗
    inline bool blocked(u32 eid, i64 depart) const {
        const EdgeAttr& e = edges_[eid];
        if (e.flags & 1u) return true;
        return e.wl <= depart && depart < e.wr;  // 左闭右开: depart==wr 放行
    }

    // 实时边能耗: 基础能耗 + 通行时长 * 温区制冷速率 (纯整数 mWh)
    inline Lex edge_cost(u32 eid, i64 cooling) const {
        const EdgeAttr& e = edges_[eid];
        return {static_cast<i64>(e.base) + cooling * static_cast<i64>(e.dur),
                static_cast<i64>(e.dur), 1};
    }

    QueryResult query(u32 s, u32 t, i64 depart, i64 cooling, bool bidir);
    QueryResult query_uni(u32 s, u32 t, i64 depart, i64 cooling);
    QueryResult query_bi(u32 s, u32 t, i64 depart, i64 cooling);

    // 堆选择: true=基数堆(默认热路径), false=四叉堆(A/B 对照与交叉校验)
    bool use_radix_ = true;
    void set_radix(bool on) { use_radix_ = on; }

private:
    void build_csr(const std::vector<u32>& eu, const std::vector<u32>& ev);
    bool h_less(const DirState& d, u32 x, u32 y) const;
    void h_sift_up(DirState& d, u32 idx);
    void h_sift_down(DirState& d, u32 idx);
    void h_push(DirState& d, u32 v);
    u32 h_pop(DirState& d);
    void d_push(DirState& d, u32 v) {
        if (use_radix_) d.rheap.push(lex_key(d.en[v], d.du[v], d.hop[v]), v);
        else h_push(d, v);
    }
    // 当前方向下一个将出堆标签的能量分量下界 (基数堆取门槛 last, 四叉堆取堆顶)
    i64 d_lower_en(const DirState& d) const;
    bool d_empty(const DirState& d) const {
        return use_radix_ ? d.rheap.empty() : d.heap.empty();
    }
    u32 d_pop(DirState& d);
    Lex d_top(const DirState& d) const;
    void relax(DirState& d, u32 u, u32 eid, u32 v, const Lex& w);
    bool lex_improve(DirState& d, u32 v, const Lex& nd) const;
};

}  // namespace cc
