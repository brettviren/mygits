# Manage Spack package repos

Spack package repos are git repos like any other, so mygits handles the
generic part: what changed locally, getting fixes upstream, cleanup, locks.

**Find them.**  Add the environment's manifest as a source; its repos join
group `spack`:

```text
mygits repos source spack ~/dune/xero/extern/envs/gcc15/spack.yaml
mygits status -g spack --fetch
```

**Recipe fixes.**  Fix a recipe on a branch, then `mygits propose -g spack`.
To keep building while the pull request waits, prefer an *overlay* repo of
your own, listed first in `repos:`.  Copy the fixed `package.py` there; it
shadows the upstream one at once.  When `mygits status` shows the upstream
branch merged or absorbed, delete the copy from the overlay and
`mygits sweep`.  One overlay avoids keeping a fork of every upstream package
repo.

**Upstream changes.**  `mygits status -g spack -l --fetch` shows how far
behind each repo is (the `-N`).  To see which package versions changed
between two refs, Spack itself has
`spack repo show-version-updates NAMESPACE FROM TO`.

**Ecosystem versions.**  Two layers:

1. Spack package repos: Spack 1.x accepts git repos with pinned commits in
   `spack.yaml`, so the manifest can lock them itself:

   ```yaml
   spack:
     repos:
       wirecell:
         git: https://github.com/WireCell/wire-cell-spack.git
         commit: fb106af...
   ```

   `mygits lock save -g spack` prints the commit of each; copy them in.
2. Sources built from forks: give the fork version a name in your overlay,
   eg `version("1.2.3-fix", commit="...", git="<fork url>")`, so the release
   says plainly that it uses a fork.

Commit the `spack.yaml`, `spack.lock` and a `mygits lock save` of the
source repos to a small ecosystem repo and tag it.
