# Open pull requests for local fixes across many repos

<!-- sandbox -->

For every branch with work upstream lacks, in repos whose policy is
*propose*, `mygits propose` pushes it to your fork (making the fork on the
forge if needed; or to upstream itself if you may push there) and opens a
pull request (a merge request on GitLab) against upstream's default branch.
GitHub, GitLab and Gitea/Forgejo are supported; see
[track-proposals-across-forges](track-proposals-across-forges.md).  It shows
the plan and asks first.

In the [sandbox](try-mygits-in-a-sandbox.md):

```sh
cd $MG_SANDBOX/work/proj && git switch -q -c fix-typo
echo fixed > README && git commit -qam "Fix typo"
cd $MG_SANDBOX
mygits propose -n -a         # show the plan only
mygits propose -y -a         # do it
```

The sandbox upstream is not on GitHub, so mygits writes `git format-patch`
files instead (under `~/.cache/mygits/patches/REPO/BRANCH/`) to send by
other means.  For a GitHub upstream the plan reads like:

```text
REPO         BRANCH               PLAN
dunesw       fdvd-multisim        push to (new fork), open PR to DUNE/dunesw develop
larwirecell  features/wcls-wires  push to mine, open PR to LArSoft/larwirecell develop
```

Details:

- The title is the commit subject (one commit) or the branch name; the body
  is the commit message or the list of commits.  Override with `--title`
  and `--body`, and use `--draft` for draft PRs.
- A branch already on upstream (you may push there) gets a PR from that
  branch, without a fork.
- The PR URL is kept in the repo's git config, so `mygits status` shows it
  and later `propose` runs only push new commits to it.
- Branches matching `[branches] ignore` (default `*backup*`, `*pre-rebase*`,
  `wip/*`, `tmp/*`) are passed over unless named with `-b`.
- Commits made on the default branch must first move to a branch; see
  [move-commits-off-the-default-branch](move-commits-off-the-default-branch.md).
