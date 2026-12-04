# Select which repos a command works on

<!-- sandbox -->

Commands that work on a set of repos (`status`, `repos list`, `fetch`,
`propose`, `land`, `sweep`, `run`, `lock save`, ...) take these selectors,
each repeatable.  They combine as a union:

| selector               | selects                                               |
|------------------------|-------------------------------------------------------|
| `REPO` or `-r REPO`    | repos whose name matches the glob, or that hold a path |
| `-g GROUP`             | the repos of a group (`GROUP@SOURCE` for one source's) |
| `-p PATH`              | repos with a checkout, worktree or git dir under PATH, or holding PATH |
| `-a`                   | every repo mygits knows                               |

With none of them, a command works on the repos under the current
directory, or the repo holding it.  So where you stand is the default scope.

In the [sandbox](try-mygits-in-a-sandbox.md):

```sh
cd $MG_SANDBOX && mygits repos list            # both repos are under here
cd $MG_SANDBOX/work/tool && mygits repos list  # just tool, which holds the cwd
cd $MG_SANDBOX/alice && mygits repos list -a   # here none are under the cwd: -a for all
mygits repos list -p $MG_SANDBOX/work/proj -r tool   # union: proj and tool
```

```text
REPO  POLICY   UPSTREAM           FORK          DEFAULT  GROUPS
proj  propose  origin:alice/proj  fork:me/proj  main
tool  land     origin:me/tool     -             main
```

Paths are followed through symlinks found a few levels under them.  That
matters for xero areas, where a topic's `source/NAME` links to a worktree
elsewhere, so running `mygits status` in `topics/NAME` shows the work of
that topic's repos:

```sh
mkdir -p $MG_SANDBOX/topic/source
ln -s $MG_SANDBOX/work/proj $MG_SANDBOX/topic/source/proj
cd $MG_SANDBOX/topic && mygits repos list
```

```text
REPO  POLICY   UPSTREAM           FORK          DEFAULT  GROUPS
proj  propose  origin:alice/proj  fork:me/proj  main
```

## Repos or worktrees

A repo with linked worktrees can be selected whole or in part.  A path
inside a linked worktree, or one with linked worktrees under it, selects
only those worktrees and the branches they have checked out; the repo's
other branches are left out.  The repo's git dir or main checkout, its name,
a group (other than a xero topic's) and `-a` select all of it.  Of several
selectors, the widest wins.

```sh
cd $MG_SANDBOX/work/proj
git worktree add -q -b feat $MG_SANDBOX/wts/feat
git branch idea
cd $MG_SANDBOX/wts/feat && echo f > f.txt && git add f.txt && git commit -qm feat
mygits status -l                       # in the worktree: just feat
mygits status -l proj                  # by name: all of proj's branches
```

```text
REPO  POLICY   BRANCH  STATE  +/-    PUSHED TO  GROUPS  NOTES
proj  propose  feat    local  +1/-0  -          -

Next:
  propose fixes as pull requests:  mygits propose -p .
REPO  POLICY   BRANCH  STATE  +/-    PUSHED TO  GROUPS  NOTES
proj  propose  feat    local     +1/-0  -          -
proj  propose  idea    absorbed  +0/-0  -          -
proj  propose  main    clean     +0/-0  fork/main  -

Next:
  propose fixes as pull requests:  mygits propose proj
  delete branches upstream has:  mygits sweep proj
```

The hints repeat a narrowing selection (`-p .`), so `propose` acts on the
same branches `status` showed.  `mygits repos show -p PATH` lists the
repo's worktrees and marks the selected ones `*`.

A xero topic group selects the same way: `-g topic:NAME` and `-p
topics/NAME` both give each repo's branch that the topic links to, not
every branch of a repo several topics share.

If nothing matches, the command says so rather than doing nothing silently.
