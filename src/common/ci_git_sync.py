"""Safe Git stage/commit/rebase-retry/push helper for GitHub Actions workflows."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

ALLOWED_AUTO_RESOLVE_PREFIXES = (
    "public/data/dashboard_live.json",
    "public/data/weekly_history.json",
    "data/snapshots/",
    "data/history/",
    "data/db/",
    "report/",
)


def is_allowed_generated_path(path: str) -> bool:
    """Return True if path is an allowed auto-generated output file."""
    norm = path.replace("\\", "/").lstrip("./")
    for prefix in ALLOWED_AUTO_RESOLVE_PREFIXES:
        if prefix.endswith("/"):
            if norm.startswith(prefix):
                return True
        elif norm == prefix:
            return True
    return False


def _run_git(
    args: list[str],
    *,
    cwd: Path,
    check: bool = False,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    merged_env = os.environ.copy()
    if env:
        merged_env.update(env)
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        text=True,
        capture_output=True,
        check=check,
        env=merged_env,
    )


def _rebase_in_progress(cwd: Path) -> bool:
    proc = _run_git(["rev-parse", "--git-dir"], cwd=cwd)
    if proc.returncode != 0:
        return False
    git_dir = Path(proc.stdout.strip())
    if not git_dir.is_absolute():
        git_dir = cwd / git_dir
    return (git_dir / "rebase-merge").exists() or (git_dir / "rebase-apply").exists()


def _noop_editor_env() -> dict[str, str]:
    py = sys.executable.replace("\\", "/")
    return {"GIT_EDITOR": f'"{py}" -c "pass"'}


def sync_and_push(
    message: str,
    paths: list[str],
    branch: str = "main",
    max_retries: int = 3,
    configure_bot: bool = False,
    cwd: Path | None = None,
) -> bool:
    """Stage generated outputs, commit if changed, safely rebase-retry, and push.

    Returns True if a commit was created and pushed, False if there were no changes.
    Never uses `git push --force`.
    """
    workdir = (cwd or Path.cwd()).resolve()

    if configure_bot:
        _run_git(["config", "user.name", "github-actions[bot]"], cwd=workdir, check=True)
        _run_git(
            ["config", "user.email", "github-actions[bot]@users.noreply.github.com"],
            cwd=workdir,
            check=True,
        )

    existing_paths = [p for p in paths if (workdir / p).exists()]
    if existing_paths:
        _run_git(["add", "--", *existing_paths], cwd=workdir, check=True)

    # Catch any additional tracked generated files touched by the pipeline so
    # `git pull --rebase` never aborts due to unstaged changes.
    diff_proc = _run_git(["diff", "--name-only"], cwd=workdir, check=True)
    unstaged = [ln.strip() for ln in diff_proc.stdout.splitlines() if ln.strip()]
    disallowed_unstaged = [p for p in unstaged if not is_allowed_generated_path(p)]
    if disallowed_unstaged:
        raise RuntimeError(
            f"Refusing to pull --rebase with unstaged non-generated changes: {disallowed_unstaged}"
        )
    if unstaged:
        _run_git(["add", "--", *unstaged], cwd=workdir, check=True)

    staged_check = _run_git(["diff", "--cached", "--quiet"], cwd=workdir)
    if staged_check.returncode == 0:
        print("No changes to commit.")
        return False

    commit_proc = _run_git(["commit", "-m", message], cwd=workdir)
    if commit_proc.returncode != 0:
        raise RuntimeError(
            f"git commit failed: {commit_proc.stderr.strip() or commit_proc.stdout.strip()}"
        )

    editor_env = _noop_editor_env()
    last_error = ""

    for attempt in range(1, max_retries + 1):
        pull_proc = _run_git(["pull", "--rebase", "origin", branch], cwd=workdir)
        if pull_proc.returncode != 0:
            while _rebase_in_progress(workdir):
                unmerged_proc = _run_git(
                    ["diff", "--name-only", "--diff-filter=U"], cwd=workdir
                )
                conflicts = [
                    ln.strip() for ln in unmerged_proc.stdout.splitlines() if ln.strip()
                ]
                if not conflicts:
                    # No file conflicts (e.g. pull/rebase failed for another reason)
                    _run_git(["rebase", "--abort"], cwd=workdir)
                    raise RuntimeError(
                        "git pull --rebase failed without resolvable conflicts: "
                        f"{pull_proc.stderr.strip() or pull_proc.stdout.strip()}"
                    )
                disallowed_conflicts = [
                    p for p in conflicts if not is_allowed_generated_path(p)
                ]
                if disallowed_conflicts:
                    _run_git(["rebase", "--abort"], cwd=workdir)
                    raise RuntimeError(
                        f"Aborting rebase due to non-generated conflicts: {disallowed_conflicts}"
                    )
                # During `git pull --rebase`, `--theirs` is the local commit being replayed
                # (freshly computed workflow outputs).
                for rel_path in conflicts:
                    _run_git(["checkout", "--theirs", "--", rel_path], cwd=workdir, check=True)
                    _run_git(["add", "--", rel_path], cwd=workdir, check=True)
                cont_proc = _run_git(["rebase", "--continue"], cwd=workdir, env=editor_env)
                if cont_proc.returncode != 0 and _rebase_in_progress(workdir):
                    # Loop continues only if the next commit introduced new allowed conflicts.
                    next_unmerged = _run_git(
                        ["diff", "--name-only", "--diff-filter=U"], cwd=workdir
                    )
                    next_conflicts = [
                        ln.strip() for ln in next_unmerged.stdout.splitlines() if ln.strip()
                    ]
                    if not next_conflicts:
                        _run_git(["rebase", "--abort"], cwd=workdir)
                        raise RuntimeError(
                            f"git rebase --continue failed: {cont_proc.stderr.strip() or cont_proc.stdout.strip()}"
                        )
            # If pull failed and no rebase is left in progress, verify it wasn't a hard fetch/pull error
            if "CONFLICT" not in (pull_proc.stdout + pull_proc.stderr) and not conflicts_seen(
                pull_proc.stdout, pull_proc.stderr
            ):
                last_error = pull_proc.stderr.strip() or pull_proc.stdout.strip()
                if attempt < max_retries:
                    time.sleep(min(2 * attempt, 5))
                    continue
                raise RuntimeError(f"git pull --rebase failed after {max_retries} attempts: {last_error}")

        push_proc = _run_git(["push", "origin", branch], cwd=workdir)
        if push_proc.returncode == 0:
            print(f"Pushed commit to origin/{branch} on attempt {attempt}.")
            return True

        last_error = push_proc.stderr.strip() or push_proc.stdout.strip()
        if attempt < max_retries:
            time.sleep(min(2 * attempt, 5))

    raise RuntimeError(f"git push origin {branch} failed after {max_retries} attempts: {last_error}")


def conflicts_seen(stdout: str, stderr: str) -> bool:
    combined = f"{stdout}\n{stderr}"
    return "CONFLICT" in combined or "could not apply" in combined


def main() -> None:
    parser = argparse.ArgumentParser(description="Safe CI git commit/rebase-retry/push helper.")
    parser.add_argument("--message", required=True, help="Git commit message.")
    parser.add_argument("--paths", nargs="+", required=True, help="Paths to stage.")
    parser.add_argument("--branch", default="main", help="Target branch (default: main).")
    parser.add_argument("--max-retries", type=int, default=3, help="Max pull/push retry attempts.")
    parser.add_argument(
        "--configure-bot",
        action="store_true",
        help="Configure github-actions[bot] git user.name and user.email.",
    )
    args = parser.parse_args()
    sync_and_push(
        message=args.message,
        paths=args.paths,
        branch=args.branch,
        max_retries=args.max_retries,
        configure_bot=args.configure_bot,
    )


if __name__ == "__main__":
    main()
