# Tag repos with groups

<!-- sandbox -->

Groups select repos (`-g GROUP`) and act as tags: a repo may be in any
number of them, and groups from every place that puts it in one add up.
Three ways to tag:

```sh
mygits repos source scan -g mine -g demo work      # every repo the source finds
cat >> $MYGITS_CONFIG <<'TOML'
[groups]
tools = ["tool*"]                                  # repo name globs
TOML
mygits repos groups
```

```text
GROUP  N  SOURCES  REPOS
demo   2  config   proj tool
mine   2  config   proj tool
tools  1  config   tool
```

The same directory may also sit in two sources with different groups, for
example a broad scan tagged `mine` and a narrow one tagged `special`.  The repo
is in both groups.  That is intended, though `mygits expert config` notes
the overlap; giving the broad source both tags is simpler.

`mygits repos add -g GROUP PATH` tags one repo.  Then use the groups:

```sh
mygits status -g tools
mygits repos show demo          # a group works where a repo name is expected here
```

The groups you choose belong to `config` (shown as `tools@config` with
`-q`).  The groups that sources make themselves, such as xero's
`topic:NAME`, belong to the source; see
[tell-apart-groups-from-several-sources](tell-apart-groups-from-several-sources.md).
