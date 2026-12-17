from pathlib import Path
from shutil import copytree

import pytest

from scripts.prepare_pwm_scope import prepare


def test_prepare_scope_keeps_diagnostic_sketch(tmp_path):
    name = Path("firmware/OPCUA_Bidirectional_Test")
    folder = copytree(Path(__file__).resolve().parents[1] / name, tmp_path / name)
    original = (folder / "OPCUA_Bidirectional_Test.ino").read_bytes()
    sketch = prepare(tmp_path)
    assert sketch == tmp_path / "build/ConveyorScope/ConveyorScope.ino"
    assert sketch.read_bytes().endswith(original)
    assert b"#define BENCH_PWM_PORT 4\n" in sketch.read_bytes()
    assert b"#define BENCH_PWM_PERIOD_US 2040UL\n" in sketch.read_bytes()
    assert b"P3 is held LOW" in sketch.read_bytes()
    for header in ("BenchPwm.h", "BenchPwmIO.h"):
        assert (folder / header).read_bytes() == (sketch.parent / header).read_bytes()
    assert prepare(tmp_path) == sketch
    assert (folder / "OPCUA_Bidirectional_Test.ino").read_bytes() == original
    sketch.write_text("// user's own version")
    with pytest.raises(FileExistsError):
        prepare(tmp_path)
    assert sketch.read_text() == "// user's own version"
