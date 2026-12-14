#!/usr/bin/env python3
"""Unit test for expose-content-io-asyncify.py, posixfile.cpp Emscripten read path, and built artifacts."""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parents[1]
SCRIPT = ROOT / "expose-content-io-asyncify.py"

FIXTURE_JS = """\
var ABORT=false;
var HEAP8=new Int8Array(4096);
var HEAPU8=new Uint8Array(HEAP8.buffer);
var HEAPU32=new Uint32Array(HEAP8.buffer);
var Module={};
var MainLoop={func:()=>{},resumed:0,paused:0,pause(){this.paused++},resume(){this.resumed++}};
var _malloc=()=>16;
var _free=()=>{};
var _asyncify_start_unwind=()=>{};
var _asyncify_stop_unwind=()=>{};
var _asyncify_start_rewind=()=>{};
var _asyncify_stop_rewind=()=>{};
var runAndAbortIfError=fn=>fn();
var callUserCallback=fn=>fn();
var abort=msg=>{throw new Error(msg)};
var FS={
  isClosed:()=>false,
  isDir:()=>false,
  read(stream,buffer,offset,length,position){
    var seeking=typeof position!="undefined";
    if(!seeking){position=stream.position}
    var bytesRead=stream.stream_ops.read(stream,buffer,offset,length,position);
    if(!seeking)stream.position+=bytesRead;
    return bytesRead
  }
};
var doReadv=(stream,iov,iovcnt,offset)=>{var ret=0;for(var i=0;i<iovcnt;i++){var ptr=HEAPU32[iov>>2];var len=HEAPU32[iov+4>>2];iov+=8;var curr=FS.read(stream,HEAP8,ptr,len,offset);if(curr<0)return-1;ret+=curr;if(curr<len)break;if(typeof offset!="undefined"){offset+=curr}}return ret};
var Asyncify={instrumentWasmImports(imports){var importPattern=/^(fd_read|invoke_.*|__asyncjs__.*)$/;return importPattern},State:{Normal:0,Unwinding:1,Rewinding:2,Disabled:3},state:0,StackSize:65536,currData:null,handleSleepReturnValue:0,asyncPromiseHandlers:null,sleepCallbacks:[],whenDone(){return new Promise((resolve,reject)=>{Asyncify.asyncPromiseHandlers={resolve,reject}})},allocateData(){return 16},doRewind(){return Module._onRewind()},handleSleep(startAsync){if(ABORT)return;if(Asyncify.state===Asyncify.State.Normal){var reachedCallback=false;var reachedAfterCallback=false;startAsync((handleSleepReturnValue=0)=>{if(ABORT)return;Asyncify.handleSleepReturnValue=handleSleepReturnValue;reachedCallback=true;if(!reachedAfterCallback){return}Asyncify.state=Asyncify.State.Rewinding;runAndAbortIfError(()=>_asyncify_start_rewind(Asyncify.currData));if(typeof MainLoop!="undefined"&&MainLoop.func){MainLoop.resume()}var asyncWasmReturnValue,isError=false;try{asyncWasmReturnValue=Asyncify.doRewind(Asyncify.currData)}catch(err){asyncWasmReturnValue=err;isError=true}var handled=false;if(!Asyncify.currData){var asyncPromiseHandlers=Asyncify.asyncPromiseHandlers;if(asyncPromiseHandlers){Asyncify.asyncPromiseHandlers=null;(isError?asyncPromiseHandlers.reject:asyncPromiseHandlers.resolve)(asyncWasmReturnValue);handled=true}}if(isError&&!handled){throw asyncWasmReturnValue}});reachedAfterCallback=true;if(!reachedCallback){Asyncify.state=Asyncify.State.Unwinding;Asyncify.currData=Asyncify.allocateData();if(typeof MainLoop!="undefined"&&MainLoop.func){MainLoop.pause()}runAndAbortIfError(()=>_asyncify_start_unwind(Asyncify.currData))}}else if(Asyncify.state===Asyncify.State.Rewinding){Asyncify.state=Asyncify.State.Normal;runAndAbortIfError(_asyncify_stop_rewind);_free(Asyncify.currData);Asyncify.currData=null;Asyncify.sleepCallbacks.forEach(callUserCallback)}else{abort(`invalid state: ${Asyncify.state}`)}return Asyncify.handleSleepReturnValue}};
"""

