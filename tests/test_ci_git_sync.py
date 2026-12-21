"""Tests for safe CI git sync helper and GitHub Actions workflow guards."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from src.common.ci_git_sync import _rebase_in_progress, sync_and_push


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        text=True,
        capture_output=True,
        check=True,
    )


def _init_repo_pair(tmp_path: Path) -> tuple[Path, Path, Path]:
    """Create a bare origin repo and two clones (`clone_a`, `clone_b`) on branch `main`."""
    origin = tmp_path / "origin.git"
    origin.mkdir()
    _git(origin, "init", "--bare", "-b", "main")

    clone_a = tmp_path / "clone_a"
    _git(tmp_path, "clone", str(origin), str(clone_a))
    _git(clone_a, "config", "user.name", "Test A")
    _git(clone_a, "config", "user.email", "a@example.com")

    (clone_a / "public/data").mkdir(parents=True)
    (clone_a / "data/db").mkdir(parents=True)
    (clone_a / "src").mkdir(parents=True)
    (clone_a / "public/data/dashboard_live.json").write_text('{"v":1}\n', encoding="utf-8")
    (clone_a / "data/db/mode1_ledger.csv").write_text("id,val\n1,a\n", encoding="utf-8")
    (clone_a / "src/sample.py").write_text("VALUE = 1\n", encoding="utf-8")
    _git(clone_a, "add", ".")
    _git(clone_a, "commit", "-m", "initial")
    _git(clone_a, "push", "-u", "origin", "main")

    clone_b = tmp_path / "clone_b"
    _git(tmp_path, "clone", str(origin), str(clone_b))
    _git(clone_b, "config", "user.name", "Test B")
    _git(clone_b, "config", "user.email", "b@example.com")
    return origin, clone_a, clone_b


def test_ci_git_sync_stages_extra_generated_files_and_pushes(tmp_path: Path):
    _, clone_a, clone_b = _init_repo_pair(tmp_path)

    # Modify both a listed path and an unlisted tracked generated file under data/db/
    (clone_a / "public/data/dashboard_live.json").write_text('{"v":2}\n', encoding="utf-8")
    (clone_a / "data/db/mode1_ledger.csv").write_text("id,val\n1,a\n2,b\n", encoding="utf-8")

    pushed = sync_and_push(
        message="chore: update outputs",
        paths=["public/data/dashboard_live.json"],
        cwd=clone_a,
    )
    assert pushed is True

    _git(clone_b, "pull", "origin", "main")
    assert (clone_b / "public/data/dashboard_live.json").read_text(encoding="utf-8") == '{"v":2}\n'
    assert "2,b" in (clone_b / "data/db/mode1_ledger.csv").read_text(encoding="utf-8")


def test_ci_git_sync_resolves_generated_file_rebase_conflict(tmp_path: Path):
    _, clone_a, clone_b = _init_repo_pair(tmp_path)

    # Remote advances with a conflicting edit to dashboard_live.json
    (clone_b / "public/data/dashboard_live.json").write_text('{"v":"remote"}\n', encoding="utf-8")
    _git(clone_b, "add", "public/data/dashboard_live.json")
    _git(clone_b, "commit", "-m", "remote update")
    _git(clone_b, "push", "origin", "main")

    # Local clone modifies dashboard_live.json and syncs
    (clone_a / "public/data/dashboard_live.json").write_text('{"v":"local_fresh"}\n', encoding="utf-8")
    pushed = sync_and_push(
        message="chore: local fresh snapshot",
        paths=["public/data/dashboard_live.json"],
        cwd=clone_a,
    )
    assert pushed is True
    assert not _rebase_in_progress(clone_a)

    _git(clone_b, "pull", "origin", "main")
    assert (
        clone_b / "public/data/dashboard_live.json"
    ).read_text(encoding="utf-8") == '{"v":"local_fresh"}\n'


def test_ci_git_sync_aborts_on_source_code_conflict(tmp_path: Path):
    _, clone_a, clone_b = _init_repo_pair(tmp_path)

    # Remote modifies source file
    (clone_b / "src/sample.py").write_text("VALUE = 99\n", encoding="utf-8")
    _git(clone_b, "add", "src/sample.py")
    _git(clone_b, "commit", "-m", "remote code change")
    _git(clone_b, "push", "origin", "main")

    # Local clone commits conflicting source file directly, then runs sync_and_push on dashboard
    (clone_a / "src/sample.py").write_text("VALUE = 42\n", encoding="utf-8")
    _git(clone_a, "add", "src/sample.py")
    _git(clone_a, "commit", "-m", "local code change")
    (clone_a / "public/data/dashboard_live.json").write_text('{"v":3}\n', encoding="utf-8")

    with pytest.raises(RuntimeError, match="non-generated conflicts"):
        sync_and_push(
            message="chore: update dashboard",
            paths=["public/data/dashboard_live.json"],
            cwd=clone_a,
        )
    assert not _rebase_in_progress(clone_a)
    # Remote must remain untouched
    _git(clone_b, "pull", "origin", "main")
    assert (clone_b / "src/sample.py").read_text(encoding="utf-8") == "VALUE = 99\n"


def test_workflows_concurrency_paths_and_no_force_push():
    wf_dir = Path(".github/workflows")
    expected_paths = {
        "mode1_odds_tracker.yml": [
            "data/snapshots",
            "data/history/signals_log.json",
            "data/db/mode1_ledger.csv",
            "report/mode1_live_fair_odds_latest.csv",
            "public/data/dashboard_live.json",
        ],
        "mode2_player_ratings.yml": [
            "data/history/player_ratings_epl.json",
            "data/db/mode2_ledger.csv",
            "public/data/dashboard_live.json",
        ],
        "daily_settlement.yml": [
            "data/history",
            "data/db",
            "report",
            "public/data/dashboard_live.json",
        ],
        "mode3_self_optimize.yml": [
            "data/history",
            "report",
            "public/data/dashboard_live.json",
        ],
    }

    for fname, req_tokens in expected_paths.items():
        text = (wf_dir / fname).read_text(encoding="utf-8")
        assert "group: dashboard-deploy" in text, f"{fname} missing concurrency group"
        assert "cancel-in-progress: false" in text, f"{fname} must not cancel in-progress"
        assert "src.common.ci_git_sync" in text, f"{fname} missing ci_git_sync"
        assert "--force" not in text, f"{fname} must not use --force push"
        for tok in req_tokens:
            assert tok in text, f"{fname} missing path token {tok}"
