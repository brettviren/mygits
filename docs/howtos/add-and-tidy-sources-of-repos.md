# Add and tidy sources of repos

<!-- sandbox -->

A *source* tells mygits where repos are: a directory to scan, a myrepos
`.mrconfig`, a xero area or a Spack environment.  The
[sandbox](try-mygits-in-a-sandbox.md) config has one, scanning `work`;
remove it to start over.  Then give several paths at once; each becomes one
source, named from its path:

```sh
mygits repos source --remove scan work
mygits repos source scan work/proj work/tool
```

```text
added: scan .../work/proj as 'proj'
added: scan .../work/tool as 'tool'
wrote .../mygits.toml (2 repos in total)
```

Running the same command again changes nothing.  A source is known by its
type and path, so a rerun with new `-g` groups or options updates that entry:

```sh
mygits repos source scan work/proj work/tool
mygits repos source scan -g demo work/proj
```

```text
unchanged: scan .../work/proj as 'proj'
unchanged: scan .../work/tool as 'tool'
updated: scan .../work/proj as 'proj'
wrote .../mygits.toml (2 repos in total)
```

Sources may overlap: scanning `work` also finds `proj` and `tool`.  A repo
found by several sources is still one repo (mygits knows it by its git
directory), in the groups of all of them.  Nothing breaks.  The narrower
source just adds no repos, only its groups.  `mygits expert config` points
out overlaps, and entries repeated by hand-editing the config:

```sh
mygits repos source scan work
mygits expert config
```

```text
SOURCE  TYPE  PATH           GROUPS  REPOS
proj    scan  .../work/proj  demo    1
tool    scan  .../work/tool          1
work    scan  .../work               2

note: every repo of 'proj' is also found by 'work'; 'proj' adds only its groups
note: every repo of 'tool' is also found by 'work'; 'tool' adds only its groups
```

Drop the redundant ones (their groups go with them, so move any you want to
keep to the remaining source with `-g`):

```sh
mygits repos source --remove scan work/proj work/tool
mygits repos source scan -g demo work
```

`--name` chooses a source's name (it qualifies its groups, see
[tell-apart-groups-from-several-sources](tell-apart-groups-from-several-sources.md)).

## One config for several hosts

A config file shared between machines (eg kept in a dotfiles repo) can hold
sources that exist on only some of them.  Give such a source `hosts`, a list
of globs matched against the short and the fully qualified host name; on
other hosts it is skipped.  A source without `hosts` is used everywhere.

```toml
[[sources]]
type = "xero"
path = "~/dune/xero"
hosts = ["wcgpu0", "*.bnl.gov"]
```

`--host` writes them (and adds to those already there).  `mygits expert
config` shows this host's names and which sources it skips.  To see the
config as another host would, set `$MYGITS_HOST`:

```sh
mygits repos source scan --host 'build*' work/proj
mygits expert config                       # on a host not named build*
MYGITS_HOST=build1 mygits expert config    # as host build1 sees it
```

```text
SOURCE  TYPE  PATH           GROUPS  HOSTS   REPOS
proj    scan  .../work/proj          build*  -
...
note: 'proj' is not for this host, so it is skipped
```
