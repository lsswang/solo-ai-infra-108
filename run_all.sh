#!/usr/bin/env bash
# 三线独立把关总入口: 先清旧产物, 再依次跑一线/二线/三线
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONPATH="$PWD"

echo "########## 清理旧编译产物 ##########"
make clean
rm -f gmon.out data/*.db data/perf_*.db-* 2>/dev/null || true
make

echo; echo "########## 第一线: 图算语义与零偏差 ##########"
python3 -m pytest tests/test_line1_graph.py -v

echo; echo "########## 第二线: 派令台裁决与只读锁 ##########"
python3 -m pytest tests/test_line2_dispatch.py -v

echo; echo "########## 第三线: 单核隔离性能红线 ##########"
taskset -c 0 python3 tests/perf_line3.py
