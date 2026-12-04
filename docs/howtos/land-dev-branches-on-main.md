# Land development branches on main

<!-- sandbox -->

A development branch in your own repo can go straight to the default branch.
`mygits land -b BRANCH` does that in every selected repo whose policy is
*land* (by default, the repos you own) that has the branch: a fast-forward when possible, else a merge commit made without
touching any checkout.  Branches that would conflict are skipped.

In the [sandbox](try-mygits-in-a-sandbox.md):

```sh
cd $MG_SANDBOX/work/tool && git switch -q -c dev
echo feature >> README && git commit -qam "Add feature"
git push -q origin dev
cd $MG_SANDBOX
mygits land -n -b dev -a
mygits land -y -b dev -a
```

```text
REPO  BRANCH  PLAN
tool  dev     fast-forward origin/main by 1 commit
```

`-a` is safe here: repos whose policy is *propose* are skipped with a note
(to land there anyway, see [deviate-from-policy-once](deviate-from-policy-once.md)),
and repos without the branch are ignored.  Several branches (or a glob) can
be given: `-b 'phlex-*'`.  Commits made directly on `main` are pushed with
`-b main`.

The landed branch stays.  Once landed it is *absorbed*, so
[`mygits sweep`](clean-up-merged-branches.md) deletes it along with its
remote copy, once it is no longer checked out:

```sh
git -C $MG_SANDBOX/work/tool switch -q main
mygits sweep -y tool
```

```text
ok    tool dev: deleted origin/dev, local branch
```
