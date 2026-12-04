# SPDX-FileCopyrightText: 2026 Brookhaven Science Associates, LLC.
# SPDX-License-Identifier: Apache-2.0

"""The local cache of proposals (pull and merge requests), one file per forge host.

``~/.cache/mygits/forges/HOST.json`` holds every proposal of yours mygits
has seen on HOST (plus any a branch records in git config), keyed by
``base-project#number``, with when each was fetched and when the host was
last synced.  ``hosts.json`` beside it remembers each host's kind and your
login there.  It is only a cache: deleting it loses nothing that a sync does
not bring back.  The git config of each repo still records which proposal a
branch made (``branch.NAME.mygits-pr``).

A sync asks each host for the proposals updated since the last sync (less a
margin), so after the first it is one cheap query per host.  Reading the
cache never touches the network; instead each use checks it against what git
knows (``check``): an open proposal whose head differs from the pushed
branch, or one not seen for longer than its state's lifetime (``[forge]
pr_ttl_minutes``, default 15, for open ones; a week for closed; merged is
final) is reported as stale.
"""

from __future__ import annotations

import contextlib
import datetime
import fcntl
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from . import forge, git
from .forge import ForgeError, Proposal, now, parse_time

SCHEMA = 1
MARGIN = datetime.timedelta(minutes=5)
CLOSED_TTL = datetime.timedelta(days=7)


def _file(host: str, suffix: str = ".json"):
    return forge.cache_dir() / (re.sub(r"[^\w.-]", "_", host) + suffix)


class HostCache:
    """The proposals cached for one host."""

    def __init__(self, host: str):
        self.host = host
        self.path = _file(host)
        self.note = ""
        try:
            d = json.loads(self.path.read_text())
            if d.get("schema") != SCHEMA or d.get("host") != host:
                self.note = "cache of an older mygits; rebuilt"
                d = None
        except OSError:
            d = None
        except ValueError:
            self.note = "cache was unreadable; rebuilt"
            d = None
        self.data = d or {"schema": SCHEMA, "host": host, "kind": None, "login": None,
                          "synced": None, "full": None, "proposals": {}}
        self.proposals = {k: Proposal.from_dict(v)
                          for k, v in self.data.get("proposals", {}).items()}

    @property
    def exists(self) -> bool:
        return self.path.exists()

    def put(self, p: Proposal) -> None:
        self.proposals[p.key] = p

    def by_url(self, url: str | None) -> Proposal | None:
        if not url:
            return None
        return next((p for p in self.proposals.values() if p.url == url), None)

    def matching(self, base: str, head: str, branch: str) -> list[Proposal]:
        return sorted((p for p in self.proposals.values()
                       if p.base.lower() == base.lower() and p.head.lower() == head.lower()
                       and p.head_branch == branch),
                      key=lambda p: (p.updated, p.number), reverse=True)

    def save(self) -> None:
        self.data["proposals"] = {k: p.to_dict() for k, p in sorted(self.proposals.items())}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(self.data, indent=1))
        tmp.replace(self.path)


@contextlib.contextmanager
def locked(host: str):
    """Hold the host's cache lock (other mygits processes wait)."""
    p = _file(host, ".lock")
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def cached_hosts() -> list[str]:
    d = forge.cache_dir()
    return sorted(p.stem for p in d.glob("*.json") if p.name != "hosts.json") \
        if d.is_dir() else []


# --- sync -------------------------------------------------------------------

@dataclass
class Synced:
    host: str
    kind: str | None = None
    fetched: int = 0
    full: bool = False
    error: str | None = None
    notes: list[str] = field(default_factory=list)


def sync(host: str, cfg, urls=(), full: bool = False) -> Synced:
    """Bring *host*'s cache up to date: your proposals updated since the last
    sync (all of them if *full* or never synced), and the proposals at *urls*
    (recorded by branches) that are missing or not final."""
    res = Synced(host, forge.kind_of(host, cfg))
    f = forge.for_host(host, cfg)
    if f is None:
        res.error = "not a known forge"
        return res
    with locked(host):
        c = HostCache(host)
        if c.note:
            res.notes.append(c.note)
        last = parse_time(c.data.get("synced"))
        res.full = full or last is None
        since = None if res.full else (last - MARGIN).strftime("%Y-%m-%dT%H:%M:%SZ")
        started = now()
        try:
            if not c.data.get("login"):
                c.data["login"] = f.login()
                forge.remember(host, kind=f.kind, login=c.data["login"])
            for p in f.mine(since):
                c.put(p)
                res.fetched += 1
            for url in sorted(set(urls)):
                have = c.by_url(url)
                if have and have.state == "MERGED":
                    continue
                p = f.get(url)
                if p:
                    c.put(p)
                    res.fetched += 1
        except ForgeError as e:
            res.error = str(e)
            if res.fetched:
                c.save()            # keep what was fetched; the sync time stays old
            return res
        c.data.update(kind=f.kind, synced=started)
        if res.full:
            c.data["full"] = started
        c.save()
    return res


