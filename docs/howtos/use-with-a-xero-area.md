# Use mygits with a xero area

A xero area keeps bare repos in `repos/`, one worktree per branch in
`branches/`, and Spack package repos in `extern/repos/`.  Add it as a source:

```text
mygits repos source xero ~/dune/xero
mygits repos groups
```

Its repos join groups:

- `xero`: the repos of `xero.toml`
- `spack`: the Spack package repos of `[extern.repos]`
- `topic:NAME`: the repos a topic uses, remembering the topic's ref

So per-topic work is easy to see and act on:

```text
mygits status -g topic:wcls-wires
mygits propose -n -g topic:wcls-wires
mygits lock save -g topic:wcls-wires -o wcls-wires.lock
```

Notes:

- The worktrees of a bare repo count as one repo; each branch shows its
  worktree in `mygits repos show NAME`.
- `sweep` skips branches checked out in a worktree.  Switch the topic away
  first (`xero source switch`), then sweep, then `xero gc`.
- xero bare repos often lack upstream's default branch name; mygits guesses
  it and `mygits fetch` records it.
- Keep remote names as they are (`origin` is upstream for xero).  Do not use
  `mygits expert remotes --rename` here.
