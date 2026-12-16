"""Tests for .github/scripts/release_version.py (semver bump from PR titles)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

# The script is not part of the package; load it straight from its path.
_SCRIPT = Path(__file__).resolve().parents[1] / ".github" / "scripts" / "release_version.py"
_spec = importlib.util.spec_from_file_location("release_version", _SCRIPT)
assert _spec is not None and _spec.loader is not None
rv = importlib.util.module_from_spec(_spec)
sys.modules["release_version"] = rv
_spec.loader.exec_module(rv)


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("feat: add domain filter", "minor"),
        ("feat(search): add domain filter", "minor"),
        ("fix: handle empty tags", "patch"),
        ("perf(postgres): batch lookups", "patch"),
        ("feat!: drop Python 3.10", "major"),
        ("fix(api)!: rename field", "major"),
        ("refactor: BREAKING CHANGE remove alias", "major"),
        ("docs: refresh guide", None),
        ("chore: bump deps", None),
        ("ci: add release pipeline", None),
        ("Update stuff", None),  # not conventional
        ("Feat: capitalised type", None),  # type must be lowercase
        ("feat:missing space", None),
        ("feature: unknown type", None),
        ("  feat: surrounding whitespace  ", "minor"),
    ],
)
def test_bump_from_title(title: str, expected: str | None) -> None:
    """Each title maps to the expected bump (or None for no release)."""
    assert rv.bump_from_title(title) == expected


@pytest.mark.parametrize(
    ("title", "ok"),
    [
        ("docs: refresh guide", True),
        ("feat(api)!: x", True),
        ("Update stuff", False),
        ("feature: x", False),
    ],
)
def test_is_conventional(title: str, ok: bool) -> None:
    """Only allowed lowercase Conventional Commit types pass the check."""
    assert rv.is_conventional(title) is ok


@pytest.mark.parametrize(
    ("current", "bump", "expected"),
    [
        ("0.1.0", "patch", "0.1.1"),
        ("0.1.7", "minor", "0.2.0"),
        ("0.9.3", "major", "1.0.0"),
        ("1.4.2", "major", "2.0.0"),
    ],
)
def test_next_version(current: str, bump: str, expected: str) -> None:
    """Bumps increment one component and reset the lower ones."""
    assert rv.next_version(current, bump) == expected


@pytest.mark.parametrize(("current", "bump"), [("0.1", "minor"), ("1.0.0", "huge")])
def test_next_version_rejects_bad_input(current: str, bump: str) -> None:
    """Non X.Y.Z versions and unknown bumps raise ValueError."""
    with pytest.raises(ValueError):
        rv.next_version(current, bump)


def _version_files(tmp_path: Path) -> tuple[Path, Path]:
    """Create minimal pyproject.toml / _version.py copies under tmp_path."""
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        '[project]\nname = "x"\nversion = "0.1.0"\n\n[tool.ruff]\ntarget-version = "py310"\n'
    )
    version_py = tmp_path / "_version.py"
    version_py.write_text('__version__ = "0.1.0"\n')
    return pyproject, version_py


def test_write_version_updates_both_files(tmp_path: Path) -> None:
    """Both version lines change; other `version`-like lines don't."""
    pyproject, version_py = _version_files(tmp_path)
    rv.write_version("0.2.0", pyproject, version_py)
    assert rv.read_version(pyproject) == "0.2.0"
    assert 'target-version = "py310"' in pyproject.read_text()  # untouched
    assert version_py.read_text() == '__version__ = "0.2.0"\n'


def test_write_version_fails_without_version_line(tmp_path: Path) -> None:
    """A missing version line is an error, not a silent no-op."""
    pyproject, version_py = _version_files(tmp_path)
    version_py.write_text("# no version here\n")
    with pytest.raises(ValueError):
        rv.write_version("0.2.0", pyproject, version_py)


def test_real_repo_files_are_parseable() -> None:
    """The repo's real version files still match the regexes."""
    assert rv.SEMVER_RE.match(rv.read_version())
    assert rv.VERSION_PY_RE.search(rv.VERSION_PY.read_text())


def test_cli_check_exit_codes(capsys: pytest.CaptureFixture[str]) -> None:
    """`check` exits 0 for valid titles, 1 for invalid, 2 for bad usage."""
    assert rv.main(["check", "feat: x"]) == 0
    assert rv.main(["check", "Update stuff"]) == 1
    assert "Conventional Commit" in capsys.readouterr().err
    assert rv.main(["bogus"]) == 2


def test_cli_bump(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`bump` skips non-release titles and rewrites files + output for releases."""
    pyproject, version_py = _version_files(tmp_path)
    output = tmp_path / "gh_output"
    monkeypatch.setattr(rv, "PYPROJECT", pyproject)
    monkeypatch.setattr(rv, "VERSION_PY", version_py)
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))

    assert rv.main(["bump", "docs: x"]) == 0
    assert rv.read_version(pyproject) == "0.1.0"  # no release, untouched

    assert rv.main(["bump", "feat: x"]) == 0
    assert rv.read_version(pyproject) == "0.2.0"
    assert version_py.read_text() == '__version__ = "0.2.0"\n'
    assert output.read_text() == "version=\nversion=0.2.0\n"
