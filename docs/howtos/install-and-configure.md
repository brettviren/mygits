# Install and configure mygits

Install as a uv tool from a source checkout:

```text
uv tool install -e ~/dev/mygits
mygits -h
```

Tell mygits where your repos are by adding *sources* to its config file,
`~/.config/mygits/config.toml` (or a `mygits.toml` in or above the current
directory, or the file named by `--config` / `$MYGITS_CONFIG`):

```text
mygits repos source scan ~/dev                 # every repo under ~/dev
mygits repos source mrconfig ~/.mrconfig       # the repos myrepos knows
mygits repos source xero ~/dune/xero           # a xero area
mygits repos source spack ~/dune/xero/extern/envs/gcc15/spack.yaml
mygits repos add ~/src/one-off                 # a single repo
mygits repos list
```

A repo found by several sources is listed once.  Check what was found and
how many repos each source gives:

```text
mygits expert config
mygits repos groups
```

Then edit the config for what detection cannot know:

```toml
[forge]
users = ["brettviren"]     # your accounts (default: the gh login)
orgs = ["WireCell"]        # orgs whose repos you may push to

[policy]                   # land (push to main) or propose (pull request)
WireCell = "propose"                   # per org (owned repos default to land)
"WireCell/wire-cell-spack" = "land"    # per repo, beats the org

[branches]
ignore = ["*backup*", "*pre-rebase*", "wip/*"]   # never proposed unless named

[groups]
phlex = ["*phlex*"]        # name globs
```

Proposing to GitHub needs the GitHub CLI, logged in: `gh auth status`.  For
GitLab and Gitea/Forgejo, give a token; see
[track-proposals-across-forges](track-proposals-across-forges.md).
