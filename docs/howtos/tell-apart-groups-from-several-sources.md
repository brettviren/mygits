# Tell apart groups from several sources

<!-- sandbox -->

Groups a source makes itself belong to that source.  Two xero areas both
make `xero`, `spack` and maybe the same `topic:NAME`, and you may have your
own `spack` group too.  mygits keeps them apart as `GROUP@SOURCE` and lets
a plain `GROUP` mean all of them.

In the [sandbox](try-mygits-in-a-sandbox.md), make two tiny xero areas that
both have a topic `demo` (at different refs), plus your own `spack` tag:

```sh
mkarea () {   # mkarea DIR REF: a xero area with repo proj in topic demo at REF
  mkdir -p $1/repos $1/topics/demo
  git clone -q --bare alice/proj.git $1/repos/proj.git
  git -C $1/repos/proj.git tag -f $2 main >/dev/null
  echo '[repos.proj]' > $1/xero.toml
  printf '[source.proj]\nref = "%s"\n' $2 > $1/topics/demo/topic.toml
}
mkarea dune/xero v1 && mkarea wc/xero v2
mygits repos source xero dune/xero wc/xero
mygits repos source scan -g spack work/tool
mygits repos groups
```

```text
GROUP       N  SOURCES       REPOS
spack       1  config        tool
topic:demo  2  wc-xero,xero  proj@wc-xero proj@xero
xero        2  wc-xero,xero  proj@wc-xero proj@xero

Groups in yellow merge several sources; see them apart with -q and select one with -g GROUP@SOURCE.
```

The two areas' `proj` repos share a name, so both are shown as
`NAME@SOURCE`.  Your `spack` tag has nothing to do with them.  See the
groups apart, and select one:

```sh
mygits repos groups -q
mygits repos list -g topic:demo@wc-xero
mygits repos list -g topic:demo        # both, with a note saying so
mygits repos show topic:demo@xero
```

```text
note: group 'topic:demo' comes from 2 sources; using all of topic:demo@wc-xero, topic:demo@xero; give GROUP@SOURCE to pick one
```

`-s SOURCE` limits `repos groups` to one source, and `repos list -q` shows
qualified groups.  Qualifiers matter most for locks, which take the ref the
selected topic records:

```sh
mygits lock save -g topic:demo@wc-xero
```

```text
[repos."proj@wc-xero"]
ref = "v2"
...
```

Source names come from paths: the first area is `xero`, and the second
becomes `wc-xero` because `xero` was taken.  They are written into the config when sources are
added, so they do not change later.  Choose your own with `repos source
--name`.
