# See which work is not yet upstream

<!-- sandbox -->

Set up the [sandbox](try-mygits-in-a-sandbox.md), then make some work: a fix
in the contributed repo and a commit straight on `main` of the owned one.

```sh
cd $MG_SANDBOX/work/proj && git switch -q -c fix-typo
echo fixed > README && git commit -qam "Fix typo"
cd $MG_SANDBOX/work/tool && echo more >> README && git commit -qam "Add more"
cd $MG_SANDBOX
mygits status
```

```text
REPO  KIND     BRANCH    STATE  +/-    PUSHED TO  NOTES
proj  contrib  fix-typo  local  +1/-0  -
tool  owned    main      local  +1/-0  -

Next:
  propose fixes to contributed repos:  mygits propose proj
  land 'main' on owned upstreams:  mygits land -b main tool
```

The **Next** lines name the command that moves each piece of work on.

Narrow the view:

```sh
mygits status -s local             # only branches in state local
mygits status -k contributed       # only contributed repos
mygits status proj                 # one repo (a glob, or '.' for the one you are in)
mygits status -l                   # everything, including clean branches
```

States reflect what was last fetched.  Use `mygits status --fetch` to fetch
first, and `--prs` to ask GitHub about pull requests (which also finds PRs
you opened by hand).  `--json` gives the full data for scripts.
