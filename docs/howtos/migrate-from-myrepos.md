# Use mygits alongside, or instead of, myrepos

mygits reads a myrepos `.mrconfig` as a source, so both can work on the same
set of repos:

```text
mygits repos source mrconfig ~/.mrconfig
mygits status
```

| myrepos           | mygits                                   |
|-------------------|------------------------------------------|
| `mr status`       | `mygits status` (work states, not file changes; add `-l` for all) |
| `mr update`       | `mygits fetch -a` (fetch only; nothing is merged) |
| `mr run CMD`      | `mygits run -a CMD`                      |
| `mr checkout`     | `mygits lock restore LOCK DIR`           |
| custom `.mrconfig` commands | `mygits run -a '...'`, or the lifecycle commands |

mygits does not check repos out from a config; myrepos keeps that job, or
use a lock file.  `mygits dev init` clones repos and writes a `.mrconfig` for
them, see [set-up-a-directory-to-develop-in](set-up-a-directory-to-develop-in.md).
