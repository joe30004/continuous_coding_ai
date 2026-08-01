import subprocess
import sys
import time

if "--version" in sys.argv:
    print("phase0-fixture 1.0", flush=True)
    raise SystemExit(0)

if "--child" in sys.argv:
    print("child holding inherited pipes", flush=True)
    time.sleep(60)
    raise SystemExit(0)

subprocess.Popen(
    [sys.executable, __file__, "--child"],
    stdin=subprocess.DEVNULL,
    stdout=sys.stdout,
    stderr=sys.stderr,
)
print("wrapper blocking after child start", flush=True)
time.sleep(60)
