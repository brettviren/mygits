# See which work is not yet upstream

<!-- sandbox -->

Set up the [sandbox](try-mygits-in-a-sandbox.md), then make some work: a fix
in `proj` (someone else's: policy *propose*) and a commit straight on `main`
of `tool` (yours: policy *land*).

```sh
cd $MG_SANDBOX/work/proj && git switch -q -c fix-typo
echo fixed > README && git commit -qam "Fix typo"
cd $MG_SANDBOX/work/tool && echo more >> README && git commit -qam "Add more"
cd $MG_SANDBOX
mygits status
```

```text
REPO  POLICY   BRANCH    STATE  +/-    PUSHED TO  GROUPS  NOTES
proj  propose  fix-typo  local  +1/-0  -          -
tool  land     main      local  +1/-0  -          -

Next:
  propose fixes as pull requests:  mygits propose proj
  land 'main' on upstream:  mygits land -b main tool
```

The **Next** lines name the command that moves each piece of work on.

Narrow the view:

```sh
mygits status -s local             # only branches in state local
mygits status --policy propose     # only repos whose policy is propose
mygits status proj                 # one repo (a glob, or '.' for the one you are in)
mygits status -l                   # everything, including clean branches
```

States reflect what was last fetched.  Use `mygits status --fetch` to fetch
first, and `--prs` to sync your pull and merge requests from the forges
(which also finds those you opened by hand; see
[track-proposals-across-forges](track-proposals-across-forges.md)).  `--json` gives the full data for scripts.
