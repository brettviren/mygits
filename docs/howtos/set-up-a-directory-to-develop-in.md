# Set up a directory to develop in

<!-- sandbox -->

`mygits dev init` clones repos to work on together into one directory, and
keeps two files beside them:

- `.mrconfig` lists the clones for `mr` (myrepos).
- `.bwrap-cwd` makes the clones writable in a `bwrap-cwd` sandbox started in
  or below the directory, and also `~/.config/NAME` of each repo `NAME` that
  has one.

```text
mygits dev init -d ~/dev/fixes mytool WireCell/wire-cell-toolkit
```

A repo is given as

| form         | which repo                                          |
|--------------|-----------------------------------------------------|
| `NAME`       | yours on GitHub                                     |
| `OWNER/NAME` | anyone's on GitHub                                  |
| a git URL    | any; a local path starts with `/`, `./`, `../` or `~` |

GitHub repos are cloned with ssh.  Without `-d` the current directory is
used, and without repos only the two files are made.

In the [sandbox](try-mygits-in-a-sandbox.md), local paths stand in for
GitHub, and `HOME` is set so that your own is not touched:

```sh
mkdir -p .config/tool
HOME=$PWD mygits dev init -d fixes ./me/tool.git
cat fixes/.mrconfig fixes/.bwrap-cwd
```

```text
wrote fixes/.mrconfig
wrote fixes/.bwrap-cwd
ok    tool: cloned
added to fixes/.mrconfig
added to fixes/.bwrap-cwd
```

Run it again to add repos.  Clones already there are left as they are, and
the files are only added to, so your own edits stay:

```sh
HOME=$PWD mygits dev init -d fixes ./me/tool.git ./alice/proj.git
test "$(grep -c '^\[' fixes/.mrconfig)" = 2
```

```text
ok    tool: already there
ok    proj: cloned
added to fixes/.mrconfig
added to fixes/.bwrap-cwd
```

## Directories outside your home

`mr` limits what a `.mrconfig` may do unless it is `~/.mrconfig` or is listed
in `~/.mrtrust`.  If the directory is really outside `$HOME`, for instance
because `~/dev` is a symlink to another partition, `dev init` lists its
`.mrconfig` there.

## Have mygits know the clones

If no source in your config covers the directory yet, add its `.mrconfig`:

```text
mygits repos source mrconfig ~/dev/fixes/.mrconfig
```
