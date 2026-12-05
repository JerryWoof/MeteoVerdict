"""The live loop script must not hang when one round's update hangs."""

import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "radar_live_loop.sh"


@pytest.mark.skipif(shutil.which("timeout") is None, reason="needs coreutils timeout")
def test_hung_round_is_killed(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    # `uv run … mvd radar-live` hangs; git and gh succeed without doing anything
    (bin_dir / "uv").write_text("#!/usr/bin/env bash\nsleep 60\n")
    (bin_dir / "git").write_text("#!/usr/bin/env bash\nexit 0\n")
    (bin_dir / "gh").write_text("#!/usr/bin/env bash\nexit 0\n")
    for f in bin_dir.iterdir():
        f.chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "GH_TOKEN": "x",
        "GITHUB_REPOSITORY": "o/r",
        "LOOP_MINUTES": "0",  # one round, then stop
        "HANDOVER": "0",
        "ROUND_TIMEOUT": "1",
    }
    t0 = time.monotonic()
    out = subprocess.run(
        ["bash", str(SCRIPT)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert time.monotonic() - t0 < 20
    assert "round 1: update failed" in out.stdout
    assert "live loop done after 1 rounds" in out.stdout
