# Contributing

## Branches and merges

| PR | Merge type | Title |
|---|---|---|
| feature branch → `develop` | Squash | Conventional Commit, e.g. `feat(search): add domain filter` |
| `develop` → `main` (release) | Squash | Conventional Commit; **decides the version bump** |

A `PR title` check fails any PR into `develop` or `main` whose title is not
`<type>[(scope)][!]: <description>` with `type` one of `feat`, `fix`, `perf`,
`refactor`, `docs`, `test`, `ci`, `build`, `chore`, `style`, `revert`.

## Releases

Merging a PR into `main` runs `.github/workflows/release.yml`. The release
PR's title picks the bump:

| Title | Bump | Example |
|---|---|---|
| `<type>!: …` or contains `BREAKING CHANGE` | major | `feat!: drop Python 3.10` |
| `feat: …` | minor | `feat: entry-point arguments` |
| `fix: …`, `perf: …` | patch | `fix: env build error not cleared` |
| any other type | no release | `docs: refresh guide` |

On a release the workflow:

1. Bumps `version` in `pyproject.toml` and `__version__` in
   `src/mism_registry/_version.py`, and commits `chore(release): vX.Y.Z` to `main`.
2. Tags `vX.Y.Z` and creates a GitHub release with generated notes.
3. Merges the release back into `develop` so the branches stay in sync.

The version comes from `pyproject.toml`, so never edit it by hand.

**Back-merge conflict:** the release still succeeds and the job logs a warning.
Fix it locally:

```bash
git checkout develop && git pull
git merge --no-ff origin/main
git push origin develop
```

**Tag already exists:** the push is atomic, so neither `main` nor the tag
changed. Delete the stray tag or bump past it, then re-run the job.

The release scripts are tested in `tests/test_release_version.py`.
