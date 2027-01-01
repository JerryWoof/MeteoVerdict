"""radar_revive.sh starts the live loop only when radar-live is really old."""

import os
import subprocess
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "radar_revive.sh"


@pytest.mark.parametrize(
    ("answer", "code", "started"),
    [
        (lambda: str(int(time.time()) - 6 * 60), 0, False),  # a running loop
        (lambda: str(int(time.time()) - 120 * 60), 0, True),  # a dead one
        (lambda: "", 1, False),  # the API failed: unknown, not stale
        (lambda: '{"message": "Bad gateway"}', 1, False),
    ],
)
def test_starts_only_a_dead_loop(tmp_path: Path, answer, code: int, started: bool) -> None:
    (tmp_path / "answer").write_text(answer())
    gh = tmp_path / "gh"
    gh.write_text(
        "#!/usr/bin/env bash\n"
        f'if [ "$1" = api ]; then cat "{tmp_path}/answer"; exit {code}; fi\n'
        f'echo "$*" >> "{tmp_path}/calls"\n'
    )
    gh.chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
        "GITHUB_REPOSITORY": "o/r",
    }
    out = subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    calls = tmp_path / "calls"
    assert calls.exists() is started
    if started:
        assert calls.read_text().strip() == (
            "workflow run radar.yml --repo o/r --ref main -f live=true"
        )
