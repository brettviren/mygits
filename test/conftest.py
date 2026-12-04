"""Fixtures: a sandbox of upstream, fork and working repos on local paths."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
from click.testing import CliRunner

from mygits.cli import cli

ENV = {
    "GIT_AUTHOR_NAME": "Me", "GIT_AUTHOR_EMAIL": "me@example.org",
    "GIT_COMMITTER_NAME": "Me", "GIT_COMMITTER_EMAIL": "me@example.org",
    "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1",
    "MYGITS_USER": "me",
}


@pytest.fixture(autouse=True)
def git_env(monkeypatch, tmp_path):
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.delenv("MYGITS_CONFIG", raising=False)


def git(*args, cwd):
    return subprocess.run(["git", *map(str, args)], cwd=cwd, check=True,
                          capture_output=True, text=True).stdout.strip()


def commit(repo: Path, fname: str, text: str, msg: str | None = None) -> str:
    (repo / fname).write_text(text)
    git("add", fname, cwd=repo)
    git("commit", "-q", "-m", msg or f"edit {fname}", cwd=repo)
    return git("rev-parse", "HEAD", cwd=repo)


def bare_with_main(path: Path, files: dict) -> Path:
    """A bare repo at *path* whose main branch holds *files*."""
    seed = path.with_suffix(".seed")
    git("init", "-q", "-b", "main", seed, cwd=path.parent.parent)
    for f, t in files.items():
        commit(seed, f, t, f"add {f}")
    git("clone", "-q", "--bare", seed, path, cwd=seed.parent)
    return path


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    """
    tmp/
      alice/proj.git   upstream of proj (someone else's)
      me/proj.git      my fork of proj
      me/tool.git      upstream of tool (mine)
      work/proj        clone: origin=alice, fork=me
      work/tool        clone: origin=me
      mygits.toml      scan source of work/
    """
    for d in ("alice", "me", "work"):
        (tmp_path / d).mkdir()
    up = bare_with_main(tmp_path / "alice" / "proj.git", {"a.txt": "a\n", "b.txt": "b\n"})
    git("clone", "-q", "--bare", up, tmp_path / "me" / "proj.git", cwd=tmp_path)
    tool = bare_with_main(tmp_path / "me" / "tool.git", {"t.txt": "t\n"})
    work = tmp_path / "work"
    git("clone", "-q", up, work / "proj", cwd=tmp_path)
    git("remote", "add", "fork", tmp_path / "me" / "proj.git", cwd=work / "proj")
    git("fetch", "-q", "fork", cwd=work / "proj")
    git("clone", "-q", tool, work / "tool", cwd=tmp_path)
    for r in ("proj", "tool"):
        git("config", "user.email", "me@example.org", cwd=work / r)
    (tmp_path / "mygits.toml").write_text(
        f'[[sources]]\ntype = "scan"\npath = "{work}"\n')
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.fixture
def mg():
    runner = CliRunner()

    def call(*args, ok=True, input=None):
        res = runner.invoke(cli, [str(a) for a in args], input=input, catch_exceptions=False)
        if ok:
            assert res.exit_code == 0, res.output
        return res
    return call
