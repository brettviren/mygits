# Fetch all repos

<!-- sandbox -->

Fetch the upstream and fork remotes of every repo, in parallel:

```sh
mygits fetch -a
```

Select fewer with names, globs or groups (`mygits fetch -g 'topic:*'`), add
remotes beyond upstream and fork with `--all-remotes`, or change the
parallelism with `mygits -j 16 fetch -a`.  Fetching never changes a local
branch.  It also records upstream's default branch when that was only
guessed before.