NODE_DRIVER = """\
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");

const code = fs.readFileSync(process.argv[2], "utf8");
const ctx = {
  console,
  Promise,
  Error,
  Int8Array,
  Uint8Array,
  Uint32Array,
  setTimeout,
};
vm.createContext(ctx);
vm.runInContext(code, ctx);

const { Module, Asyncify, MainLoop, HEAPU8, HEAPU32, doReadv } = ctx;

assert.strictEqual(Module.retromContentIOAsyncify(), Asyncify);
assert.strictEqual(typeof Module.retromWhenAsyncifyDone, "function");

const fileBytes = new Uint8Array(512);
for (let i = 0; i < fileBytes.length; i++) fileBytes[i] = (i * 37 + 11) & 0xff;

function makeStream(cachedPredicate, failAtPos = -1) {
  const pending = [];
  const stream = {
    position: 0,
    node: { mode: 32768 },
    stream_ops: {
      read(_stream, buffer, offset, length, position) {
        const count = Math.min(length, Math.max(0, fileBytes.length - position));
        if (count === 0) return 0;
        if (Asyncify.state === Asyncify.State.Rewinding) {
          return Asyncify.handleSleep(() => {});
        }
        if (cachedPredicate(position, count)) {
          buffer.set(fileBytes.subarray(position, position + count), offset);
          return count;
        }
        return Asyncify.handleSleep(wake => {
          pending.push(() => {
            if (position === failAtPos) {
              wake(-1);
              return;
            }
            buffer.set(fileBytes.subarray(position, position + count), offset);
            wake(count);
          });
        });
      },
    },
  };
  return { stream, pending };
}

function writeIovecs(base, specs) {
  for (let i = 0; i < specs.length; i++) {
    HEAPU32[(base + i * 8) >> 2] = specs[i].ptr;
    HEAPU32[(base + i * 8 + 4) >> 2] = specs[i].len;
  }
}

function runFdRead(stream, pending, iovBase, specs, offset) {
  writeIovecs(iovBase, specs);
  let finalRet = null;
  const invoke = () => {
    const r = doReadv(stream, iovBase, specs.length, offset);
    if (Asyncify.state === Asyncify.State.Unwinding) {
      Asyncify.state = Asyncify.State.Normal;
      return undefined;
    }
    finalRet = r;
    return r;
  };
  Module._onRewind = invoke;
  invoke();
  let steps = 0;
  while (pending.length > 0) {
    steps++;
    assert(steps < 16, "too many unwind steps");
    const next = pending.shift();
    next();
  }
  assert.strictEqual(Asyncify.currData, null);
  return { ret: finalRet, unwinds: steps };
}

(async () => {
  await Module.retromWhenAsyncifyDone();

  // Case 1: consecutive async reads without seeking must not corrupt stream.position.
  {
    const { stream, pending } = makeStream(() => false);
    const r1 = runFdRead(stream, pending, 64, [{ ptr: 256, len: 32 }]);
    assert.strictEqual(r1.ret, 32);
    assert.strictEqual(r1.unwinds, 1);
    assert.strictEqual(stream.position, 32);
    assert.deepStrictEqual(HEAPU8.slice(256, 288), fileBytes.slice(0, 32));

    const r2 = runFdRead(stream, pending, 64, [{ ptr: 320, len: 48 }]);
    assert.strictEqual(r2.ret, 48);
    assert.strictEqual(r2.unwinds, 1);
    assert.strictEqual(stream.position, 80);
    assert.deepStrictEqual(HEAPU8.slice(320, 368), fileBytes.slice(32, 80));
  }

  // Case 2: iovcnt=2 where iov[0] hits sync cache and iov[1] misses async.
  {
    const { stream, pending } = makeStream(pos => pos < 40);
    const r = runFdRead(stream, pending, 64, [
      { ptr: 512, len: 40 },
      { ptr: 600, len: 64 },
    ]);
    assert.strictEqual(r.ret, 104);
    assert.strictEqual(r.unwinds, 1);
    assert.strictEqual(stream.position, 104);
    assert.deepStrictEqual(HEAPU8.slice(512, 552), fileBytes.slice(0, 40));
    assert.deepStrictEqual(HEAPU8.slice(600, 664), fileBytes.slice(40, 104));
  }

  // Case 3: iovcnt=2 where BOTH iovecs miss asynchronously.
  {
    const { stream, pending } = makeStream(() => false);
    const r = runFdRead(stream, pending, 64, [
      { ptr: 800, len: 25 },
      { ptr: 900, len: 75 },
    ]);
    assert.strictEqual(r.ret, 100);
    assert.strictEqual(r.unwinds, 2);
    assert.strictEqual(stream.position, 100);
    assert.deepStrictEqual(HEAPU8.slice(800, 825), fileBytes.slice(0, 25));
    assert.deepStrictEqual(HEAPU8.slice(900, 975), fileBytes.slice(25, 100));
  }

  // Case 4: partial EOF on iov[1] after async miss.
  {
    const { stream, pending } = makeStream(pos => pos < 490);
    stream.position = 480;
    const r = runFdRead(stream, pending, 64, [
      { ptr: 1024, len: 10 },
      { ptr: 1100, len: 64 },
    ]);
    assert.strictEqual(r.ret, 32);
    assert.strictEqual(r.unwinds, 1);
    assert.strictEqual(stream.position, 512);
    assert.deepStrictEqual(HEAPU8.slice(1024, 1034), fileBytes.slice(480, 490));
    assert.deepStrictEqual(HEAPU8.slice(1100, 1122), fileBytes.slice(490, 512));
  }

  // Case 5: positional read (offset defined) with iov[0] sync + iov[1] async.
  {
    const { stream, pending } = makeStream(pos => pos < 120);
    stream.position = 7;
    const r = runFdRead(stream, pending, 64, [
      { ptr: 1200, len: 20 },
      { ptr: 1300, len: 30 },
    ], 100);
    assert.strictEqual(r.ret, 50);
    assert.strictEqual(r.unwinds, 1);
    assert.strictEqual(stream.position, 7);
    assert.deepStrictEqual(HEAPU8.slice(1200, 1220), fileBytes.slice(100, 120));
    assert.deepStrictEqual(HEAPU8.slice(1300, 1330), fileBytes.slice(120, 150));
  }

  // Case 6: async error on iov[1] returns -1 without corrupting stream.position.
  {
    const { stream, pending } = makeStream(pos => pos < 20, 20);
    const r = runFdRead(stream, pending, 64, [
      { ptr: 1400, len: 20 },
      { ptr: 1500, len: 30 },
    ]);
    assert.strictEqual(r.ret, -1);
    assert.strictEqual(stream.position, 20);
  }

  // Case 7: MainLoop.resume() suppressed while retromContentIOStartupPending is set.
  {
    MainLoop.resumed = 0;
    Module.retromContentIOStartupPending = true;
    const { stream, pending } = makeStream(() => false);
    const r1 = runFdRead(stream, pending, 64, [{ ptr: 1600, len: 16 }]);
    assert.strictEqual(r1.ret, 16);
    assert.strictEqual(MainLoop.resumed, 0);

    Module.retromContentIOStartupPending = false;
    const r2 = runFdRead(stream, pending, 64, [{ ptr: 1632, len: 16 }]);
    assert.strictEqual(r2.ret, 16);
    assert.strictEqual(MainLoop.resumed, 1);
  }

  // Case 8: retromWhenAsyncifyDone waits until rewind finishes.
  {
    const { stream, pending } = makeStream(() => false);
    writeIovecs(64, [{ ptr: 1700, len: 16 }]);
    let doneResolved = false;
    const invoke = () => {
      const r = doReadv(stream, 64, 1);
      if (Asyncify.state === Asyncify.State.Unwinding) {
        Asyncify.state = Asyncify.State.Normal;
        return undefined;
      }
      return r;
    };
    Module._onRewind = invoke;
    invoke();
    const waitPromise = Module.retromWhenAsyncifyDone().then(() => { doneResolved = true; });
    await Promise.resolve();
    assert.strictEqual(doneResolved, false);
    pending.shift()();
    await waitPromise;
    assert.strictEqual(doneResolved, true);
  }

  console.log("expose-content-io-asyncify runtime tests: PASS");
})().catch(err => {
  console.error(err);
  process.exit(1);
});
"""


