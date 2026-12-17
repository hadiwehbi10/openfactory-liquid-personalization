"""Prepare an Arduino IDE sketch for scope verification without contacting the lab."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IN1_PORT, IN2_PORT = 4, 3  # Physical terminals reported for this lab, not Arduino pin numbers.
PERIOD_US = 2040  # Classic 16 MHz Nano D9/D10 timing assumption, 510 counts at /64.


def prepare(root=ROOT):
    source = root / "firmware" / "OPCUA_Bidirectional_Test"
    destination = root / "build" / "ConveyorScope"
    main = (source / "OPCUA_Bidirectional_Test.ino").read_bytes()
    if main.count(b'#include "BenchPwmIO.h"') != 1 or b"scope_pwm::tick(millis())" not in main:
        raise ValueError("Expected the guarded version of the diagnostic sketch")
    if {IN1_PORT, IN2_PORT} != {3, 4}:
        raise ValueError("The bench firmware requires P3 and P4")
    header = f"""// Scope only. Keep driver, motor and stopper isolated.
// P{IN1_PORT} goes to IN1, P{IN2_PORT} goes to IN2. Belt direction is unverified.
// P{IN1_PORT} is the isolated test output. P{IN2_PORT} is held LOW.
#define BENCH_PWM_PORT {IN1_PORT}
#define BENCH_PWM_PERIOD_US {PERIOD_US}UL
"""
    files = {"ConveyorScope.ino": header.encode() + main}
    for name in ("BenchPwm.h", "BenchPwmIO.h"):
        files[name] = (source / name).read_bytes()

    destination.mkdir(parents=True, exist_ok=True)
    # Arduino also compiles other source tabs in this folder.
    for path in destination.iterdir():
        if path.is_symlink() or path.name not in files or path.read_bytes() != files[path.name]:
            raise FileExistsError(f"Review existing file before preparing a fresh sketch: {path}")
    for name, data in files.items():
        path = destination / name
        if not path.exists():
            with path.open("xb") as target:
                target.write(data)
    return destination / "ConveyorScope.ino"


if __name__ == "__main__":
    print("Arduino IDE sketch:", prepare())
    print(f"Scope only: P{IN1_PORT} (IN1) test output, P{IN2_PORT} (IN2) LOW")
    print(f"Period: {PERIOD_US} us ({1_000_000 / PERIOD_US:.2f} Hz)")
    print("Files prepared only. Use Arduino IDE Verify. No upload or device access.")
