"""Semver release helper driven by Conventional Commit PR titles.

Used by .github/workflows/release.yml and .github/workflows/pr-title.yml.
Stdlib only so it runs on the runner's system Python without installs.

Usage:
    python .github/scripts/release_version.py check "<pr title>"
        Exit 1 if the title is not a Conventional Commit.
    python .github/scripts/release_version.py bump "<pr title>"
        Compute the bump from the title. If it triggers a release, rewrite the
        version in pyproject.toml and src/mism_registry/_version.py and emit
        ``version=X.Y.Z`` to $GITHUB_OUTPUT; otherwise emit ``version=``.

Title -> bump:
    <type>!: ...  or "BREAKING CHANGE" anywhere  -> major
    feat: ...                                    -> minor
    fix: ... / perf: ...                         -> patch
    any other allowed type                       -> no release
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

# Repo root = two levels above .github/scripts/.
ROOT = Path(__file__).resolve().parents[2]
PYPROJECT = ROOT / "pyproject.toml"
VERSION_PY = ROOT / "src" / "mism_registry" / "_version.py"

# Every Conventional Commit type we accept in a PR title.
ALLOWED_TYPES = frozenset(
    {"feat", "fix", "perf", "refactor", "docs", "test", "ci", "build", "chore", "style", "revert"}
)

# type, optional (scope), optional "!", then ": " and a non-space description.
TITLE_RE = re.compile(r"^(?P<type>[a-z]+)(?:\([^)]*\))?(?P<bang>!)?: \S")

# Version lines rewritten on release. ponytail: first `version = "..."` line in
# pyproject.toml is [project].version today; switch to tomllib if that changes.
PYPROJECT_RE = re.compile(r'^version = "[^"]*"', re.M)
VERSION_PY_RE = re.compile(r'^__version__ = "[^"]*"', re.M)
SEMVER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")


def is_conventional(title: str) -> bool:
    """True if the title starts with an allowed Conventional Commit type."""
    match = TITLE_RE.match(title.strip())
    return match is not None and match.group("type") in ALLOWED_TYPES


def bump_from_title(title: str) -> str | None:
    """Map a PR title to "major" / "minor" / "patch", or None for no release."""
    title = title.strip()
    match = TITLE_RE.match(title)
    if not match or match.group("type") not in ALLOWED_TYPES:
        return None
    if match.group("bang") or "BREAKING CHANGE" in title:
        return "major"
    if match.group("type") == "feat":
        return "minor"
    if match.group("type") in ("fix", "perf"):
        return "patch"
    return None


def next_version(current: str, bump: str) -> str:
    """Apply a semver bump to X.Y.Z, resetting the lower components."""
    match = SEMVER_RE.match(current)
    if not match:
        raise ValueError(f"Not a plain X.Y.Z version: {current!r}")
    major, minor, patch = (int(part) for part in match.groups())
    if bump == "major":
        return f"{major + 1}.0.0"
    if bump == "minor":
        return f"{major}.{minor + 1}.0"
    if bump == "patch":
        return f"{major}.{minor}.{patch + 1}"
    raise ValueError(f"Unknown bump: {bump!r}")


def read_version(pyproject: Path | None = None) -> str:
    """Read the current package version from pyproject.toml."""
    pyproject = pyproject or PYPROJECT
    match = re.search(r'^version = "([^"]*)"', pyproject.read_text(encoding="utf-8"), re.M)
    if not match:
        raise ValueError(f"No version line in {pyproject}")
    return match.group(1)


def _replace_once(path: Path, pattern: re.Pattern[str], line: str) -> None:
    """Replace the first line matching ``pattern`` in ``path``; fail if absent."""
    text = path.read_text(encoding="utf-8")
    new_text, count = pattern.subn(line, text, count=1)
    if count != 1:
        raise ValueError(f"Version line not found in {path}")
    path.write_text(new_text, encoding="utf-8")


def write_version(
    version: str, pyproject: Path | None = None, version_py: Path | None = None
) -> None:
    """Write ``version`` into pyproject.toml and _version.py."""
    _replace_once(pyproject or PYPROJECT, PYPROJECT_RE, f'version = "{version}"')
    _replace_once(version_py or VERSION_PY, VERSION_PY_RE, f'__version__ = "{version}"')


def _set_output(name: str, value: str) -> None:
    """Emit a step output for GitHub Actions (stdout when run locally)."""
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as handle:
            handle.write(f"{name}={value}\n")
    print(f"{name}={value}")


def main(argv: list[str]) -> int:
    """CLI entry point; returns the process exit code."""
    if len(argv) != 2 or argv[0] not in ("check", "bump"):
        print(__doc__, file=sys.stderr)
        return 2
    command, title = argv

    if command == "check":
        if is_conventional(title):
            print(f"OK: {title!r} -> {bump_from_title(title) or 'no release'}")
            return 0
        print(
            f"PR title {title!r} is not a Conventional Commit.\n"
            f"Use '<type>[(scope)][!]: <description>' with type in: "
            f"{', '.join(sorted(ALLOWED_TYPES))}.\n"
            "Examples: 'feat(search): add domain filter', 'fix: handle empty tags', "
            "'feat!: drop Python 3.10'.",
            file=sys.stderr,
        )
        return 1

    # command == "bump"
    bump = bump_from_title(title)
    if bump is None:
        print(f"No release: title {title!r} has no feat/fix/perf/breaking trigger.")
        _set_output("version", "")
        return 0
    current = read_version()
    new = next_version(current, bump)
    write_version(new)
    print(f"{bump} bump: {current} -> {new}")
    _set_output("version", new)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
