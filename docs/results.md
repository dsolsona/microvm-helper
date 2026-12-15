# Review a worker's changes

A worker starts with your local edits. If you started from a dirty checkout,
its commits and patch may include those edits too. Review them before merging.

## Collect without GitHub credentials

Quit Codex and close guest tmux or Tern sessions. On the host, run
`microvm collect api`. Collection may boot a stopped VM. It refuses to run
if a session is active or its state cannot be determined.

In the original host repository, set `result` to the printed directory
**plus** `/workspace`. Use the corresponding folder for each extra repository.

```sh
result=/absolute/path/to/results.XXXXXX/workspace
cat "$result/status.txt"
git bundle verify "$result/repo.bundle"
git bundle list-heads "$result/repo.bundle"
git fetch --no-tags "$result/repo.bundle" HEAD
git log --oneline HEAD..FETCH_HEAD
git diff --stat HEAD...FETCH_HEAD
git worktree add -b review/api ../review-api FETCH_HEAD
```

This creates a local review branch and a sibling checkout. Choose unused
names for both. The bundle's `HEAD` is the task worktree's commit at collection
time (`head.txt`). The starting commit is recorded in `base.txt`.

## Check uncommitted work

From the original host repository, review any tracked changes and list the
untracked files separately. The patch is relative to the collected commit.

```sh
if test -s "$result/changes.patch"; then
    git -C ../review-api apply --check "$result/changes.patch"
    git -C ../review-api apply --stat "$result/changes.patch"
    less "$result/changes.patch"
fi
tar -tzf "$result/untracked.tar.gz"
```

If you want the reviewed patch, run
`git -C ../review-api apply "$result/changes.patch"`. Inspect archive entries
before extracting into an empty temporary directory. Copy only the files
you need. Commit any changes you want to keep on `review/api`.

Review and test the branch. If the original checkout is clean and its branch
can fast-forward, run `git merge --ff-only review/api` there. If the histories
diverged, review the differences and use your normal integration workflow.

**Save any results you still need outside the worker directory before deleting
the worker.** Deletion also removes local collections.

## Open a pull request from the worker

If the guest has an authenticated GitHub CLI, a GitHub origin and permission
to publish, you can skip collection for committed work. Check the branch,
remote and commits inside the guest's task worktree before pushing.

```sh
cd /home/dev/workspace/.worktrees/codex
git status
git remote -v
git log -1 --oneline
```

When ready to publish, run these in that same worktree.

```sh
git push -u origin HEAD
gh pr create --fill
```

A pull request includes only pushed commits. See [login transfer](security.md#login-transfer)
for the scope of credentials copied into the VM.

[Back to the README](../README.md)
