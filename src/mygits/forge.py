# SPDX-FileCopyrightText: 2026 Brookhaven Science Associates, LLC.
# SPDX-License-Identifier: Apache-2.0

"""Talking to code forges.  GitHub goes through the ``gh`` CLI.

Upstreams elsewhere get the fallback: ``git format-patch`` files to send by
hand (see ``propose``).
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile


class ForgeError(RuntimeError):
    pass


def available() -> bool:
    return shutil.which("gh") is not None


def gh(*args, check=True) -> str:
    if not available():
        raise ForgeError("the GitHub CLI 'gh' is not on PATH")
    # Run outside any repo so gh uses only what we tell it.
    with tempfile.TemporaryDirectory() as tmp:
        cp = subprocess.run(["gh", *args], cwd=tmp, capture_output=True, text=True)
    if check and cp.returncode != 0:
        raise ForgeError(f"gh {' '.join(args[:3])}: {(cp.stderr or cp.stdout).strip()}")
    return (cp.stdout + ("\n" + cp.stderr if not check else "")).strip()


def find_pr(slug: str, head_owner: str, head_branch: str) -> tuple[str, str] | None:
    """(url, state) of the newest PR to *slug* from head_owner:head_branch."""
    out = gh("pr", "list", "--repo", slug, "--head", head_branch, "--state", "all",
             "--json", "url,state,headRepositoryOwner,createdAt", "--limit", "20")
    prs = [p for p in json.loads(out or "[]")
           if (p.get("headRepositoryOwner") or {}).get("login", "").lower() == head_owner.lower()]
    if not prs:
        return None
    p = max(prs, key=lambda p: p["createdAt"])
    return p["url"], p["state"]


def pr_state(url: str) -> str:
    return gh("pr", "view", url, "--json", "state", "--jq", ".state")


def ensure_fork(slug: str) -> str:
    """Make (or find) your fork of *slug* on GitHub; return its clone URL."""
    out = subprocess.run(["gh", "repo", "fork", slug, "--clone=false", "--remote=false"],
                         capture_output=True, text=True)
    text = out.stdout + out.stderr
    if out.returncode != 0 and "already exists" not in text:
        raise ForgeError(f"gh repo fork {slug}: {text.strip()}")
    m = re.search(r"([\w.-]+/[\w.-]+)", text.replace("github.com/", ""))
    fork = m.group(1) if m else None
    if not fork or fork.lower() == slug.lower():
        raise ForgeError(f"could not tell the name of the fork of {slug}: {text.strip()}")
    info = json.loads(gh("repo", "view", fork, "--json", "sshUrl,url"))
    proto = subprocess.run(["gh", "config", "get", "git_protocol", "-h", "github.com"],
                           capture_output=True, text=True).stdout.strip()
    return info["sshUrl"] if proto != "https" else info["url"] + ".git"


def create_pr(slug: str, base: str, head: str, title: str, body: str,
              draft: bool = False) -> str:
    args = ["pr", "create", "--repo", slug, "--base", base, "--head", head,
            "--title", title, "--body", body]
    if draft:
        args.append("--draft")
    out = gh(*args)
    m = re.search(r"https://\S+/pull/\d+", out)
    if not m:
        raise ForgeError(f"no PR URL in gh output: {out}")
    return m.group(0)
