# Deviate from a repo's policy once

<!-- sandbox -->

Policies (see [set-land-or-propose-policy](set-land-or-propose-policy.md))
cover the usual case.  For the odd exception, such as pushing a typo fix
straight to `main` of a repo that normally takes pull requests, or asking
for review of a risky change to a repo you normally push to, give
`--override-policy` to `land` or `propose`.  It applies to that one command
only.

In the [sandbox](try-mygits-in-a-sandbox.md), make your `tool` a propose
repo and commit a typo fix:

```sh
printf '[policy]\n"me/tool" = "propose"\n' >> $MYGITS_CONFIG
cd $MG_SANDBOX/work/tool && git switch -q -c typo
echo "my own project, fixed" > README && git commit -qam "Fix typo"
cd $MG_SANDBOX
mygits land -n -b typo tool
```

The policy stops it:

```text
Skipped:
tool  typo  policy is propose ([policy] me/tool); use 'mygits propose', or --override-policy to land anyway
Nothing to land.
```

Land it anyway, this once:

```sh
mygits land -y --override-policy -b typo tool
git -C $MG_SANDBOX/me/tool.git log --oneline -1 main
```

The other way round works the same: in a repo whose policy is land,
`mygits propose --override-policy -b BRANCH REPO` opens a pull request
instead.  Landing needs push access to upstream; without it the push fails
and nothing changes.
