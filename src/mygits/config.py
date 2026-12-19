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
    pr_ttl_minutes = 15       # an open proposal not seen for longer is stale

    [forge.hosts]             # forges not known by name; see forge.py
    "gitlab.cern.ch" = "gitlab"
    "git.example.org" = { type = "gitea", token_env = "EXAMPLE_TOKEN" }

    [[sources]]               # where to find repos; see sources.py
    type = "scan"
    path = "~/dev"
    name = "dev"              # qualifies its groups: GROUP@dev (default: from path)
    groups = ["mine"]         # every repo it finds joins these too
    hosts = ["wcgpu*"]        # only on hosts matching these globs (default: any)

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
import socket
import subprocess
from functools import cache
from pathlib import Path

import tomlkit

DEFAULT_PATH = Path("~/.config/mygits/config.toml").expanduser()
LOCAL_NAME = "mygits.toml"
DEFAULT_IGNORE = ["*backup*", "*pre-rebase*", "wip/*", "tmp/*"]
POLICIES = ("land", "propose")
CONFIG_SCOPE = "config"     # the source name of [groups] and [repos.NAME]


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
        from . import forge         # your logins on other forges, as last synced
        users += [v["login"] for v in forge.registry().values() if v.get("login")]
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

    def named_sources(self) -> list[dict]:
        """The [[sources]] entries, each with a unique 'name' (given, else
        made from its path) and its 'groups' as a list."""
        srcs, seen = [], {}
        for e in self.sources:          # repeated (type, path) entries are one source
            key = (e.get("type"), self.resolve(e.get("path", ".")).resolve())
            if key in seen:
                first = seen[key]
                first["groups"] = sorted(set(source_groups(first)) | set(source_groups(e)))
                first["hosts"] = merge_hosts(first.get("hosts"), e.get("hosts"))
                first.pop("group", None)
                first["repeats"] = first.get("repeats", 1) + 1
                first.setdefault("name", e.get("name"))
                continue
            seen[key] = dict(e)
            srcs.append(seen[key])
        used = {CONFIG_SCOPE} | {e["name"] for e in srcs if e.get("name")}
        todo = [e for e in srcs if not e.get("name")]
        for e, n in zip(todo, derive_names(
                [(e, self.resolve(e.get("path", "."))) for e in todo], used)):
            e["name"] = n
        for e in srcs:
            e["groups"] = source_groups(e)
        return srcs

    def tidy_sources(self) -> None:
        """Merge repeated (type, path) entries and write derived names into
        the config, so names stay put."""
        if "sources" not in self.doc:
            return
        named = self.named_sources()
        del self.doc["sources"]
        for e in named:
            e = {k: v for k, v in e.items()
                 if k not in ("repeats", "group") and v not in (None, [])}
            self.add_source(e)

    def find_source(self, typ: str, path: Path) -> int | None:
        """Index of the [[sources]] entry of *typ* for *path*, if any."""
        for i, s in enumerate(self.sources):
            if s.get("type") == typ and self.resolve(s.get("path", ".")).resolve() == path:
                return i
        return None

    def put_source(self, typ: str, path: Path, groups=(), name=None, hosts=(),
                   **extra) -> str:
        """Add a source, or update the one for (*typ*, *path*): groups and
        hosts are added to its own, other settings replaced.  Returns 'added',
        'updated' or 'unchanged'."""
        i = self.find_source(typ, path)
        if i is None:
            used = {CONFIG_SCOPE} | {s["name"] for s in self.named_sources()}
            e = {"type": typ, "path": str(path),
                 "name": name or derive_names([({"type": typ}, path)], used)[0]}
            if groups:
                e["groups"] = sorted(set(groups))
            if hosts:
                e["hosts"] = sorted(set(hosts))
            e.update({k: v for k, v in extra.items() if v is not None})
            self.add_source(e)
            return "added"
        t = self.doc["sources"][i]
        before = t.unwrap()
        want = sorted(set(source_groups(before)) | set(groups))
        if "group" in t:
            del t["group"]
        if want:
            t["groups"] = want
        if name:
            t["name"] = name
        if hosts and "hosts" in t:      # a source without hosts is already on every host
            t["hosts"] = merge_hosts(before.get("hosts"), hosts)
        elif hosts:
            t["hosts"] = sorted(set(hosts))
        for k, v in extra.items():
            if v is not None:
                t[k] = v
        return "unchanged" if t.unwrap() == before else "updated"

    def remove_source(self, typ: str, path: Path) -> bool:
        i = self.find_source(typ, path)
        if i is None:
            return False
        del self.doc["sources"][i]
        if not len(self.doc["sources"]):
            del self.doc["sources"]       # an empty one would be written 'sources = []'
        return True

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
        if "sources" in self.doc and not len(self.doc["sources"]):
            del self.doc["sources"]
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


def source_groups(entry: dict) -> list[str]:
    """A source's extra groups ('groups' list, or the older 'group')."""
    g = list(entry.get("groups", []))
    if entry.get("group"):
        g.append(entry["group"])
    return g


def source_hosts(entry: dict) -> list[str] | None:
    """A source's host globs ('hosts', a list or one string), or None for any host."""
    h = entry.get("hosts")
    if h is None:
        return None
    return [h] if isinstance(h, str) else list(h)


def merge_hosts(a, b) -> list[str] | None:
    """The hosts of two entries for one source: any host if either has no 'hosts'."""
    a, b = source_hosts({"hosts": a}), source_hosts({"hosts": b})
    return None if a is None or b is None else sorted(set(a) | set(b))


def hostnames() -> frozenset[str]:
    """This host's names, lower-cased: short and fully qualified.  $MYGITS_HOST,
    if set, replaces them (to try a config meant for another host)."""
    env = os.environ.get("MYGITS_HOST")
    return _names(env) if env else _system_hostnames()


def _names(*names: str) -> frozenset[str]:
    return frozenset(m.lower() for n in names if n for m in (n, n.split(".")[0]))


@cache
def _system_hostnames() -> frozenset[str]:
    return _names(socket.gethostname(), socket.getfqdn())


def on_this_host(entry: dict) -> bool:
    """Whether a source applies here: it has no 'hosts', or one of its globs
    matches this host's short or fully qualified name."""
    globs = source_hosts(entry)
    if globs is None:
        return True
    return any(fnmatch.fnmatchcase(n, g.lower()) for g in globs for n in hostnames())


def _name_parts(entry: dict, path: Path) -> list[str]:
    path = Path(path)
    if entry.get("type") == "spack" or path.suffix in (".yaml", ".yml"):
        parts = path.parent.parts
    elif path.name == ".mrconfig":
        parts = (*path.parent.parts, "mrconfig")
    else:
        parts = path.parts
    return [p.strip("/").lstrip(".").replace("@", "-") for p in parts if p.strip("/")] or ["root"]


def derive_names(entries: list[tuple[dict, Path]], used: set[str]) -> list[str]:
    """Short, unique source names from (entry, path) pairs: the last path
    part, with parent parts prepended ('dune-xero') where names would clash
    with each other or with *used*."""
    parts = [_name_parts(e, p) for e, p in entries]
    depth = [1] * len(parts)
    while True:
        names = ["-".join(ps[-d:]) for ps, d in zip(parts, depth)]
        clash = [i for i, n in enumerate(names)
                 if (n in used or names.count(n) > 1) and depth[i] < len(parts[i])]
        if not clash:
            break
        for i in clash:
            depth[i] += 1
    out = []
    for n in names:                     # still clashing: number them
        m, k = n, 2
        while m in used or m in out:
            m, k = f"{n}-{k}", k + 1
        out.append(m)
    return out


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
