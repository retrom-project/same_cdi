# Retrom SAME_CDI maintenance

The local maintenance baseline is EmulatorJS/same_cdi commit
`cfb05d803f54130adf94efef88edd816d01df7a3`, compatible with the EmulatorJS 4.2.3
linker and existing SAME_CDI state layout.

## CDIC audio timing

The core gives the guest six 75 Hz ticks to prepare a new disc read. A stopped
sound map releases its decoder on the following audio tick instead of waiting
another complete sound-map sector. The previous timing can put the guest audio
driver into repeated mute/restart cycles, causing sustained interruptions in
Nobelia Demo 1 even while rendering at its normal PAL 50 Hz.

These changes backport the CDIC timing corrections from MAME
[904d27ff43b0](https://github.com/mamedev/mame/commit/904d27ff43b01233c47fc4a0e75e462d9a695d24)
and [9c6c88b0697f](https://github.com/mamedev/mame/commit/9c6c88b0697fbe75f1df3017763fae17f3113d9d).
They do not disable guest mute commands, change CPU speed or alter state fields.
An old checkpoint also preserves the guest driver's execution state, so it may
continue the interrupted audio until the guest starts a new stream. A fresh boot
is required when comparing initialization timing.

## On-demand Range Content I/O

Under `__EMSCRIPTEN__`, `src/osd/modules/file/posixfile.cpp` routes
`posix_osd_file::read()` through `lseek()` + `::read()` (`wasi_snapshot_preview1.fd_read`)
instead of `::pread()` (`fd_pread`). `build-emulatorjs-core.sh` drops upstream
`Makefile.emulatorjs`'s debug `-s ASSERTIONS` flag (preserving
`EXCEPTION_CATCHING_ALLOWED`), raises `-s ASYNCIFY_STACK_SIZE=65536`, adds
`-s ASYNCIFY_IMPORTS=wasi_snapshot_preview1.fd_read`, and excludes hot non-I/O
MAME 68000/SCC68070 CPU, MCD212 video, slave MCU, memory-bus, audio, and
software-renderer loops via `-s ASYNCIFY_REMOVE` (keeping
`cdicdic_device::sector_tick` / `process_disc_sector` / `chd_file` / startup
loaders Asyncify-safe). `expose-content-io-asyncify.py` exposes
`Module.retromContentIOAsyncify` and `Module.retromWhenAsyncifyDone`, suppresses
premature `MainLoop.resume()` during suspended startup, and preserves `doReadv`
iovec/stream state across Asyncify unwind/rewind cycles.

## Checks

`python3 .github/rpg-runtime/test-cdic-timing.py` compiles the production CDIC
initialization and timer methods against a minimal device test double. It checks
read startup, subsequent sector cadence, cancellation, stop-marker handling and
sound-map restart without any game or BIOS. `--revision <commit>` runs the same
assertions against an earlier production implementation.

`python3 .github/rpg-runtime/test-expose-content-io-asyncify.py` verifies
`posixfile.cpp`'s Emscripten `lseek`+`read` path, `expose-content-io-asyncify.py`
negative/idempotency checks, multi-iovec `doReadv` unwind/rewind behavior in Node,
and (with `--built-js`/`--built-wasm`) the linked EmulatorJS core output.

Manual product validation uses operator-supplied games and BIOS through Retrom's
PFB import, preview, launch, checkpoint and restore flows. Check fresh startup,
continuous music, movement/SFX, guest and host mute, exit and a new launch restored
from a checkpoint. Game files, BIOS, recordings and local evidence are not source
fixtures and must not be committed.

Formal publication uses `build-release.py --output <absolute-empty-directory> --tag <tag>`.
PR and tag CI run the CDIC timing regression and the same pinned Web build.
Only annotated tags reachable from `retrom/gcfb05d803f54` may publish. The complete
source archive, license and asset integrity report accompany every release.
