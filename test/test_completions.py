"""Tests of the shell completion command."""

from __future__ import annotations

import os
import subprocess
import sys

from click.testing import CliRunner

from mygits.cli import cli


def test_completions_command(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "conf"))
    # A broken config must not stop completions from being generated.
    bad = tmp_path / "bad.toml"
    bad.write_text("not [valid toml")
    run = CliRunner().invoke

    res = run(cli, ["--config", str(bad), "completions", "-s", "bash"])
    assert res.exit_code == 0, res.output
    assert "_MYGITS_COMPLETE=bash_complete" in res.output

    # Without arguments it is for the current shell, not the help.
    monkeypatch.setattr("mygits.completions.current_shell", lambda: "fish")
    assert "fish_complete" in run(cli, ["completions"]).output

    out = tmp_path / "x" / "_mygits"
    assert run(cli, ["completions", "-s", "zsh", "-o", str(out)]).exit_code == 0
    assert out.read_text().startswith("#compdef mygits")
    res = run(cli, ["completions", "-s", "zsh", "-o", str(out)])
    assert res.exit_code != 0 and "--force" in res.output
    assert run(cli, ["completions", "-s", "zsh", "-o", str(out), "-f"]).exit_code == 0

    res = run(cli, ["completions", "-s", "fish", "-i"])
    path = tmp_path / "conf" / "fish" / "completions" / "mygits.fish"
    assert res.exit_code == 0 and res.output.strip() == str(path)
    assert "fish_complete" in path.read_text()
    assert run(cli, ["completions", "-s", "fish", "-i"]).exit_code != 0

    res = run(cli, ["completions", "-s", "bash", "-i"])
    assert res.output.strip() == str(tmp_path / "data" / "bash-completion" / "completions" / "mygits")
    assert run(cli, ["completions", "-s", "zsh", "-i"]).exit_code != 0
    assert run(cli, ["completions", "-s", "bash", "-i", "-o", str(out)]).exit_code != 0


def complete(*words):
    """What the program's entry point answers to a shell completing the last of WORDS."""
    code = "import sys; sys.argv = ['mygits']; from mygits.cli import main; main()"
    env = dict(os.environ, _MYGITS_COMPLETE="bash_complete",
               COMP_WORDS=" ".join(("mygits",) + words), COMP_CWORD=str(len(words)))
    res = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    return res.stdout.splitlines()


def test_completion_works():
    assert complete("comp") == ["plain,completions"]
    # Nor does the help shown for missing arguments get in the way.
    assert "plain,list" in complete("repos", "l")
    assert "plain,--dry-run" in complete("land", "--d")
