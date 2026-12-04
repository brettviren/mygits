# Understand the model

mygits has few concepts.  Knowing them makes every command predictable.

**Repo.**  One git repository (one git dir), wherever it lives: a checkout,
a bare repo, or a bare repo with many worktrees (as in a xero area).

**Worktree.**  A checkout of a repo on disk.  A repo has its *main* checkout
(none if bare) and any *linked* worktrees (`git worktree add`), each on a
branch or *detached* at a commit.  In a xero area each repo is bare, with one
linked worktree per branch under `branches/REPO/BRANCH`, and a topic's
`source/REPO` links to one of them.  `mygits repos show` lists a repo's
worktrees.

**Branch.**  A local branch (`refs/heads/NAME`) of a repo.  Branches are the
work mygits tracks; a branch may be checked out in one worktree.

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
| detached | a worktree on no branch, with commits no branch or tag has | `git switch -c NEW` there |

A detached worktree shows in `status` as a row of its own, its commit
`(SHA)` in place of a branch name.  One whose commits a branch or tag also
has is `clean`.

**Sources and groups.**  Sources (a scanned directory, a xero area, ...)
say where repos are; each has a name.  Groups are named sets of repos, used
to select them (`-g NAME`).  A source makes some (xero gives `topic:NAME`),
and they belong to it: `topic:NAME@SOURCE`.  Groups you choose are tags that
belong to `config`.  A plain name spans all sources.  See
[tell-apart-groups-from-several-sources](tell-apart-groups-from-several-sources.md).

**Selection.**  Commands act on the repos under the current directory,
unless told otherwise with `REPO`, `-g`, `-p` or `-a`.  A selection may
take a repo whole or narrowed to some of its worktrees: a path into (or
above) a linked worktree, or a xero topic group, selects just those
worktrees and their branches; a repo's name, its git dir or main checkout,
another group, or `-a` selects all of it.  Commands then see only the
selected branches: `status` shows them, `propose`, `land` and `sweep` act on
them.  See
[select-which-repos-a-command-works-on](select-which-repos-a-command-works-on.md).

**Proposals.**  A pull request (GitHub, Gitea, Forgejo) or merge request
(GitLab): a branch of a head project offered to a base project.  mygits
caches yours per forge host and lays them over your branches, which gives
the `proposed`, `closed` and `merged` states.  See
[track-proposals-across-forges](track-proposals-across-forges.md).

**Where state is kept.**  Pinned roles and the proposal each branch made go
in each repo's own git config (`mygits.*`, `branch.NAME.mygits-pr`).  The
proposals themselves are cached under `~/.cache/mygits/forges`.  The mygits
config file says where repos are and sets defaults such as policy.

The commands follow the lifecycle:

```text
look     status, fetch
act      propose (policy propose), land (policy land), sweep (done), run (anything)
record   lock save | check | restore
setup    repos ..., expert ...
```