def run_negative_case(tmp: Path, name: str, content: str, expected: str) -> None:
    target = tmp / f"{name}.js"
    target.write_text(content)
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), str(target)],
        capture_output=True,
        text=True,
    )
    if proc.returncode == 0 or expected not in proc.stderr:
        raise SystemExit(
            f"Negative case {name} failed: rc={proc.returncode} stderr={proc.stderr!r}"
        )


def verify_posixfile_emscripten_read() -> None:
    source = (REPO / "src/osd/modules/file/posixfile.cpp").read_text()
    match = re.search(
        r"virtual std::error_condition read\([^)]*\)[^{]*\{(.*?)\n\t\}",
        source,
        re.S,
    )
    if not match:
        raise SystemExit("posix_osd_file::read not found in posixfile.cpp")
    body = match.group(1)
    if re.search(r"#if[^\n]*defined\(__EMSCRIPTEN__\)[^\n]*\n[^\n]*::pread\(", body):
        raise SystemExit("posix_osd_file::read must not use pread under __EMSCRIPTEN__")
    if not re.search(
        r"#elif[^\n]*defined\(__EMSCRIPTEN__\)[^\n]*\n(?:\s*//[^\n]*\n)*\s*if\s*\(lseek\(m_fd,",
        body,
    ):
        raise SystemExit("posix_osd_file::read must route __EMSCRIPTEN__ through lseek + read")
    print("posixfile.cpp Emscripten lseek+read check: PASS")


