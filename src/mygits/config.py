# SPDX-FileCopyrightText: 2026 Brookhaven Science Associates, LLC.
# SPDX-License-Identifier: Apache-2.0

"""The mygits configuration file.

Found, first hit wins: ``--config FILE``, ``$MYGITS_CONFIG``, the nearest
``mygits.toml`` in the current directory or above, then
``~/.config/mygits/config.toml``.  Example::

    [forge]
    users = ["me"]            # accounts whose repos you own (default: gh login)
    orgs = ["my-group"]       # orgs whose repos you may push to directly
    fork_remote = "fork"      # name given to fork remotes mygits creates

    [[sources]]               # where to find repos; see sources.py
    type = "scan"
    path = "~/dev"

    [policy]                  # how work reaches upstream's default branch:
    my-group = "propose"      #   "land" (push it) or "propose" (pull request);
    "my-group/notes" = "land" #   keys are owners or owner/name, globs allowed

    [branches]
    ignore = ["*backup*"]     # never propose these unless named with -b

    [groups]                  # named sets of repo name globs
    phlex = ["*phlex*"]

    [repos.foo]               # one repo, explicitly
    path = "~/src/foo"
    groups = ["misc"]
"""

from __future__ import annotations

import fnmatch
import json
import os
import subprocess
from pathlib import Path

import tomlkit

DEFAULT_PATH = Path("~/.config/mygits/config.toml").expanduser()
LOCAL_NAME = "mygits.toml"
DEFAULT_IGNORE = ["*backup*", "*pre-rebase*", "wip/*", "tmp/*"]
POLICIES = ("land", "propose")


def find(explicit: str | None = None) -> Path | None:
    """The config file to use, or None if there is none."""
    if explicit:
        return Path(explicit).expanduser()
    env = os.environ.get("MYGITS_CONFIG")
    if env:
        return Path(env).expanduser()
    here = Path.cwd()
    for d in (here, *here.parents):
        if (d / LOCAL_NAME).is_file():
            return d / LOCAL_NAME
    return DEFAULT_PATH if DEFAULT_PATH.is_file() else None


class Config:
    def __init__(self, path: Path | None):
        self.path = path
        self.exists = bool(path and path.is_file())
        self.doc = tomlkit.parse(path.read_text()) if self.exists else tomlkit.document()

    @property
    def data(self) -> dict:
        return self.doc.unwrap()

    @property
    def dir(self) -> Path:
        return self.path.parent if self.path else Path.cwd()

    def resolve(self, p: str) -> Path:
        """A path from the config: ~ and $VARS expanded, relative to the file."""
        q = Path(os.path.expandvars(p)).expanduser()
        return q if q.is_absolute() else (self.dir / q)

    # --- settings -----------------------------------------------------------

    @property
    def forge(self) -> dict:
        return self.data.get("forge", {})

    @property
    def fork_remote(self) -> str:
        return self.forge.get("fork_remote", "fork")

    def owners(self) -> set[str]:
        """Lower-cased accounts and orgs whose repos count as owned."""
        users = list(self.forge.get("users", []))
        env = os.environ.get("MYGITS_USER")
        if env:
            users.append(env)
        if not users:
            u = forge_login()
            if u:
                users.append(u)
        return {u.lower() for u in users + list(self.forge.get("orgs", []))}

    def user(self) -> str | None:
        """Your account on the forge, used to name forks."""
        users = self.forge.get("users") or []
        return os.environ.get("MYGITS_USER") or (users[0] if users else forge_login())

    def policy_for(self, owner: str, name: str) -> tuple[str, str] | None:
        """The [policy] for upstream *owner*/*name* as (policy, key): an
        owner/name key wins over an owner key; keys may be globs."""
        table = self.data.get("policy", {})
        slug = f"{owner}/{name}".lower()
        for want_slash, what in ((True, slug), (False, owner.lower())):
            for key, val in table.items():
                if ("/" in key) == want_slash and fnmatch.fnmatchcase(what, key.lower()):
                    return str(val), key
        return None

    @property
    def ignore_branches(self) -> list[str]:
        """Branch globs that 'propose -a' passes over unless named with -b."""
        return list(self.data.get("branches", {}).get("ignore", DEFAULT_IGNORE))

    @property
    def sources(self) -> list[dict]:
        return list(self.data.get("sources", []))

    @property
    def groups(self) -> dict[str, list[str]]:
        return dict(self.data.get("groups", {}))

    @property
    def repos(self) -> dict[str, dict]:
        return dict(self.data.get("repos", {}))

    # --- editing ------------------------------------------------------------

    def target(self) -> Path:
        return self.path or DEFAULT_PATH

    def save(self) -> Path:
        p = self.target()
        p.parent.mkdir(parents=True, exist_ok=True)
        if not self.exists and not len(self.doc):
            self.doc.add(tomlkit.comment("mygits configuration; see 'mygits repos -h'"))
        p.write_text(tomlkit.dumps(self.doc))
        self.path, self.exists = p, True
        return p

    def add_source(self, entry: dict) -> None:
        if "sources" not in self.doc:
            self.doc["sources"] = tomlkit.aot()
        t = tomlkit.table()
        for k, v in entry.items():
            t[k] = v
        self.doc["sources"].append(t)

    def add_repo(self, name: str, entry: dict) -> None:
        if "repos" not in self.doc:
            self.doc["repos"] = tomlkit.table(is_super_table=True)
        t = tomlkit.table()
        for k, v in entry.items():
            t[k] = v
        self.doc["repos"][name] = t


def _cache_dir() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or "~/.cache"
    return Path(base).expanduser() / "mygits"


def forge_login() -> str | None:
    """The GitHub login from ``gh``, cached."""
    cache = _cache_dir() / "login.json"
    try:
        return json.loads(cache.read_text())["login"]
    except (OSError, ValueError, KeyError):
        pass
    try:
        cp = subprocess.run(["gh", "api", "user", "--jq", ".login"],
                            capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return None
    login = cp.stdout.strip() if cp.returncode == 0 else ""
    if not login:
        return None
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps({"login": login}))
    except OSError:
        pass
    return login
