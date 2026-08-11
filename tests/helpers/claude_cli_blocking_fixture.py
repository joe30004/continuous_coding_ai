import argparse
import os
import signal
import subprocess
import sys
import time

parser = argparse.ArgumentParser(add_help=False)
parser.add_argument("--version", action="store_true")
parser.add_argument("--child", action="store_true")
parser.add_argument("--mode", default="blocking-child")
args, _ = parser.parse_known_args()

if args.version:
    print("phase1-fixture 1.0", flush=True)
    raise SystemExit(0)

if args.child:
    print(f"child_pid={os.getpid()}", flush=True)
    time.sleep(60)
    raise SystemExit(0)

if args.mode == "success":
    prompt = sys.stdin.read()
    print(f"prompt={prompt}", flush=True)
    print("diagnostic stderr", file=sys.stderr, flush=True)
    raise SystemExit(0)

if args.mode == "nonzero":
    print("fixture failed", file=sys.stderr, flush=True)
    raise SystemExit(7)

if args.mode == "large-output":
    sys.stdin.read()
    print("x" * 200_000, flush=True)
    print("y" * 200_000, file=sys.stderr, flush=True)
    raise SystemExit(0)

if args.mode == "partial-output":
    print("prefix-" + ("x" * 5000), flush=True)
    print("token=secret", file=sys.stderr, flush=True)
    time.sleep(60)
    raise SystemExit(0)

if args.mode == "no-stdin-read":
    print("stdin-unread", flush=True)
    time.sleep(60)
    raise SystemExit(0)

if args.mode == "ignore-terminate" and os.name != "nt":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)

subprocess.Popen(
    [sys.executable, __file__, "--child"],
    stdin=subprocess.DEVNULL,
    stdout=sys.stdout,
    stderr=sys.stderr,
)
print(f"wrapper_pid={os.getpid()}", flush=True)
time.sleep(60)