def parse_wasm_imports(wasm_path: Path) -> set[tuple[str, str]]:
    data = wasm_path.read_bytes()
    if data[:8] != b"\0asm\x01\0\0\0":
        raise SystemExit("Invalid WASM header")

    def read_leb(off: int) -> tuple[int, int]:
        val = shift = 0
        while True:
            byte = data[off]
            off += 1
            val |= (byte & 0x7F) << shift
            if not (byte & 0x80):
                return val, off
            shift += 7

    imports: set[tuple[str, str]] = set()
    off = 8
    while off < len(data):
        sec = data[off]
        off += 1
        sz, off = read_leb(off)
        end = off + sz
        if sec == 2:
            count, pos = read_leb(off)
            for _ in range(count):
                mlen, pos = read_leb(pos)
                mod = data[pos : pos + mlen].decode("utf-8", "replace")
                pos += mlen
                nlen, pos = read_leb(pos)
                name = data[pos : pos + nlen].decode("utf-8", "replace")
                pos += nlen
                kind = data[pos]
                pos += 1
                if kind == 0:
                    _, pos = read_leb(pos)
                elif kind == 1:
                    pos += 1
                    flags = data[pos]
                    pos += 1
                    _, pos = read_leb(pos)
                    if flags & 1:
                        _, pos = read_leb(pos)
                elif kind == 2:
                    flags = data[pos]
                    pos += 1
                    _, pos = read_leb(pos)
                    if flags & 1:
                        _, pos = read_leb(pos)
                elif kind == 3:
                    pos += 2
                elif kind == 4:
                    pos += 1
                    _, pos = read_leb(pos)
                imports.add((mod, name))
        off = end
    return imports


def verify_built_js(path: Path) -> str:
    payload = path.read_bytes()
    required = [
        b'Module["retromContentIOAsyncify"]=()=>Asyncify;',
        b'Module["retromWhenAsyncifyDone"]=()=>Asyncify.currData?Asyncify.whenDone():Promise.resolve();',
        b"StackSize:65536,",
        b'if(typeof MainLoop!="undefined"&&MainLoop.func&&!Module.retromContentIOStartupPending){MainLoop.resume()}',
        b"var retromReadvState=null;",
        b"if(Asyncify.state===Asyncify.State.Unwinding){",
        b'Module["HEAPU8"]=HEAPU8=',
    ]
    for marker in required:
        if marker not in payload:
            raise SystemExit(f"Built JS missing marker: {marker!r}")
    if b"importPattern=/^(fd_read|" not in payload and b"|fd_read|" not in payload:
        raise SystemExit("Built JS missing fd_read in Asyncify importPattern")
    text = payload.decode("utf-8", "replace")
    m_read = re.search(r"([A-Za-z0-9_$]+):_fd_read\b", text)
    if not m_read:
        raise SystemExit("Built JS wasmImports missing _fd_read binding")
    if re.search(r"[A-Za-z0-9_$]+:_fd_pread\b", text):
        raise SystemExit("Built JS wasmImports must not bind _fd_pread")
    print(f"Built JS Asyncify contract ({path.name}): PASS (fd_read import key={m_read.group(1)})")
    return m_read.group(1)


