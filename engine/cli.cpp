// SPDX-License-Identifier: Apache-2.0
// CLI: cccli run graph waves queries output [--uni]
#include <cstdio>
#include <string>

#include "engine.hpp"

using namespace cc;

namespace {
i64 next_i64(const std::string& s, size_t& p) {
    while (p < s.size() && (s[p] == ' ' || s[p] == '\n' || s[p] == '\r' || s[p] == '\t')) ++p;
    bool neg = false;
    if (s[p] == '-') { neg = true; ++p; }
    i64 x = 0;
    while (p < s.size() && s[p] >= '0' && s[p] <= '9') { x = x * 10 + (s[p] - '0'); ++p; }
    return neg ? -x : x;
}
std::string slurp(const std::string& path) {
    FILE* f = std::fopen(path.c_str(), "rb");
    if (!f) return {};
    std::fseek(f, 0, SEEK_END);
    long sz = std::ftell(f);
    std::fseek(f, 0, SEEK_SET);
    std::string out(sz, '\0');
    std::fread(out.data(), 1, out.size(), f);
    std::fclose(f);
    return out;
}
}  // namespace

int main(int argc, char** argv) {
    if (argc < 5) {
        std::fprintf(stderr, "usage: %s run graph waves queries output [--uni]\n", argv[0]);
        return 2;
    }
    bool bidir = true;
    for (int i = 5; i < argc; ++i)
        if (std::string(argv[i]) == "--uni") bidir = false;
    Engine g;
    std::string err;
    if (!g.load(argv[2], err)) { std::fprintf(stderr, "load: %s\n", err.c_str()); return 1; }
    if (!g.apply_commands(argv[3], err)) {
        std::fprintf(stderr, "waves: %s\n", err.c_str());
        return 1;
    }
    std::string q = slurp(argv[4]);
    size_t p = 0;
    i64 qn = next_i64(q, p);
    FILE* out = std::fopen(argv[5], "wb");
    if (!out) { std::fprintf(stderr, "open output failed\n"); return 1; }
    std::fprintf(out, "CCRESULT1\n");
    for (i64 i = 0; i < qn; ++i) {
        u32 s = u32(next_i64(q, p));
        u32 t = u32(next_i64(q, p));
        i64 dep = next_i64(q, p);
        i64 cool = next_i64(q, p);
        QueryResult r = g.query(s, t, dep, cool, bidir);
        if (r.reachable)
            std::fprintf(out, "%lld %lld %d %llu\n", (long long)r.cost.en,
                         (long long)r.cost.du, r.cost.hop,
                         (unsigned long long)g.version_);
        else
            std::fprintf(out, "INF %llu\n", (unsigned long long)g.version_);
    }
    std::fclose(out);
    return 0;
}
