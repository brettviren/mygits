# Fix remote roles and ownership

<!-- sandbox -->

See the roles mygits detected:

```sh
mygits expert remotes -a
```

```text
REPO  POLICY   UPSTREAM  FORK  PUSH DEFAULT
proj  propose  origin    fork  -
tool  land     origin    -     -
```

When detection is wrong, pin the truth in the repo's git config:

```sh
mygits repos set proj --upstream origin --fork fork
mygits repos set tool --not-owned         # eg an org repo you cannot push to
mygits repos set tool --unset owned       # back to detection
```

`--owned` is the common fix for repos of an org you push to; listing the org
in the config's `[forge] orgs` does it for all of them.  Being owned only
means you *may* push; whether work is landed or proposed is the repo's
[policy](set-land-or-propose-policy.md).  `--default BRANCH`
names upstream's default branch when it cannot be detected (`mygits fetch`
usually finds it).

To make plain git follow the roles (fetch from upstream, `git push` to the
fork), pin them all:

```sh
mygits expert remotes -y --pin -a
git -C $MG_SANDBOX/work/proj config remote.pushDefault
```

`--rename` also renames the remotes to `upstream` and `fork`.  Do not use it
on xero areas, which expect `origin` to be upstream.
