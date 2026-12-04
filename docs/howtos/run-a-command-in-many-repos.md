# Run a command in many repos

<!-- sandbox -->

`mygits run` is the "for loop over repos" that myrepos provides.  Select
repos with `-r`, `-g` or `-a` *before* the command:

```sh
mygits run -a git log -1 --oneline
mygits run -r 'pro*' 'git status -s | wc -l'
mygits run -q -a 'git log --oneline $MYGITS_BASE..HEAD'
```

One argument is run by the shell, so pipes and variables work.  Each command
runs in the repo's checkout (or bare git dir) with `MYGITS_REPO`,
`MYGITS_UPSTREAM`, `MYGITS_FORK`, `MYGITS_DEFAULT` and `MYGITS_BASE` set.
`-q` hides repos where the command printed nothing.  Output is grouped per
repo; the exit status is 1 if any command failed.
