import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SDK = Path(__file__).parents[2] / "sdk-ts"


def test_types_match_the_python_models():
    p = subprocess.run([sys.executable, str(SDK / "scripts" / "gen_types.py"), "--check"], capture_output=True, text=True)
    assert p.returncode == 0, p.stderr


@pytest.mark.skipif(not shutil.which("npm") or not (SDK / "node_modules").is_dir(), reason="run npm ci in sdk-ts")
def test_typescript_sdk_against_a_live_server(live):
    p = subprocess.run(["npm", "test", "--silent"], cwd=SDK, capture_output=True, text=True,
                       env={**os.environ, "HELIX_URL": live})
    assert p.returncode == 0, p.stdout + p.stderr
