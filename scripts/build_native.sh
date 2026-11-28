#!/usr/bin/env bash
# Build the C++ and Rust retrieval kernels as shared libraries for the ctypes
# bridge in services/api/native.py. Uses CMake when available and falls back to
# a direct compiler invocation so the bridge can be built on machines without it.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="$ROOT/build/native/lib"
mkdir -p "$OUT"

cd "$ROOT"

if command -v cmake >/dev/null 2>&1; then
    cmake -S engines/cpp-search -B build/native/cpp -DCMAKE_BUILD_TYPE=Release >/dev/null
    cmake --build build/native/cpp >/dev/null
    cp build/native/cpp/libipx_search.* "$OUT"/ 2>/dev/null || true
else
    case "$(uname -s)" in
        Darwin) LINK="-dynamiclib"; SUFFIX="dylib" ;;
        *) LINK="-shared"; SUFFIX="so" ;;
    esac
    c++ -std=c++20 -O2 -fPIC "$LINK" \
        -Iengines/cpp-search/include \
        -o "$OUT/libipx_search.$SUFFIX" \
        engines/cpp-search/src/cosine.cpp
fi

cargo build --release --manifest-path engines/rust-executor/Cargo.toml >/dev/null
case "$(uname -s)" in
    Darwin) RUST_LIB="libipx_retrieval_core.dylib" ;;
    *) RUST_LIB="libipx_retrieval_core.so" ;;
esac
cp "engines/rust-executor/target/release/$RUST_LIB" "$OUT/"

ls -1 "$OUT"
