# 多式联运冷链动态时窗限行最短能耗寻路引擎

原生（C++17）图算引擎 + Python 冷链发车派令台。面向一万六千余枢纽、六万五千余
有向边、八轮动态限行调窗与三百趟班次批量重算的实时调度场景。

## 1. 架构总览

```
                       ┌────────────────────────────────────────────┐
   data/*.txt  ───────▶│  C++17 原生引擎 libcoldpath.so (C ABI)      │
   (图/调窗/班次)       │  CSR + 溢出邻接表 │ 基数堆/四叉堆双向Dijkstra│
                       └───────────────┬────────────────────────────┘
                                       │ ctypes 封送 (单趟 / 批量)
                       ┌───────────────▼────────────────────────────┐
                       │  Python 派令台 coldchain/dispatch.py        │
                       │  余量/温控/月台/版次裁决 → SQLite 只读落库   │
                       └────────────────────────────────────────────┘
   coldchain/reference.py  纯 Python 堆优化 Dijkstra, 作为逐条对齐的 oracle
```

| 组件 | 文件 | 职责 |
| --- | --- | --- |
| 引擎核心 | `engine/engine.hpp`, `engine/engine.cpp` | 图存储、限行、双向 Dijkstra、双堆实现 |
| 跨语言封送 | `engine/ffi.cpp` | C ABI，单趟 `cc_query` 与批量 `cc_query_batch` |
| 命令行 | `engine/cli.cpp` | 离线批算 `cccli run ...` |
| Python 绑定 | `coldchain/native.py` | ctypes 封装 |
| 参考 oracle | `coldchain/reference.py` | 纯 Python 整数 Dijkstra，正确性基准 |
| 数据生成 | `coldchain/datagen.py` | 确定性 LCG 全量路网 + 手工微网 |
| 派令台 | `coldchain/dispatch.py` | 裁决状态机 + SQLite 触发器只读锁 |

## 2. 两组底层权衡的定夺

### 2.1 图拓扑存储：CSR 主阵列 + 溢出邻接表（混合方案）

* 建图时全部常态边压入**压缩稀疏行（CSR）**：`off_/adj_`（出边）与
  `ioff_/iadj_`（入边，供反向搜索），边属性收拢为 32 字节对齐的
  `EdgeAttr` 结构数组，松弛时一条边的属性落在同一缓存行。
* 八轮调窗/封路/解封只对边属性数组做**常数级原地覆写**（`wl/wr/flags`），
  不动拓扑，天然无脏缓存；版次 `version_` 每波指令自增。
* 临时便道（`A` 指令）不重排全图，挂到每节点的**溢出邻接表**
  `xout_/xin_`，规避了纯 CSR “加边即全图重排”的代价，也避免了纯动态链表
  “出边指针散落堆内、缓存失效”的常态性能损失。

### 2.2 多趟重算加速：无预计算的双向 Dijkstra + 版本戳数组

* 放弃层级收缩（CH）/预计算启发：频繁调窗与温区系数变化会让大面积捷径失效，
  重预处理停顿在高频重算下不划算。
* 采用**双向四叉堆/基数堆 Dijkstra**，无需任何预计算，对八轮限行变更与车型
  温区差异天然免疫，每趟独立按当前边权与限行态松弛。
* `DirState` 用**递增时间戳版本数组**（`ver[]` + `stamp`）跨查询复用，
  免 O(n) 全量清零。
* 堆实现可切换（`cc_set_radix`）：
  * **基数堆（默认热路径）**：本路网能量键域窄（结果能耗实测 < 2^14）且
    Dijkstra 单调出堆，词典序标签打包为单个 64 位复合键，push O(1)、
    pop 摊还 O(log C)，无四叉堆的 sift-down 比较风暴；
  * **四叉堆（A/B 对照）**：保留作为独立第二实现，测试中两者结果必须逐条
    一致，互为正确性交叉校验。

## 3. 语义规约（与参考脚本严格一致）

* **整数权，零浮点**：边能耗 `base + dur * cooling`，全程 64 位整数 mWh，
  两条仅差 1 mWh 的路线不会被舍入混同。
* **左闭右开限行窗 `[wl, wr)`**：`wl <= depart < wr` 判定拦截；
  `depart == wl` 拦截、`depart == wr` 放行。
* **封闭边**：`flags & 1` 剔除，解封仅清位。
* **严格词典序**：总能耗 → 总时长 → 跳数；平手再以节点 id 保证完全序，
  使原生引擎与 Python oracle 的展开顺序确定、可逐条对齐。
* 起终点重合返回零成本空路径；限行隔断返回不可达。

## 4. 文件格式

```
CCGRAPH1            图头
N E                 节点数 / 边数
u v base dur wl wr  每条边: 端点, 基础能耗mWh, 时长min, 限行窗[wl,wr)

CCWAVES1            调窗头
W eid l r           改窗
C eid               封路
O eid               解封
A u v base dur l r  加挂临时便道
```

## 5. 派令台裁决链（严格优先级）

1. 不可达 → `UNREACHABLE`
2. 引擎版次 ≠ 派令台持有版次 → `STALE_VERSION`（拒绝凭旧路网误发断链）
3. 路线能耗 > 车载余量 → `HOLD_BATTERY`
4. 温控检定失效 → `REJECT_THERMAL`
5. 收货月台锁闭 → `WAIT_DOCK`
6. 全绿 → `GO`

派令表上建有 `BEFORE UPDATE` / `BEFORE DELETE` 触发器，派令一旦凭唯一编码
签发入库即锁死只读，任何改写/删除都被 SQLite `IntegrityError` 拦截，同编码
重发返回 `ORDER_LOCKED` 而非覆盖。

## 6. 构建与三线把关

```bash
make            # 产出 build/libcoldpath.so 与 build/cccli
./run_all.sh    # 清旧产物 -> 一线 -> 二线 -> 三线(taskset 单核)
```

| 把关线 | 入口 | 内容 |
| --- | --- | --- |
| 一线 | `tests/test_line1_graph.py` | 1mWh 微差、左闭右开边界、次级优胜、八轮无脏缓存、双堆×双向 300 趟零偏差 |
| 二线 | `tests/test_line2_dispatch.py` | 封路超耗拦截、旧版次误发、温控/月台拦截、邻班次放行、派令只读 |
| 三线 | `tests/perf_line3.py` | 单核五轮建图/调窗/批查+落库，连续与逆序跳格双视图时延分位、加速比、内存 |

### 实测（单 CPU 核，aarch64，gcc 12 -O3 LTO）

* 单趟寻路中位约 **0.05 ms**、P95 ≤ 0.09 ms（红线 100 ms）；
* 相对解释型 Python 堆优化 Dijkstra 快 **300 倍以上**（红线 30×）；
* 峰值物理内存约 **66 MB**（红线 128 MB）；
* 建图约 2 ms、八轮改窗约 0.25 ms（原地覆写）。

## 7. 端到端演示

```bash
PYTHONPATH=. python3 examples/demo_e2e.py
```
