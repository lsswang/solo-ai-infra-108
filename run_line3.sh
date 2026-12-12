#!/usr/bin/env bash
# 仅第三线: taskset 单核隔离, 连续与逆序跳格双视图五轮
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONPATH="$PWD"
taskset -c 0 python3 tests/perf_line3.py
