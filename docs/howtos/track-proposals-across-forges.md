# Track pull and merge requests across forges

mygits knows the pull requests you opened on GitHub, Gitea and Forgejo (eg
Codeberg), and the merge requests on GitLab (gitlab.com or your own), and
keeps them in a local cache so `status` can show them without the network.

## Set up each forge

| forge          | how mygits talks to it | login |
|----------------|------------------------|-------|
| GitHub         | the `gh` CLI           | `gh auth login` |
| GitLab         | REST API v4            | `$GITLAB_TOKEN`, or `glab auth login` |
| Gitea, Forgejo | REST API v1            | `$GITEA_TOKEN` or `$FORGEJO_TOKEN`, or `tea login add` |

A token needs to read your requests and, to propose, to write them (GitLab:
scope `api`; Gitea/Forgejo: `repository` and `issue` read/write).  mygits
never stores tokens.

github.com, gitlab.com and codeberg.org are known by name.  Other hosts are
asked once which forge they run (and asked again after a week if they ran
none), or you name them in the config, with a token variable of their own:

```toml
[forge.hosts]
"gitlab.cern.ch" = "gitlab"
"git.example.org" = { type = "gitea", token_env = "EXAMPLE_TOKEN" }
```

(The type is `github`, `gitlab` or `gitea`; use `gitea` for Forgejo.  An
entry may also give `url` when the API is not at `https://HOST`.)

## Sync, then look

```text
mygits prs sync -a          # every forge your repos' upstreams are on
mygits prs list             # your open proposals, newest first
mygits prs list -s merged   # or merged, closed, all
mygits status               # each branch's proposal, from the cache
```

```text
STATE  PROPOSAL                                   BRANCH          LOCAL                        UPDATED  TITLE
open   github.com/WireCell/wire-cell-toolkit#550  phlex-0.4       wire-cell-toolkit phlex-0.4  1h       Updates driven by ...
open   github.com/WireCell/wire-cell-toolkit#551  slice-start-... -                            10d      Slice start relative
```

`LOCAL` names the branch the proposal came from; `-` means none here (you
deleted it, or worked elsewhere).

The first sync of a host fetches all your proposals; later ones only those
changed since, so they are quick.  `status --prs`, `sweep --prs` and `fetch
--prs` sync just the hosts of the repos they work on; `propose` always syncs
first.

## How fresh is the cache?

Reading the cache never uses the network.  Instead mygits checks it against
git and the clock, and marks a proposal in `status` that may be stale:

- `[head moved since seen]`: the pushed branch is not the head the forge
  last reported (you pushed outside mygits, or someone else did).
- `[seen 2h ago]`: an open proposal not seen for longer than
  `[forge] pr_ttl_minutes` (default 15).  Closed ones last a week; merged
  is final.

A branch whose commits upstream already has is `absorbed` whatever the cache
says.  `mygits prs check` reviews everything at once:

```text
mygits prs check
```

```text
HOST        KIND    LOGIN       SYNCED   OPEN  MERGED  CLOSED
github.com  github  brettviren  14s ago  13    138     28

Findings:
-  tla         https://github.com/brettviren/wire-cell-toolkit/pull/1 is on a project mygits does not know
-  cfgschema   https://github.com/WireCell/wire-cell-toolkit/pull/105 is open with no local branch
```

It also reports branches whose recorded proposal is not cached (sync), and
stale entries.

## Where it lives

`~/.cache/mygits/forges/HOST.json` per host, and `hosts.json` (each host's
kind and your login there).  It is only a cache: `mygits prs clear HOST`
(or `--all`) deletes it and the next sync rebuilds it.  Which proposal a
branch made is also recorded in the repo's git config
(`branch.NAME.mygits-pr`), kept in step at each sync.
