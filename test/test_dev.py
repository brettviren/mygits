"""Tests of 'mygits dev'."""

from __future__ import annotations

import shutil
import subprocess

import pytest

from mygits import dev

from conftest import git


@pytest.fixture
def home(sandbox, monkeypatch):
    """A $HOME beside the sandbox's repos, with ~/.config/tool."""
    h = sandbox / "home"
    (h / ".config" / "tool").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(h))
    return h


def writable(directory):
    """What bwrap-cwd would get from the directory's file."""
    script = 'set -euo pipefail; BWRAP_RW=(); source "$1"; printf "%s\\n" "${BWRAP_RW[@]}"'
    return subprocess.run(["bash", "-c", script, "-", str(directory / ".bwrap-cwd")],
                          capture_output=True, text=True, check=True).stdout.split()


def contents(directory):
    return [(directory / n).read_text() for n in (".mrconfig", ".bwrap-cwd")]


@pytest.mark.parametrize("text, name, url", [
    ("tool", "tool", "git@github.com:me/tool.git"),
    ("tool.git", "tool", "git@github.com:me/tool.git"),
    ("alice/proj.js", "proj.js", "git@github.com:alice/proj.js.git"),
    ("https://gitlab.com/a/b/c.git", "c", None),
    ("git@example.org:a/b", "b", None),
    ("/srv/x.git", "x", None),
])
def test_specs(text, name, url):
    assert dev.parse_spec(text, lambda: "me") == dev.Spec(name, url or text)


@pytest.mark.parametrize("text", ["", "a/b/c", "a b", "..", "a/..", "a/.git", "https://x.org/", "x:a\nb",
                                  "https://x.org/a/$(b)"])
def test_bad_specs(text):
    with pytest.raises(ValueError):
        dev.parse_spec(text, lambda: "me")


def test_unknown_account():
    assert dev.parse_spec("a/b", lambda: None).name == "b"
    with pytest.raises(ValueError, match="account"):
        dev.parse_spec("b", lambda: None)


def test_init_here_without_repos(mg, home, monkeypatch):
    d = home / "ws"
    d.mkdir()
    monkeypatch.chdir(d)
    mg("dev", "init")
    before = contents(d)
    assert mg("dev", "init").output == ""
    assert contents(d) == before
    assert not (home / ".mrtrust").exists()


def test_init_adds_repos_once(mg, sandbox, home):
    d = home / "new" / "ws"
    out = mg("dev", "init", "-d", d, "./me/tool.git").output
    assert "tool: cloned" in out
    assert writable(d) == [f"{d}/tool", f"{home}/.config/tool"]

    (d / "tool" / "t.txt").write_text("mine")
    before = contents(d)
    out = mg("dev", "init", "-d", d, "./me/tool.git", "me/tool", ok=False).output
    assert "would also be cloned" in out        # one local, one on GitHub
    assert mg("dev", "init", "-d", d, "./me/tool.git").output == "ok    tool: already there\n"
    assert contents(d) == before and (d / "tool" / "t.txt").read_text() == "mine"

    mg("dev", "init", "-d", d, "./me/tool.git", "./alice/proj.git")
    after = contents(d)
    assert all(a.startswith(b) and a != b for a, b in zip(after, before))
    assert after[0].count("[proj]") == after[0].count("[tool]") == 1
    assert writable(d) == [f"{d}/tool", f"{home}/.config/tool", f"{d}/proj"]


def test_keeps_what_others_wrote(mg, sandbox, home):
    """As 'mr register' (an absolute path) and 'per dev' (a comment) do, without a last newline."""
    d = home / "ws"
    d.mkdir()
    link = home / "link"
    link.symlink_to(d)
    (d / ".mrconfig").write_text(f"[{link}/tool]\ncheckout = git clone mine tool")
    per = "if [[ -d ~/.config/tool ]]; then BWRAP_RW+=( ~/.config/tool ); fi  # per dev"
    (d / ".bwrap-cwd").write_text(per)
    mg("dev", "init", "-d", d, "./me/tool.git", "./me/proj.git")
    mr, bw = contents(d)
    assert mr == (f"[{link}/tool]\ncheckout = git clone mine tool\n"
                  f"\n[proj]\ncheckout = git clone '{sandbox}/me/proj.git' 'proj'\n")
    assert bw.startswith(per + "\n") and bw.count("then BWRAP_RW+=( ~/.config/tool )") == 1


def test_failures_leave_the_rest(mg, sandbox, home):
    d = home / "ws"
    mg("dev", "init", "-d", d, "./alice/proj.git")
    res = mg("dev", "init", "-d", d, "./me/proj.git", "./no/such.git", "./me/tool.git", ok=False)
    assert res.exit_code == 1
    assert "none of its remotes" in res.output and "FAIL  such" in res.output
    mr, bw = contents(d)
    assert "[tool]" in mr and "such" not in mr + bw and "me/proj" not in mr
    # A fork's remote will do.
    git("remote", "add", "fork", sandbox / "me" / "proj.git", cwd=d / "proj")
    mg("dev", "init", "-d", d, "./me/proj.git")

    assert mg("dev", "init", "-d", home / "none", "a b", ok=False).exit_code == 1
    assert not (home / "none").exists()


@pytest.mark.parametrize("old", [None, "~/other/.mrconfig"])
def test_trusts_outside_home(mg, sandbox, home, old):
    (sandbox / "disk").mkdir()
    (home / "dev").symlink_to(sandbox / "disk")
    trust = home / ".mrtrust"
    if old:
        trust.write_text(old)
    d = home / "dev" / "ws"
    mg("dev", "init", "-d", d)
    want = (old + "\n" if old else "") + f"{sandbox}/disk/ws/.mrconfig\n"
    assert trust.read_text() == want
    mg("dev", "init", "-d", d)
    assert trust.read_text() == want

    trust.write_text("~/dev/ws/.mrconfig\n")        # the same, by its link
    mg("dev", "init", "-d", d)
    assert trust.read_text() == "~/dev/ws/.mrconfig\n"


def test_trust_not_writable(mg, sandbox, home):
    (home / ".mrtrust").symlink_to(home / "no" / "dir")
    res = mg("dev", "init", "-d", sandbox / "ws", ok=False)
    assert res.exit_code == 1 and f"yourself: {sandbox}/ws/.mrconfig" in res.output


@pytest.mark.skipif(not shutil.which("mr"), reason="needs mr")
@pytest.mark.parametrize("where", ["home/ws", "ws"])
def test_mr_reads_it(mg, sandbox, home, where):
    d = sandbox / where
    mg("dev", "init", "-d", d, "./me/tool.git")
    shutil.rmtree(d / "tool")
    cp = subprocess.run(["mr", "checkout"], cwd=d, capture_output=True, text=True)
    assert cp.returncode == 0 and (d / "tool" / ".git").exists(), cp.stdout + cp.stderr
