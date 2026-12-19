# SPDX-FileCopyrightText: 2026 Brookhaven Science Associates, LLC.
# SPDX-License-Identifier: Apache-2.0

"""Where repos come from.

Each ``[[sources]]`` entry in the config has a ``type``, a ``path``, a
``name`` (made from the path if not given) and optionally ``groups`` that
every repo it yields joins.  A source with ``hosts`` (globs, matched against
the short and the fully qualified host name) is used only on matching hosts,
so one config can serve several machines.  Groups a source makes itself belong to it and
can be named ``GROUP@SOURCE``, so two xero areas both giving ``topic:foo``
or ``spack`` stay apart when needed.  Groups you choose (a source's
``groups``, ``[groups]``, ``[repos.NAME] groups``) belong to ``config``.

- ``scan``     :: git repos (checkouts or bare) under a directory, to ``depth``
                  levels (default 3).  Hidden directories are skipped.
- ``mrconfig`` :: the sections of a myrepos ``.mrconfig`` file.
- ``xero``     :: a xero area: ``repos/*.git`` (group ``xero``), Spack package
                  repos in ``extern/repos`` (group ``spack``), and for each topic
                  T the repos it uses (group ``topic:T``, remembering the ref and
                  the worktree its ``source/NAME`` links to, so the group
                  selects just that branch and checkout).
- ``spack``    :: the package repos named in a Spack ``spack.yaml`` or
                  ``repos.yaml`` (group ``spack``).  ``$spack`` is taken from
                  the entry's ``spack_root``, ``$SPACK_ROOT`` or a ``spack/``
                  directory found above the file.

``[repos.NAME]`` entries add single repos; their groups, and those of
``[groups]``, belong to the source named ``config``.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import tomllib
import yaml

from . import git
from .config import CONFIG_SCOPE, on_this_host

SOURCE_TYPES = ("scan", "mrconfig", "xero", "spack")


@dataclass
class Found:
    """A repo location reported by a source."""
    path: Path
    name: str
    source: str
    groups: set[str] = field(default_factory=set)        # made by the source
    scope: str = ""                                       # the source's name
    tags: set[str] = field(default_factory=set)          # chosen by you (scope config)
    refs: dict[str, str] = field(default_factory=dict)   # group -> ref
    places: dict[str, str] = field(default_factory=dict) # group -> worktree path


def is_repo_dir(p: Path) -> bool:
    if (p / ".git").exists():
        return True
    return (p / "HEAD").is_file() and (p / "objects").is_dir() and (p / "refs").is_dir()


def scan(root: Path, depth: int = 3, label: str = "scan") -> list[Found]:
    found = []

    def walk(d: Path, level: int):
        if is_repo_dir(d):
            name = d.name[:-4] if d.name.endswith(".git") else d.name
            found.append(Found(d, name, label))
            return
        if level >= depth:
            return
        try:
            kids = sorted(k for k in d.iterdir() if k.is_dir() and not k.name.startswith("."))
        except OSError:
            return
        for k in kids:
            walk(k, level + 1)

    walk(root, 0)
    return found


def mrconfig(path: Path) -> list[Found]:
    found = []
    base = path.parent
    for line in path.read_text().splitlines():
        s = line.strip()
        if not (s.startswith("[") and s.endswith("]")):
            continue
        sec = s[1:-1].strip()
        if sec == "DEFAULT":
            continue
        p = Path(os.path.expandvars(sec)).expanduser()
        p = p if p.is_absolute() else base / p
        if p.is_dir() and is_repo_dir(p):
            found.append(Found(p, p.name, f"mrconfig:{path}"))
    return found


def xero(area: Path) -> list[Found]:
    cfg = tomllib.loads((area / "xero.toml").read_text())
    label = f"xero:{area}"
    by_name: dict[str, Found] = {}
    for name in cfg.get("repos", {}):
        p = area / "repos" / f"{name}.git"
        if p.is_dir():
            by_name[name] = Found(p, name, label, {"xero"})
    extern = area / cfg.get("area", {}).get("extern", "extern")
    found = list(by_name.values())
    for name in cfg.get("extern", {}).get("repos", {}):
        p = extern / "repos" / name
        if p.is_dir():
            found.append(Found(p, name, label, {"spack"}))
    for tt in sorted((area / "topics").glob("*/topic.toml")):
        topic = tt.parent.name
        group = f"topic:{topic}"
        try:
            tcfg = tomllib.loads(tt.read_text())
        except (OSError, tomllib.TOMLDecodeError):
            continue
        for sname, s in tcfg.get("source", {}).items():
            mode = s.get("mode", "link")
            if mode == "dir":
                continue
            repo = s.get("repo", sname)
            if mode == "clone":
                p = tt.parent / "source" / sname
                if p.is_dir():
                    found.append(Found(p, repo, label, {group},
                                       {group: s["ref"]} if "ref" in s else {}))
                continue
            f = by_name.get(repo)
            if f:
                f.groups.add(group)
                if "ref" in s:
                    f.refs[group] = s["ref"]
                link = tt.parent / "source" / sname
                if link.is_dir():
                    f.places[group] = os.path.realpath(link)
    return found


def _spack_root(path: Path, given: str | None) -> Path | None:
    if given:
        return Path(given).expanduser()
    if os.environ.get("SPACK_ROOT"):
        return Path(os.environ["SPACK_ROOT"])
    for d in path.resolve().parents:
        if (d / "spack" / "bin" / "spack").exists():
            return d / "spack"
        if (d / "bin" / "spack").exists():
            return d
    return None


def spack(path: Path, spack_root: str | None = None) -> list[Found]:
    data = yaml.safe_load(path.read_text()) or {}
    if "spack" in data:
        data = data["spack"] or {}
    repos = data.get("repos", {}) or {}
    if isinstance(repos, list):
        repos = {str(i): r for i, r in enumerate(repos)}
    root = _spack_root(path, spack_root)
    label = f"spack:{path}"
    found = []
    for _ns, entry in repos.items():
        if isinstance(entry, dict):
            entry = entry.get("destination")
            if not entry:
                continue
        s = str(entry)
        if "$spack" in s or "${spack}" in s:
            if root is None:
                continue
            s = s.replace("${spack}", str(root)).replace("$spack", str(root))
        s = s.replace("$env", str(path.parent)).replace("${env}", str(path.parent))
        p = Path(os.path.expandvars(s)).expanduser()
        if not p.is_absolute():
            p = path.parent / p
        top = git.out("rev-parse", "--show-toplevel", cwd=p) if p.is_dir() else None
        if top:
            tp = Path(top)
            found.append(Found(tp, tp.name, label, {"spack"}))
    return found


def from_config(cfg) -> list[Found]:
    """Everything the config's sources and [repos] entries yield."""
    out: list[Found] = []
    for s in cfg.named_sources():
        if not on_this_host(s):
            continue
        typ = s.get("type")
        path = cfg.resolve(s.get("path", "."))
        if typ == "scan":
            got = scan(path, int(s.get("depth", 3)), f"scan:{path}")
        elif typ == "mrconfig":
            got = mrconfig(path)
        elif typ == "xero":
            got = xero(path)
        elif typ == "spack":
            got = spack(path, s.get("spack_root"))
        else:
            raise ValueError(f"unknown source type {typ!r} in {cfg.path}")
        for f in got:
            f.tags.update(s["groups"])
            f.scope = s["name"]
        out.extend(got)
    for name, r in cfg.repos.items():
        if "path" in r:
            out.append(Found(cfg.resolve(r["path"]), name, "config", scope=CONFIG_SCOPE,
                             tags=set(r.get("groups", []))))
    return out
