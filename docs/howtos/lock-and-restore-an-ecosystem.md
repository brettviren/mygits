# Lock and restore the exact versions of many repos

<!-- sandbox -->

A *lock file* records the commit of each repo in a set: a release of an
ecosystem of repos.  Each entry says whether the commit can be fetched from
upstream, only from your fork (it needs your fork to reproduce), or only
from this machine (not reproducible; mygits warns).

In the [sandbox](try-mygits-in-a-sandbox.md):

```sh
mygits lock save -a -o eco.lock
cat eco.lock
mygits lock check eco.lock
mygits lock restore eco.lock restored
ls restored
```

```text
[repos.proj]
url = "/tmp/mygits-sandbox/alice/proj.git"
ref = "main"
commit = "3f1c..."
on = "upstream"
```

`lock check` exits 1 when a repo moved away from its locked commit or the
commit is on no remote.  `lock restore` clones each repo into the directory
and checks out the commit (detached), borrowing objects from your local
copies.  It never touches your own repos.

For a release, commit the lock file next to the build description (eg the
`spack.yaml`) in a small "ecosystem" repo and tag it.  The ref locked for a
repo is its checkout's branch, or for a xero topic selected with
`-g topic:NAME`, the topic's ref.  See
[manage-spack-package-repos](manage-spack-package-repos.md).