def verify_built_wasm(path: Path, fd_read_key: str) -> None:
    imports = parse_wasm_imports(path)
    matched = [imp for imp in imports if imp[1] == fd_read_key]
    if not matched:
        raise SystemExit(f"Built WASM missing fd_read import key {fd_read_key!r}")
    if ("wasi_snapshot_preview1", "fd_pread") in imports:
        raise SystemExit("Built WASM must not import wasi_snapshot_preview1.fd_pread")
    print(f"Built WASM fd_read import check ({path.name}): PASS ({matched[0][0]}.{matched[0][1]}, fd_pread=False)")


def verify_top_level_audio_flush() -> None:
    retro_sound = (REPO / "src/osd/modules/sound/retro_sound.cpp").read_text(encoding="utf-8")
    m_update = re.search(
        r"virtual void update_audio_stream\([^)]*\)\s*\{(.*?)\}",
        retro_sound,
        re.S,
    )
    if not m_update or "audio_batch_cb(" in m_update.group(1) or "retrom_queue_audio(" not in m_update.group(1):
        raise SystemExit("sound_retro::update_audio_stream must queue audio via retrom_queue_audio")
    libretro_cpp = (REPO / "src/osd/libretro/libretro-internal/libretro.cpp").read_text(encoding="utf-8")
    m_run = re.search(r"void retro_run\s*\(void\)\s*\{(.*?)\n\}", libretro_cpp, re.S)
    if not m_run or "retrom_flush_audio();" not in m_run.group(1):
        raise SystemExit("retro_run must flush buffered audio via retrom_flush_audio")
    print("same_cdi top-level retro_run audio flush check: PASS")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--built-js", type=Path)
    parser.add_argument("--built-wasm", type=Path)
    args = parser.parse_args()

    verify_posixfile_emscripten_read()
    verify_top_level_audio_flush()

    with tempfile.TemporaryDirectory() as raw_tmp:
        tmp = Path(raw_tmp)
        target = tmp / "same_cdi_libretro.js"
        target.write_text(FIXTURE_JS)
        subprocess.run([sys.executable, str(SCRIPT), str(target)], check=True)
        # Fixture JS does not emit updateMemoryViews' Module["HEAPU8"]=HEAPU8=, so test markers directly
        patched = target.read_bytes()
        for marker in (
            b'Module["retromContentIOAsyncify"]=()=>Asyncify;',
            b'Module["retromWhenAsyncifyDone"]=()=>Asyncify.currData?Asyncify.whenDone():Promise.resolve();',
            b"StackSize:65536,",
            b"var retromReadvState=null;",
        ):
            if marker not in patched:
                raise SystemExit(f"Patched fixture missing marker: {marker!r}")

        run_negative_case(tmp, "double", target.read_text(), "EMULATORJS_RUNTIME_ASYNCIFY_INVALID")
        run_negative_case(
            tmp,
            "small-stack",
            FIXTURE_JS.replace("StackSize:65536,", "StackSize:8192,"),
            "EMULATORJS_RUNTIME_ASYNCIFY_STACK_SIZE_INVALID",
        )
        run_negative_case(
            tmp,
            "missing-fd-read",
            FIXTURE_JS.replace("fd_read|", ""),
            "EMULATORJS_RUNTIME_ASYNCIFY_FD_READ_MISSING",
        )

        node = os.environ.get("RETROM_NODE") or shutil.which("node")
        if not node:
            raise SystemExit("node is required to execute doReadv Asyncify tests")
        driver = tmp / "driver.js"
        driver.write_text(NODE_DRIVER)
        subprocess.run([node, str(driver), str(target)], check=True)

    fd_read_key = "fd_read"
    if args.built_js:
        fd_read_key = verify_built_js(args.built_js)
    if args.built_wasm:
        verify_built_wasm(args.built_wasm, fd_read_key)


if __name__ == "__main__":
    main()
