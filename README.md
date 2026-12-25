# mygits

Track your work across many git repos and move it upstream.

When you fix things across dozens of repos (sources, Spack package repos,
your own projects), the fixes pile up as local commits, branches, forks and
pull requests.  `mygits` finds that work in every repo, tells you where each
piece stands, and does the chores that move it on: opening pull requests,
landing branches in your own repos, deleting branches upstream already has,
and recording the exact commits of a whole set of repos as a release.

```text
mygits status                       # what work is not upstream yet, and what to do next
mygits propose -a                   # push fixes to your forks, open pull requests
mygits land -b dev -a               # put dev branches on main in repos you own
mygits sweep --fetch -a             # delete branches upstream already has
mygits lock save -a -o eco.lock     # record the exact commits of all repos
mygits dev init -d ~/dev/fix REPO   # clone repos to work on together
```

## Install

```text
uv tool install -e ~/dev/mygits
mygits repos source scan ~/dev      # tell it where repos are
mygits status
```

Opening pull requests on GitHub uses the GitHub CLI `gh`, logged in.  GitLab
and Gitea/Forgejo take a token (`$GITLAB_TOKEN`, `$GITEA_TOKEN`); `mygits prs`
lists and checks your proposals on all of them.

## The model in brief

In each repo, the *upstream* remote is the canonical project and the *fork*
remote is your copy, whatever the remotes are named.  Each repo has a
*policy*: `land` (push work to upstream's default branch) or `propose` (open
a pull request).  Repos you own land and others propose, unless the config's
`[policy]` table says otherwise per org or per repo; `--override-policy`
makes a one-off exception.
Each local branch with commits upstream lacks is in a state: `local`,
`unpushed`, `pushed`, `proposed`, `merged` or `absorbed`.  Details:
[understand-the-model](docs/howtos/understand-the-model.md).

## Commands

```text
Look     status   fetch    prs {list, sync, check, clear}
Act      propose  land  sweep  run
Record   lock {save, check, restore}
Setup    dev {init}
         repos {list, show, groups, source, add, set}
         expert {remotes, rebase, branch-off, config}
         completions
Help     howto
```

Commands that work on many repos take the union of `REPO` names (`-r`),
`-g GROUP`, `-p PATH` and `-a`, and with none of those, the repos under the
current directory.  A path into a linked worktree (or a xero topic's group)
narrows a repo to that worktree's branch.  Every command takes `-h`, and a command given no arguments shows its help
(except `dev init` and those that simply report: `status`, `repos list`, `repos groups`,
`prs list`, `prs check`, `expert config`, `completions`, `howto`).

## Shell completion

```text
mygits completions                  # print code for the current shell
mygits completions -s fish          # ... for a given shell (bash, zsh, fish, powershell)
mygits completions -i               # install it where the shell finds it (bash, fish)
mygits completions -s zsh -o ~/.zfunc/_mygits
```

For zsh, put `fpath+=~/.zfunc` before `compinit` in `~/.zshrc`.  An existing
file is only overwritten with `-f/--force`.

Besides commands and options, this completes repo, group and source names,
branches of the repos selected, a repo's remotes, forge hosts and guides,
from the config in use and what is on disk (never from the network).

## Guides

Short, reproducible recipes are in [docs/howtos](docs/howtos/index.md).  They
are installed with the package: `mygits howto` lists them to pick one with
the arrow keys and ENTER (read in `$PAGER`), `mygits howto -l` just prints
the list, and `mygits howto TOPIC` shows one.

## Development

```text
uv venv && uv pip install -e . pytest && .venv/bin/pytest
```

The tests build throwaway repos and also run every sandbox how-to guide.
