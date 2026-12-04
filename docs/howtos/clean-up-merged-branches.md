# Clean up branches upstream already has

<!-- sandbox -->

Once upstream has a branch's changes (merged, rebased, cherry-picked or
squash-merged) the branch is *absorbed*, or *merged* when its pull request
was.  `mygits sweep` deletes such branches, and their copies on your fork.

In the [sandbox](try-mygits-in-a-sandbox.md), make a branch on the fork that
upstream then squash-merges:

```sh
cd $MG_SANDBOX/work/proj && git switch -q -c done
echo a > a && echo b > b && git add a b && git commit -qm "a" && git push -q fork done
git switch -q main
cd $MG_SANDBOX && git clone -q alice/proj.git up && cd up
echo a > a && echo b > b && git add a b && git commit -qm "Squashed" && git push -q origin main
cd $MG_SANDBOX
mygits sweep -n --fetch -a
mygits sweep -y -a
```

```text
REPO  BRANCH  PLAN
proj  done    delete branch, remote fork/done
```

Notes:

- `--fetch` fetches first, so lately merged work is seen; `--prs` syncs the
  cache of your pull and merge requests, to see which were merged.
- A branch checked out in a worktree is skipped.  `--worktrees` removes clean
  worktrees too, except one a xero topic links to: mygits never breaks a
  topic.  Point the topic elsewhere first (`status` names the command, eg
  `xero source switch -t TOPIC NAME master`), then sweep; `xero gc` removes
  worktrees no topic uses.
- `--local-only` keeps the remote copies.  Copies on someone else's
  upstream are never deleted.
- Default branches are never deleted.
