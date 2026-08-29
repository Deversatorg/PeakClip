---
name: finish-feature
description: Use when a feature is complete and ready to be merged into the main branch. Automates verification, pulling main, merging/rebasing, pushing, and cleaning up the git worktree.
---

# Finish Feature & Merge Workflow

## Overview
Use this skill when work on a feature branch (often within a git worktree) is fully complete and approved. It handles clean integration back into the main branch and environment cleanup.

## Execution Steps

### 1. Final Baseline Check
- Run the test suite on the feature branch. Ensure all tests pass.

### 2. Prepare Main Branch
- Go to the main branch (e.g., `main` or `master`) and pull the latest changes:
```bash
git checkout main
git pull origin main
```

### 3. Merge or Rebase Feature Branch
- Merge the feature branch into main:
```bash
git merge <feature-branch> --no-ff
# Or rebase if preferred by the repository conventions
```
- Resolve any merge conflicts if they arise.

### 4. Push to Remote
```bash
git push origin main
```

### 5. Clean up Worktree & Branch
- Delete the local feature branch and remote tracking branch:
```bash
git branch -d <feature-branch>
git push origin --delete <feature-branch>
```
- If this was a git worktree, remove it:
```bash
git worktree remove <worktree-path>
git worktree prune
```

### 6. Report Success
Confirm that the feature is merged, pushed, and the workspace is clean.
