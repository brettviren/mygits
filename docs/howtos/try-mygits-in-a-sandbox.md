# Try mygits in a sandbox

Make a throwaway set of repos to try mygits (and to reproduce the other
guides) without touching your own.  Everything is local; no network.

The sandbox has:

- `alice/proj.git`: someone else's project (upstream).
- `me/proj.git`: your fork of it.
- `me/tool.git`: your own project.
- `work/proj`: a clone of `alice/proj.git` with the fork added as remote `fork`.
- `work/tool`: a clone of `me/tool.git`.

`MYGITS_USER=me` tells mygits that `me` is your account, so `tool` is
*owned* (its work is landed) and `proj` is not (its work is proposed).  `MYGITS_CONFIG` keeps the sandbox
config away from your real one.

```sh
: ${MG_SANDBOX:=/tmp/mygits-sandbox}
rm -rf "$MG_SANDBOX" && mkdir -p "$MG_SANDBOX" && cd "$MG_SANDBOX"
export MYGITS_USER=me MYGITS_CONFIG=$MG_SANDBOX/mygits.toml
mkrepo () {   # a bare repo $1 with one commit on main
  git init -q -b main seed && echo "$2" > seed/README &&
  git -C seed add README && git -C seed commit -qm init &&
  git clone -q --bare seed "$1" && rm -rf seed
}
mkdir alice me work
mkrepo alice/proj.git "someone else's project"
git clone -q --bare alice/proj.git me/proj.git
mkrepo me/tool.git "my own project"
git clone -q "$PWD/alice/proj.git" work/proj
git -C work/proj remote add fork "$PWD/me/proj.git"
git -C work/proj fetch -q fork
git clone -q "$PWD/me/tool.git" work/tool
mygits repos source scan work
mygits repos list
```

The last command shows:

```text
REPO  POLICY   UPSTREAM           FORK          DEFAULT  GROUPS
proj  propose  origin:alice/proj  fork:me/proj  main
tool  land     origin:me/tool     -             main
```

To come back to the sandbox in a new shell, repeat the `cd` and `export`
lines.  Remove it with `rm -rf /tmp/mygits-sandbox`.
