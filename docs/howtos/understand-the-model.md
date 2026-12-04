# Understand the model

mygits has few concepts.  Knowing them makes every command predictable.

**Repo.**  One git repository, wherever it lives: a checkout, a bare repo, or
a bare repo with many worktrees (as in a xero area).  The worktrees of one
repo count as one repo.

**Roles.**  Of a repo's remotes, one is *upstream* (the canonical project)
and one may be your *fork*.  Remote names do not matter: `origin` is upstream
in one repo and your fork in another.  mygits works out the roles from the
remote URLs and your forge account (`gh` login, or `[forge] users` in the
config).  See [fix-remote-roles-and-ownership](fix-remote-roles-and-ownership.md).

**Owned.**  A repo is *owned* when you may push to its upstream: it is yours,
or belongs to an org in `[forge] orgs`.

**Policy.**  How work reaches upstream's default branch: **land** (push it
there, `mygits land`) or **propose** (a pull request, `mygits propose`).
Owned repos default to land and others to propose; the config's `[policy]`
sets it per org or per repo, and `--override-policy` makes a one-off
exception.  See [set-land-or-propose-policy](set-land-or-propose-policy.md).

**Base.**  Upstream's default branch, as last fetched (eg `origin/main`).
All work is measured against it.

**Branch state.**  Each local branch with commits the base lacks is a piece
of work, in one state of its life:

```text
local -> unpushed -> pushed -> proposed -> merged / absorbed
```

| state    | meaning                                               | moved on by |
|----------|-------------------------------------------------------|-------------|
| local    | commits exist only in this repo                       | `propose` or `land` |
| unpushed | pushed once, but has newer local commits              | `propose` or `land` |
| pushed   | on a remote branch, no pull request yet               | `propose` or `land` |
| proposed | a pull request is open                                | upstream (wait) |
| closed   | the pull request was closed without merging          | you decide |
| merged   | the pull request was merged                           | `sweep` |
| absorbed | the base already has all its changes (also after a rebase or squash merge) | `sweep` |
| tracking | a copy of someone else's upstream branch (not yours)  | nothing |
| clean    | the default branch, with nothing the base lacks       | nothing |

**Sources and groups.**  Sources (a scanned directory, a xero area, ...)
say where repos are; each has a name.  Groups are named sets of repos, used
to select them (`-g NAME`).  A source makes some (xero gives `topic:NAME`),
and they belong to it: `topic:NAME@SOURCE`.  Groups you choose are tags that
belong to `config`.  A plain name spans all sources.  See
[tell-apart-groups-from-several-sources](tell-apart-groups-from-several-sources.md).

**Where state is kept.**  Nowhere new: pinned roles and pull request URLs go
in each repo's own git config (`mygits.*`, `branch.NAME.mygits-pr`).  The
mygits config file says where repos are and sets defaults such as policy.

The commands follow the lifecycle:

```text
look     status, fetch
act      propose (policy propose), land (policy land), sweep (done), run (anything)
record   lock save | check | restore
setup    repos ..., expert ...
```
