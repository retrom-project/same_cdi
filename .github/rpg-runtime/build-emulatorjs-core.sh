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
assert_line = '   LDFLAGS += -s ASSERTIONS\n'
if source.count(assert_line) != 1:
    raise SystemExit("pinned RetroArch same_cdi ASSERTIONS setting changed")
# Remove debug ASSERTIONS overhead (EXCEPTION_CATCHING_ALLOWED stays intact).
source = source.replace(assert_line, '', 1)

old = 'LDFLAGS += -s ASYNCIFY=1 -s ASYNCIFY_STACK_SIZE=8192\n'
if source.count(old) != 1:
    raise SystemExit("pinned RetroArch Asyncify build setting changed")
# The shared JS FS read can suspend while fd_read is on the Wasm stack during
# MAME chd_file / cdrom_file on-demand disc reads (via cdicdic_device::sector_tick
# -> process_disc_sector and startup ROM/CHD loaders). Exclude hot non-I/O MAME
# 68000/SCC68070 CPU, MCD212 video, slave MCU, audio/XA decoding, and software
# renderer loops from Asyncify instrumentation.
asyncify_remove = ",".join([
    "m68000_base_device::*",
    "scc68070_base_device::*",
    "scc68070_device::*",
    "mcd212_device::*",
    "cdislave_hle_device::*",
    "m6805_base_device::*",
    "m68hc05*",
    "mcs51_cpu_device::*",
    "cdicdic_device::decode_*",
    "cdicdic_device::play_*",
    "cdicdic_device::ram_*",
    "cdicdic_device::regs_*",
    "dmadac_sound_device::*",
    "sound_stream::*",
    "sound_manager::*",
    "software_renderer*",
    "render_container::*",
    "palette_device::*",
    "address_space_specific*",
    "handler_entry_read*",
    "handler_entry_write*",
])
path.write_text(source.replace(
    old,
    'LDFLAGS += -s ASYNCIFY=1 -s ASYNCIFY_STACK_SIZE=65536 '
    '-s ASYNCIFY_IMPORTS=wasi_snapshot_preview1.fd_read '
    f'-s ASYNCIFY_REMOVE="{asyncify_remove}"\n',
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
