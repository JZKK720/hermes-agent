---
title: "Create Pull Request — Use to create a GitHub pull request for existing changes"
sidebar_label: "Create Pull Request"
description: "Use to create a GitHub pull request for existing changes"
---

<!-- This page is auto-generated from the skill's SKILL.md by apps/docs/scripts/generate-skill-docs.py. Edit the source SKILL.md, not this page. -->

# Create Pull Request

Use to create a GitHub pull request for existing changes.

## Skill metadata

| | |
|---|---|
| Source | Bundled (installed by default) |
| Path | `skills/software-development/create-pull-request` |
| Version | `1.0.0` |
| Author | Hermes Agent (adapted from oz-skills) |
| License | MIT |
| Platforms | linux, macos, windows |
| Tags | `GitHub`, `PR`, `pull-request`, `git`, `collaboration` |
| Related skills | [`github`](../../bundled/software-development/software-development-github.md), [`gstack-review`](../../bundled/software-development/software-development-gstack-review.md), [`ci-fix`](../../bundled/software-development/software-development-ci-fix.md) |

## Reference: full SKILL.md

:::info
The following is the complete skill definition that Hermes loads when this skill is triggered. This is what the agent sees as instructions when the skill is active.
:::

# Create Pull Request

Create a GitHub pull request following project conventions.

## Prerequisites

```bash
gh auth status
```

## Workflow

### 1. Assess Current State

```bash
git status --short --branch
git log --oneline origin/main..HEAD
git diff --stat origin/main..HEAD
```

### 2. Determine PR Details

- **Title**: conventional commit format (`feat:`, `fix:`, `docs:`, `chore:`) followed by short description
- **Body**: what changed, why, testing notes, screenshots if UI change
- **Base branch**: `main` (or project default)
- **Draft**: set draft if WIP, tests failing, or awaiting feedback

### 3. Push and Create

```bash
git push -u origin HEAD
gh pr create \
  --title "feat: add user authentication" \
  --body "## What changed
- Added login/signup endpoints
- Added JWT token handling
- Added password hashing with bcrypt

## Testing
- [x] Unit tests pass
- [x] Integration tests pass
- [x] Manual testing complete

## Screenshots
[if applicable]" \
  --base main
```

### 4. Post-Creation

- Add labels if applicable
- Request reviewers
- Link related issues with `Closes #123`
- Monitor CI status

## PR Template

If the repo has a `.github/PULL_REQUEST_TEMPLATE.md`, follow it. Otherwise:

```markdown
## What changed

[Brief description]

## Why

[Context and motivation]

## Testing

- [ ] Unit tests pass
- [ ] Integration tests pass
- [ ] Manual testing complete

## Screenshots (if UI change)

[before/after]

## Checklist

- [ ] Tests added/updated
- [ ] Documentation updated
- [ ] Breaking changes documented
```

## Hermes Integration

- Use `terminal` for all `gh` and `git` commands
- Use `read_file` to check PR templates and conventions
- Combine with `gstack-review` for pre-PR review
- Combine with `verification-loop` for pre-push quality gates
- Combine with `ci-fix` if CI fails after PR creation
