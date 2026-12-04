"""Run the shell blocks of the how-to guides in a fresh sandbox each."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import ENV

HOWTOS = Path(__file__).resolve().parents[1] / "docs" / "howtos"
BLOCK = re.compile(r"^```sh\n(.*?)^```$", re.S | re.M)


def blocks(p: Path) -> str:
    return "\n".join(BLOCK.findall(p.read_text()))


SETUP = blocks(HOWTOS / "try-mygits-in-a-sandbox.md")
GUIDES = sorted(p for p in HOWTOS.glob("*.md") if "<!-- sandbox -->" in p.read_text())


@pytest.mark.parametrize("guide", GUIDES, ids=lambda p: p.stem)
def test_guide_runs(guide, tmp_path):
    script = "set -e\n" + SETUP + "\n" + blocks(guide)
    env = dict(os.environ, **ENV, MG_SANDBOX=str(tmp_path / "sb"),
               XDG_CACHE_HOME=str(tmp_path / "cache"),
               PATH=f"{Path(sys.executable).parent}:{os.environ['PATH']}")
    env.pop("MYGITS_CONFIG", None)
    cp = subprocess.run(["bash", "-c", script], cwd=tmp_path, env=env,
                        capture_output=True, text=True)
    assert cp.returncode == 0, cp.stdout + cp.stderr


def test_index_lists_every_guide():
    index = (HOWTOS / "index.md").read_text()
    for p in HOWTOS.glob("*.md"):
        if p.name != "index.md":
            assert f"({p.name})" in index, p.name
