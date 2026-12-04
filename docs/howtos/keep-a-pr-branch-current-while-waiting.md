# Keep a pull request branch current while it waits

<!-- sandbox -->

While a pull request waits, keep working on the branch and push to your
fork (`mygits propose` again pushes the new commits to the open PR).  When
upstream moves on and the branch falls behind, rebase it:

In the [sandbox](try-mygits-in-a-sandbox.md):

```sh
cd $MG_SANDBOX/work/proj && git switch -q -c long-fix
echo fix > fix && git add fix && git commit -qm "Long fix" && git push -q fork long-fix
git switch -q main
cd $MG_SANDBOX && git clone -q alice/proj.git up && cd up
echo new > new && git add new && git commit -qm "Upstream moves" && git push -q origin main
cd $MG_SANDBOX
mygits fetch -a
mygits expert rebase -n -b long-fix -a
mygits expert rebase -y --push -b long-fix -a
```

```text
REPO  BRANCH    PLAN
proj  long-fix  rebase 1 commit onto origin/main (+1), force-push to fork/long-fix
```

The rebase runs in the branch's worktree if it has one (it must be clean),
else in a temporary one; on conflict it is undone and reported.  `--push`
force-pushes with a lease, so it refuses if the fork changed meanwhile.

To build against the fork while upstream decides, point your build (a xero
topic, a Spack `package_attributes: git:` setting) at the fork branch.  The
fork is a remote, so `mygits lock save` records such commits as `on = "fork"`.
