# SPDX-FileCopyrightText: 2026 Brookhaven Science Associates, LLC.
# SPDX-License-Identifier: Apache-2.0

"""Thin helpers over the git command line, plus git URL parsing."""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit


class GitError(RuntimeError):
    pass


def run(*args, cwd: Path | str | None = None, check: bool = True,
        input: str | None = None, env: dict | None = None) -> subprocess.CompletedProcess:
    """Run ``git ARGS`` in *cwd*, capturing text output."""
    cp = subprocess.run(
        ["git", *[str(a) for a in args]],
        cwd=str(cwd) if cwd else None,
        capture_output=True, text=True, input=input, env=env,
    )
    if check and cp.returncode != 0:
        msg = (cp.stderr or cp.stdout).strip()
        raise GitError(f"git {' '.join(map(str, args))}: {msg}")
    return cp


def out(*args, cwd=None) -> str | None:
    """Stripped stdout of a git command, or None if it fails."""
    cp = run(*args, cwd=cwd, check=False)
    return cp.stdout.strip() if cp.returncode == 0 else None


def ok(*args, cwd=None) -> bool:
    return run(*args, cwd=cwd, check=False).returncode == 0


def lines(*args, cwd=None) -> list[str]:
    o = out(*args, cwd=cwd)
    return [l for l in o.splitlines() if l] if o else []


def config_get(key: str, cwd) -> str | None:
    return out("config", "--get", key, cwd=cwd)


def config_set(key: str, value: str | None, cwd) -> None:
    if value is None:
        run("config", "--unset-all", key, cwd=cwd, check=False)
    else:
        run("config", key, value, cwd=cwd)


def count(rng: str, cwd) -> int:
    o = out("rev-list", "--count", rng, cwd=cwd)
    return int(o) if o else 0


def is_ancestor(a: str, b: str, cwd) -> bool:
    return ok("merge-base", "--is-ancestor", a, b, cwd=cwd)


def rev(ref: str, cwd) -> str | None:
    return out("rev-parse", "--verify", "-q", f"{ref}^{{commit}}", cwd=cwd)


def ref_exists(ref: str, cwd) -> bool:
    return ok("show-ref", "--verify", "-q", ref, cwd=cwd)


def merge_tree(base: str, other: str, cwd) -> str | None:
    """Tree of merging *other* into *base*, or None on conflict."""
    cp = run("merge-tree", "--write-tree", "--no-messages", base, other,
             cwd=cwd, check=False)
    if cp.returncode != 0:
        return None
    return cp.stdout.split()[0]


def absorbed(base: str, branch: str, cwd) -> bool:
    """True if *base* already holds every change on *branch*.

    Covers plain merges (ancestry), rebases and cherry-picks (patch ids) and
    squash merges (merging the branch into base changes nothing).
    """
    if is_ancestor(branch, base, cwd):
        return True
    cherry = lines("cherry", base, branch, cwd=cwd)
    if cherry and all(l.startswith("-") for l in cherry):
        return True
    tree = merge_tree(base, branch, cwd)
    return tree is not None and tree == out("rev-parse", f"{base}^{{tree}}", cwd=cwd)


# --- URLs -------------------------------------------------------------------

_SCP = re.compile(r"^(?:(?P<user>[^@/:]+)@)?(?P<host>[^@/:]+):(?!//)(?P<path>.*)$")


@dataclass(frozen=True)
class Url:
    """A parsed git remote URL: host plus owner/name slug."""
    raw: str
    host: str          # "" for local paths
    owner: str
    name: str
    path: str = ""     # the whole project path, eg "group/sub/name" on GitLab

    @property
    def slug(self) -> str:
        return f"{self.owner}/{self.name}" if self.owner else self.name

    @property
    def is_github(self) -> bool:
        return self.host.lower() in ("github.com", "www.github.com")


def parse_url(url: str) -> Url:
    host, path = "", url
    if "://" in url:
        sp = urlsplit(url)
        host, path = (sp.hostname or ""), sp.path
    else:
        m = _SCP.match(url)
        if m and not Path(url).exists():
            host, path = m.group("host"), m.group("path")
    parts = [p for p in path.strip("/").split("/") if p]
    name = parts[-1] if parts else url
    if name.endswith(".git"):
        name = name[:-4]
    owner = parts[-2] if len(parts) >= 2 else ""
    return Url(url, host, owner, name, "/".join(parts[:-1] + [name]))


def same_project(a: str, b: str) -> bool:
    ua, ub = parse_url(a), parse_url(b)
    return (ua.host.lower(), ua.slug.lower()) == (ub.host.lower(), ub.slug.lower())