def record(p: Proposal) -> None:
    """Write one proposal just made or found (by 'propose') into the cache."""
    with locked(p.host):
        c = HostCache(p.host)
        c.put(p)
        c.save()


def upstream_hosts(repos) -> set[str]:
    out = set()
    for r in repos:
        u = r.url("upstream")
        if u:
            h = git.parse_url(u).host
            if h:
                out.add(h)
    return out


def recorded_urls(repos) -> dict[str, set[str]]:
    """{host: proposal URLs recorded in the repos' git config}."""
    def one(r):
        rows = git.lines("config", "--get-regexp", r"^branch\..*\.mygits-pr$", cwd=r.gitdir)
        return [x.split(" ", 1)[1] for x in rows if " " in x]
    out: dict[str, set[str]] = {}
    with ThreadPoolExecutor(8) as ex:
        for urls in ex.map(one, repos):
            for u in urls:
                h = git.parse_url(u).host
                if h:
                    out.setdefault(h, set()).add(u)
    return out


def sync_hosts(hosts, cfg, urls: dict | None = None, full=False, jobs=4) -> list[Synced]:
    """Sync each host that is a forge, asking unknown hosts which forge they
    run first (remembered, so asked again only after a week)."""
    urls = urls or {}
    for h in sorted(hosts):
        if forge.needs_probe(h, cfg):
            forge.probe(h, cfg)
    todo = sorted(h for h in hosts if forge.kind_of(h, cfg))
    with ThreadPoolExecutor(max(1, min(jobs, len(todo) or 1))) as ex:
        return list(ex.map(lambda h: sync(h, cfg, urls.get(h, ()), full), todo))


# --- use --------------------------------------------------------------------

def ttl(state: str, cfg) -> datetime.timedelta | None:
    if state == "MERGED":
        return None
    if state == "CLOSED":
        return CLOSED_TTL
    return datetime.timedelta(minutes=float(cfg.forge.get("pr_ttl_minutes", 15)))


def age(stamp: str | None) -> datetime.timedelta | None:
    t = parse_time(stamp)
    return datetime.datetime.now(datetime.timezone.utc) - t if t else None


def ago(d: datetime.timedelta | None) -> str:
    if d is None:
        return "never"
    s = int(d.total_seconds())
    for unit, n in (("d", 86400), ("h", 3600), ("m", 60)):
        if s >= n:
            return f"{s // n}{unit}"
    return f"{s}s"


def check(r, b, p: Proposal, cfg) -> str:
    """Why the cached *p* may not reflect the forge any more, from what git
    and the clock say ('' if it looks current)."""
    if p.state == "OPEN" and b.push_ref and p.head_sha:
        sha = git.rev(f"refs/remotes/{b.push_ref}", r.gitdir)
        if sha and sha != p.head_sha:
            return "head moved since seen"
    life, old = ttl(p.state, cfg), age(p.fetched)
    if life is not None and old is not None and old > life:
        return f"seen {ago(old)} ago"
    return ""


def _fits(r, b, p: Proposal) -> bool:
    """Whether proposal *p*, found by branch name, is about *b*'s commits: an
    open one always; a finished one only if *b* has nothing beyond its head
    (a branch name used again for new work is not the old proposal's)."""
    if p.state == "OPEN":
        return True
    if not p.head_sha:
        return False
    return b.sha == p.head_sha or git.is_ancestor(b.sha, p.head_sha, r.gitdir)


def lookup(r, b, cache: HostCache) -> Proposal | None:
    p = cache.by_url(b.pr)
    if p or b.pr or not b.push_ref:
        return p
    head = git.parse_url(r.remotes.get(b.push_remote, "")).path
    up = git.parse_url(r.url("upstream") or "")
    return next((p for p in cache.matching(up.path, head, b.push_branch) if _fits(r, b, p)),
                None)


def overlay(repos, cfg) -> None:
    """Set each analyzed branch's proposal from the cache (without the
    network), note when that may be stale, and judge its state again."""
    from .model import _state
    caches: dict[str, HostCache] = {}
    for r in repos:
        u = r.url("upstream")
        host = git.parse_url(u).host if u else ""
        if not forge.kind_of(host, cfg):
            continue
        if host not in caches:
            caches[host] = HostCache(host)
        c = caches[host]
        if not c.proposals:
            continue
        for b in r.all_branches:
            if b.is_default and not b.pr:
                continue
            p = lookup(r, b, c)
            if p is None:
                continue
            b.pr, b.pr_state, b.pr_seen = p.url, p.state, p.fetched
            b.pr_note = check(r, b, p, cfg)
            b.state = _state(r, b, r.base)
