# SPDX-FileCopyrightText: 2026 Brookhaven Science Associates, LLC.
# SPDX-License-Identifier: Apache-2.0

"""Directories of clones to develop in, shared with myrepos (``mr``) and ``bwrap-cwd``.

The files written here may hold what others wrote (you, ``mr register``, ``per dev``), so they
are only ever added to, and only with what they lack.
"""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass
from pathlib import Path

from . import git, sources

MRCONFIG = ".mrconfig"
BWRAP = ".bwrap-cwd"
HEADERS = {
    MRCONFIG: "# Repos for mr (myrepos); 'mygits dev init' adds to it.\n",
    BWRAP: "# Sourced by bwrap-cwd; 'mygits dev init' adds to it.\n",
}

_WORD = r"[A-Za-z0-9_.][A-Za-z0-9_.-]*"
_GITHUB = re.compile(rf"(?:(?P<owner>{_WORD})/)?(?P<name>{_WORD}?)(?:\.git)?")
# What mr allows in a .mrconfig that is not trusted.
_DIRNAME = re.compile(r"[A-Za-z0-9_.+][A-Za-z0-9_.+-]*")


@dataclass(frozen=True)
class Spec:
    """A repo to clone, and the name of the directory to clone it to."""
    name: str
    url: str


def parse_spec(text: str, user) -> Spec:
    """The repo TEXT names: NAME (of *user*, a function giving the GitHub account), OWNER/NAME
    on GitHub, or a git URL, which may be a local path if it starts with / . or ~."""
    if text.startswith(("/", "./", "../", "~")):
        url = str(Path(text).expanduser().resolve())
    elif ":" in text:
        url = text
    elif m := _GITHUB.fullmatch(text):
        owner = m["owner"] or user()
        if not owner:
            raise ValueError(f"{text}: your GitHub account is not known; log in with 'gh auth login', "
                             "set users in the config's [forge], or give OWNER/NAME")
        url = f"git@github.com:{owner}/{m['name']}.git"
    else:
        raise ValueError(f"{text}: not NAME, OWNER/NAME or a git URL")
    name = git.parse_url(url).name
    if not _DIRNAME.fullmatch(name) or name in (".", "..", ".git") or not url.isprintable():
        raise ValueError(f"{text}: can not name a directory after it")
    return Spec(name, url)


def parse_specs(texts, user) -> list[Spec]:
    """The distinct repos TEXTS name.  Two that need the same directory are an error."""
    specs: dict[str, Spec] = {}
    for text in texts:
        s = parse_spec(text, user)
        first = specs.setdefault(s.name, s)
        if not git.same_project(first.url, s.url):
            raise ValueError(f"{text}: {first.url} would also be cloned to '{s.name}'")
    return list(specs.values())


def clone(directory: Path, spec: Spec) -> bool:
    """Clone the repo unless its clone is there.  Returns whether it was cloned."""
    dest = directory / spec.name
    if not sources.is_repo_dir(dest):
        git.run("clone", "--", spec.url, dest)
        return True
    urls = [git.config_get(f"remote.{n}.url", dest) for n in git.lines("remote", cwd=dest)]
    if not any(u and git.same_project(u, spec.url) for u in urls):
        raise git.GitError(f"{dest} is there, but none of its remotes is {spec.url}")
    return False


def _append(file: Path, text: str) -> None:
    old = file.read_text() if file.exists() else ""
    file.write_text(old + ("\n" if old and not old.endswith("\n") else "") + text)


def start(directory: Path) -> list[Path]:
    """Make the directory and those of its files that are missing, which are returned."""
    directory.mkdir(parents=True, exist_ok=True)
    made = [directory / n for n in HEADERS if not (directory / n).exists()]
    for file in made:
        file.write_text(HEADERS[file.name])
    return made


def add_myrepos(directory: Path, specs: list[Spec]) -> bool:
    """List the clones in .mrconfig.  Returns whether it changed."""
    file = directory / MRCONFIG
    have = {f.path.resolve() for f in sources.mrconfig(file)}     # some name an absolute path
    new = [f"\n[{s.name}]\ncheckout = git clone {_quote(s.url)} {_quote(s.name)}\n"
           for s in specs if (directory / s.name).resolve() not in have]
    if new:
        _append(file, "".join(new))
    return bool(new)


def add_sandbox(directory: Path, specs: list[Spec]) -> bool:
    """Let bwrap-cwd write the clones and those ~/.config/NAME that exist.  Returns whether
    .bwrap-cwd changed."""
    file = directory / BWRAP
    paths = []
    for s in specs:
        paths.append(shlex.quote(str(directory.resolve() / s.name)))
        if (Path.home() / ".config" / s.name).is_dir():
            paths.append(f"~/.config/{shlex.quote(s.name)}")
    # bwrap fails to bind what is gone, so each line looks first.  Those of 'per dev' differ
    # only by a comment.
    have = {re.sub(r"\s+#.*", "", line) for line in file.read_text().splitlines()}
    new = [line for p in paths
           if (line := f"if [[ -d {p} ]]; then BWRAP_RW+=( {p} ); fi") not in have]
    if new:
        _append(file, "\n".join(new) + "\n")
    return bool(new)


def trust_file() -> Path:
    return Path.home() / ".mrtrust"


def needs_trust(directory: Path) -> Path | None:
    """The .mrconfig to list in ~/.mrtrust: if it is really outside $HOME and not yet listed."""
    home, file = Path.home(), directory.resolve() / MRCONFIG
    if file.is_relative_to(home.resolve()):
        return None
    trust = trust_file()
    for line in trust.read_text().splitlines() if trust.exists() else ():
        # As mr reads it: only a leading ~/ is expanded, and links are followed.
        path = home / line[2:] if line.startswith("~/") else Path(line)
        if line and path.resolve() == file.resolve():
            return None
    return file


def trust(file: Path) -> None:
    _append(trust_file(), f"{file}\n")


def _quote(word: str) -> str:
    """As ``mr register`` does: always quoted."""
    return "'" + word.replace("'", "'\\''") + "'"
