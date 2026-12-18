import os
from pathlib import Path

import pytest

DATA = Path(__file__).resolve().parent.parent / "data"


def data_file(name: str) -> Path:
    return DATA / name


requires_data = pytest.mark.skipif(
    not (DATA / "reports-week1.txt").exists(),
    reason="sample data not present in data/ (see README)",
)


def report(rid="r_1", time="2026-11-02T09:23:00Z", release="4.1.0", user="u_1", device="Pixel 8",
           crashed="yes", trace=None, extra="") -> str:
    """Build one report block in the assignment's format. Pass None to omit a field."""
    trace = trace if trace is not None else (
        "java.lang.IllegalArgumentException: Cannot round NaN value.\n"
        "    at kotlin.math.MathKt__MathJVMKt.roundToInt(MathJVM.kt:1166)\n"
        "    at com.example.app.insights.MoodChart.drawAverage(MoodChart.kt:102)\n"
        "    at com.example.app.insights.MoodChart.onDraw(MoodChart.kt:61)\n"
        "    at android.os.Looper.loop(Looper.java:289)\n")
    out = [f"=== report {rid} ==="]
    for key, value in (("time", time), ("release", release), ("user", user), ("device", device), ("crashed", crashed)):
        if value is not None:
            out.append(f"{key}: {value}")
    if extra:
        out.append(extra)
    return "\n".join(out) + "\n\n" + trace + "\n"


@pytest.fixture
def tmp_file(tmp_path):
    def write(content, name="f.txt"):
        p = tmp_path / name
        if isinstance(content, bytes):
            p.write_bytes(content)
        else:
            p.write_text(content, encoding="utf-8", newline="")
        return str(p)
    return write
