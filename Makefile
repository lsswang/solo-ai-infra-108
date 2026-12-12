# 原生寻路引擎构建
CXX ?= g++
CXXFLAGS ?= -O3 -std=c++17 -Wall -Wextra -flto -fno-exceptions -fno-rtti
LDFLAGS ?=

SRC := engine/engine.cpp engine/ffi.cpp engine/cli.cpp
LIB := build/libcoldpath.so
CLI := build/cccli

.PHONY: all clean
all: $(LIB) $(CLI)

build:
	mkdir -p build

$(LIB): engine/engine.cpp engine/ffi.cpp engine/engine.hpp | build
	$(CXX) $(CXXFLAGS) -fPIC -shared engine/engine.cpp engine/ffi.cpp -o $@ $(LDFLAGS)

$(CLI): engine/engine.cpp engine/cli.cpp engine/engine.hpp | build
	$(CXX) $(CXXFLAGS) engine/engine.cpp engine/cli.cpp -o $@ $(LDFLAGS)

clean:
	rm -rf build __pycache__ */__pycache__ .pytest_cache data/*.db
