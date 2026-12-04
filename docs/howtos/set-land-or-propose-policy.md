# Set land or propose policy per org and repo

<!-- sandbox -->

Each repo's *policy* says how your work reaches upstream's default branch:

- `land`: push it there yourself (`mygits land`).
- `propose`: open a pull request for review (`mygits propose`).

By default repos you own (yours, or an org in `[forge] orgs`) land and
others propose.  Real projects differ: an org may want every change reviewed
while one of its repos is a rolling release you push to directly.  The
config's `[policy]` table says so, keyed by upstream `owner` or
`owner/name` (globs allowed; `owner/name` beats `owner`).

In the [sandbox](try-mygits-in-a-sandbox.md), say `alice` is a team org you
may push to that reviews everything, and your own `tool` should get reviews
too:

```sh
cat >> $MYGITS_CONFIG <<'TOML'
[forge]
orgs = ["alice"]            # you may push to alice's repos

[policy]
alice = "propose"           # but alice's repos take changes by pull request
"me/tool" = "propose"       # and so, for now, does this one of yours
TOML
mygits repos list
mygits repos show tool
```

```text
REPO  POLICY   UPSTREAM           FORK          DEFAULT  GROUPS
proj  propose  origin:alice/proj  fork:me/proj  main
tool  propose  origin:me/tool     -             main
...
policy         propose (from [policy] me/tool)
owned          yes: you may push upstream
```

Since you may push to `alice/proj`, a new branch there is proposed from a
branch pushed to upstream itself; one already on your fork stays there.

A setting in the repo's own git config beats `[policy]`, which is handy for
a checkout that should differ from the team-wide config:

```sh
mygits repos set tool --policy land
mygits repos show tool | grep policy
mygits repos set tool --unset policy      # back to [policy]
```

For a single exception without changing any setting, see
[deviate-from-policy-once](deviate-from-policy-once.md).
