#!/usr/bin/env bash
set -euo pipefail

core_name=${1:?core name is required}
shift
test -f /source.tar && test -d /work && test -d /output
test ! -e /work/core && test ! -e /work/retroarch

restore_host_ownership() {
  chown -R "${RETROM_HOST_UID:?}:${RETROM_HOST_GID:?}" /work /output
}
trap restore_host_ownership EXIT

mkdir -p /work/core /work/retroarch /work/EmulatorJS/data/cores
tar -C /work/core -xf /source.tar

git -C /work/retroarch init -q
git -C /work/retroarch remote add origin https://github.com/EmulatorJS/RetroArch.git
git -C /work/retroarch fetch -q --depth 1 origin 6dd4353937ef48b6ec0bfbdbb15d1c5992d86927
git -C /work/retroarch checkout -q --detach FETCH_HEAD

python3 - /work/retroarch/Makefile.emulatorjs <<'PY'
from pathlib import Path
import sys

path = Path(sys.argv[1])
source = path.read_text()
old = 'LDFLAGS += -s ASYNCIFY=1 -s ASYNCIFY_STACK_SIZE=8192\n'
if source.count(old) != 1:
    raise SystemExit("pinned RetroArch Asyncify build setting changed")
# The shared JS FS read can suspend while fd_read is on the Wasm stack during
# MAME chd_file / cdrom_file on-demand disc reads.
path.write_text(source.replace(
    old,
    'LDFLAGS += -s ASYNCIFY=1 -s ASYNCIFY_STACK_SIZE=65536 -s ASYNCIFY_IMPORTS=wasi_snapshot_preview1.fd_read\n',
    1,
))
PY

jobs="${RETROM_BUILD_JOBS:-4}"
export EMSCRIPTEN="$(dirname "$(command -v emcc)")"
cd /work/core
emmake make -f Makefile.libretro clean "$@"
emmake make -j"$jobs" -f Makefile.libretro platform=emscripten \
  INITIAL_HEAP=268435456 AUTO_MEMORY_GROWTH=1 "$@"

archive=$(find . -maxdepth 1 -type f -name "${core_name}_libretro_emscripten.bc" -print)
test -n "$archive" && test -f "$archive"
install -m 0644 "$archive" "/work/retroarch/emulatorjs/${core_name}_libretro_emscripten.bc"
install -m 0644 "$archive" /work/retroarch/libretro_emscripten.a

emmake make -C /work/retroarch -f Makefile.emulatorjs \
  HAVE_CHD=1 HAVE_THREADS=0 PTHREAD_POOL_SIZE=0 ASYNC=1 HAVE_OPENGLES3=1 \
  STACK_SIZE=4194304 INITIAL_HEAP=134217728 \
  TARGET="${core_name}_libretro.js" -j"$jobs"

install -m 0644 "/work/retroarch/${core_name}_libretro.js" /output/
install -m 0644 "/work/retroarch/${core_name}_libretro.wasm" /output/
