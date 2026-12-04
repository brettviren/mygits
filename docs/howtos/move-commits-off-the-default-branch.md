# Move commits off the default branch

<!-- sandbox -->

Commits made directly on `main` of a repo whose policy is *propose* cannot be proposed
as they are: a pull request needs a branch.  `mygits status` points this
out.  `mygits expert branch-off NEW` moves the commits to a new branch and
puts `main` back to upstream's.  A checkout of `main` switches to the new
branch, keeping its files as they are.

In the [sandbox](try-mygits-in-a-sandbox.md):

```sh
cd $MG_SANDBOX/work/proj && echo oops > README && git commit -qam "Fix on main"
cd $MG_SANDBOX
mygits status
mygits expert branch-off -y readme-fix proj
mygits propose -y -b readme-fix proj
```

```text
REPO  POLICY   BRANCH  STATE     +/-    PUSHED TO  GROUPS  NOTES
proj  propose  main    unpushed  +1/-0  fork/main  -

Next:
  move commits off a default branch:  mygits expert branch-off NEW proj
```

Where the policy is *land*, commits on `main` are simply landed: `mygits land -b main`.
