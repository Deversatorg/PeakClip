---
name: trigger-commit
description: Use when the user explicitly requests a commit (e.g. "save progress", "make commit"). Automates validation, formatting, conventional commit message generation, and pushing.
---

# Trigger Commit Workflow

## Overview
This skill is triggered ONLY when the user explicitly requests a commit. It ensures code quality gates are met, formats the code, generates a Conventional Commit message, stages and commits changes, and pushes to remote.

## Execution Steps

### 1. Verification & Quality Gates
- Check if there are any active syntax errors or lint warnings in the codebase.
- Run project-specific formatters (e.g. `npm run format`, `dart format .`, `black .`, `ruff format` depending on language).

### 2. Stage Changes
```bash
git add .
```

### 3. Generate Commit Message
- Use **Conventional Commits** format: `<type>(<scope>): <description>`
- Types:
  - `feat`: A new feature
  - `fix`: A bug fix
  - `docs`: Documentation changes
  - `style`: Formatting, missing semi-colons, etc.
  - `refactor`: Refactoring code
  - `test`: Adding missing tests
  - `chore`: Maintenance tasks
- Scope: The specific module or component altered (e.g., `ui`, `auth`, `db`, `api`).
- Keep description concise and in present tense.

### 4. Commit and Push
```bash
git commit -m "<message>"
git push
```

### 5. Report to User
Report the commit hash and message to the user.
