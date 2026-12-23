#!/usr/bin/env bash
# Fetches the three outside pieces, at fixed versions, into deps/ (about 2 GB):
#   deps/gcc          a prebuilt RISC-V GCC (xPack), checksum verified
#   deps/riscv-tests  the official test suite
#   deps/spike        Spike, the RISC-V reference simulator, built from source
# No root needed, except that Spike needs `dtc` (package device-tree-compiler)
# on the PATH. A piece that is already there is left alone.
#   usage: tools/setup.sh        DEPS=/other/folder and JOBS=4 can be set
set -euo pipefail
here=$(cd "$(dirname "$0")/.." && pwd)
DEPS=${DEPS:-$here/deps}
JOBS=${JOBS:-4}

GCC_VERSION=15.2.0-1
GCC_SHA256=aaaa8060c914851a3e5ee1ba82cc3d6f80972f90638a05c6e823a37557a33758
TESTS_COMMIT=d11abcf43810c3f3abcb3e033d4b7de165cd07e7
SPIKE_COMMIT=df96bd60098cdc0a14413e07d33ea15ed4fd2b9a

mkdir -p "$DEPS"
cd "$DEPS"

# clone_at <url> <commit> <folder> [submodules...]
clone_at() {
    local url=$1 commit=$2 dir=$3
    shift 3
    if [ ! -d "$dir" ]; then
        git init -q "$dir"
        git -C "$dir" remote add origin "$url"
    fi
    git -C "$dir" cat-file -e "$commit^{commit}" 2>/dev/null ||
        git -C "$dir" fetch -q --depth 1 origin "$commit" </dev/null
    git -C "$dir" checkout -q "$commit"
    git -C "$dir" submodule update -q --init --depth 1 "$@" </dev/null
}

if [ ! -x gcc/bin/riscv-none-elf-gcc ]; then
    tarball=xpack-riscv-none-elf-gcc-$GCC_VERSION-linux-x64.tar.gz
    curl -sSfL -o "$tarball" "https://github.com/xpack-dev-tools/riscv-none-elf-gcc-xpack/releases/download/v$GCC_VERSION/$tarball"
    echo "$GCC_SHA256  $tarball" | sha256sum -c -
    mkdir -p gcc
    tar xzf "$tarball" -C gcc --strip-components=1
    rm "$tarball"
fi

clone_at https://github.com/riscv-software-src/riscv-tests "$TESTS_COMMIT" riscv-tests env

if [ ! -x spike ]; then
    clone_at https://github.com/riscv-software-src/riscv-isa-sim "$SPIKE_COMMIT" spike-src
    mkdir -p spike-build
    (cd spike-build &&
        CFLAGS=-O2 CXXFLAGS=-O2 ../spike-src/configure > configure.log 2>&1 &&
        make -j"$JOBS" spike > make.log 2>&1) ||
        { echo "Spike build failed, see $DEPS/spike-build/*.log"; exit 1; }
    strip -o spike spike-build/spike
fi
echo "setup: ready in $DEPS"
