"""Create a throwaway Standard repo from this template and verify its Python CI.

Run it with `mise run integration-test-python`. integration_test_github.py's repos are
Template projects, which don't render the Python package, so this makes its own. It
always runs against HEAD, to verify a release candidate on main before a release.

The repo has a CLI, `free_threading_support: 2 - Beta`, and an API reference page. It
doesn't publish to PyPI, which has its own test, run on demand. The run checks
PR Validation's Python jobs and how their failures gate a merge, Monthly Maintenance's
Python Versions Update and Python dependency audit, the release flow's version bump,
and the API reference page on the published docs. The repo stays for inspection;
delete it with `mise run integration-test-python-cleanup`.
"""

import argparse
import base64
import json
import os
import re
import sys
import time
import tomllib
from pathlib import Path

from console import RepoResult, check, heading, run, say, start_log, step, summary
from integration_test_github import (
    check_gh_installed,
    check_release_flow,
    check_scopes,
    confirm,
    create,
    gh_value,
    list_tags,
    merge_pr,
    monthly_maintenance_run,
    open_pr_wait_and_merge,
    provision_test_secrets,
    step_conclusion,
    wait_for_pr_checks,
    wait_for_run,
)
from repo_edits import local_clone_dir, local_clones, prepare_repo_b, remove_clones
from web_checks import fetch_text, fetch_until

# The answers that make the copy a Python package with every opt-in feature the run
# checks, beyond create()'s own.
EXTRA_ANSWERS = (
    "-d", "cli=true",
    "-d", "free_threading_support=2 - Beta",
    "-d", "api_docs=true",
    "-d", "publish_to_pypi=false",
)  # fmt: skip

GATE_JOB = "python-tests-passed"
LOWEST_JOB = "lowest-dependencies"
FREE_THREADED_JOB = "free-threaded-tests"
VERSIONS_JOB = "python-versions"
VERSIONS_BRANCH = "maint/python-versions"
PYTHON_AUDIT_STEP = "Check Python Dependencies for Vulnerabilities"
CLASSIFIER = "Programming Language :: Python :: "
FREE_THREADING_CLASSIFIER = CLASSIFIER + "Free Threading :: "

# Passes except where uv resolves cyclopts, the CLI's dependency, to its 5.0.0 floor.
LOWEST_ONLY_TEST = '''"""Fails only at the lowest dependency versions."""

from importlib.metadata import version


def test_cyclopts_is_above_its_floor() -> None:
    """The resolved cyclopts is newer than its 5.0.0 floor."""
    assert version("cyclopts") != "5.0.0"
'''

# Passes except on a free-threaded build.
FREE_THREADED_ONLY_TEST = '''"""Fails only on a free-threaded build."""

import sysconfig


def test_runs_with_the_gil() -> None:
    """The interpreter isn't a free-threaded build."""
    assert not sysconfig.get_config_var("Py_GIL_DISABLED")
'''


def test_repo_pattern(repo_prefix: str) -> re.Pattern[str]:
    """Match the names main() gives its test repos, and nothing else.

    Returns:
        A pattern for `<repo_prefix>-integration-test-python-<timestamp>`.

    """
    return re.compile(rf"{re.escape(repo_prefix)}-integration-test-python-\d+")


def listed_versions(pyproject: str) -> list[str]:
    """Read the Python minor versions pyproject.toml's classifiers list.

    Returns:
        Each `3.X`, oldest first.

    """
    classifiers = tomllib.loads(pyproject)["project"].get("classifiers", [])
    pattern = re.compile(re.escape(CLASSIFIER) + r"(3\.\d+)")
    found = [m[1] for c in classifiers if (m := pattern.fullmatch(c))]
    return sorted(found, key=lambda v: tuple(map(int, v.split("."))))


def without_classifier(pyproject: str, version: str) -> str:
    """Remove one Python version's classifier line from pyproject.toml's text.

    Returns:
        The new text.

    Raises:
        ValueError: if the classifiers don't list `version`.

    """
    line = f'  "{CLASSIFIER}{version}",\n'
    if line not in pyproject:
        raise ValueError(f"pyproject.toml lists no {CLASSIFIER}{version} classifier.")
    return pyproject.replace(line, "", 1)


def with_free_threading_level(pyproject: str, level: str) -> str:
    """Change the Free Threading classifier's level in pyproject.toml's text.

    Returns:
        The new text.

    Raises:
        ValueError: if pyproject.toml has no Free Threading classifier.

    """
    pattern = re.compile(re.escape(FREE_THREADING_CLASSIFIER) + r'[^"]+')
    new, count = pattern.subn(FREE_THREADING_CLASSIFIER + level, pyproject)
    if not count:
        raise ValueError("pyproject.toml has no Free Threading classifier.")
    return new


def expected_jobs(versions: list[str], running: str) -> set[str]:
    """Name the Python jobs PR Validation runs for these listed versions.

    `running` is mise's Python minor, which the tests job covers, so the matrix leaves
    it out; the free-threaded jobs cover each listed version from 3.14 up.

    Returns:
        The jobs' names, as GitHub shows them.

    """
    jobs = {VERSIONS_JOB, LOWEST_JOB, GATE_JOB}
    jobs |= {f"python-tests ({v})" for v in versions if v != running}
    jobs |= {
        f"{FREE_THREADED_JOB} ({v}t)"
        for v in versions
        if tuple(map(int, v.split("."))) >= (3, 14)
    }
    return jobs


def locked_version(lock: str, name: str) -> str | None:
    """Find a package's version in uv.lock's text.

    Returns:
        The version, or None if uv.lock has no package by that name.

    """
    normalized = re.sub(r"[-_.]+", "-", name).lower()
    pattern = rf'\[\[package\]\]\nname = "{re.escape(normalized)}"\nversion = "([^"]+)"'
    match = re.search(pattern, lock)
    return match[1] if match else None


def file_at(repo: str, path: str, ref: str) -> str:
    """Read a file from the repo at a ref.

    Returns:
        Its text, or "" if it doesn't exist there.

    """
    result = run(
        "gh", "api", f"repos/{repo}/contents/{path}?ref={ref}", "--jq", ".content",
        check=False, capture=True, echo=False,
    )  # fmt: skip
    if result.returncode:
        return ""
    return base64.b64decode(result.stdout).decode("utf-8")


def run_jobs(repo: str, run_id: int | str) -> dict[str, str]:
    """List a workflow run's jobs and their conclusions.

    Returns:
        Each job's name, mapped to its conclusion.

    """
    jobs = json.loads(
        gh_value("run", "view", str(run_id), "--repo", repo, "--json", "jobs")
    )["jobs"]
    return {job["name"]: job["conclusion"] for job in jobs}


def open_pr(repo: str, dest: str, branch: str, title: str, files: dict) -> str:
    """Push a branch from main that writes `files`, and open a PR for it.

    Returns:
        The PR's number.

    """
    run("git", "checkout", "main", cwd=dest)
    run("git", "pull", cwd=dest)
    run("git", "switch", "-c", branch, cwd=dest)
    for path, text in files.items():
        Path(dest, path).write_text(text, encoding="utf-8", newline="\n")
    run("git", "add", "-A", cwd=dest)
    run("git", "commit", "-m", title, cwd=dest)
    run("git", "push", "-u", "origin", branch, cwd=dest)
    url = gh_value(
        "pr", "create", "--repo", repo, "--head", branch, "--base", "main",
        "--title", title, "--body", "Integration test: not for merging.",
    )  # fmt: skip
    return url.rstrip("/").rsplit("/", 1)[-1]


def settled_checks(repo: str, pr_number: str, head: str) -> tuple[dict[str, str], str]:
    """Wait for a PR's checks on commit `head` to finish.

    Returns:
        Each workflow check's name mapped to its conclusion, and the PR's
        mergeStateStatus.

    """
    conclusions: dict[str, str] = {}
    state = ""
    for _ in range(90):
        view = json.loads(
            gh_value(
                "pr", "view", pr_number, "--repo", repo,
                "--json", "statusCheckRollup,mergeStateStatus,headRefOid",
                echo=False,
            )
        )  # fmt: skip
        rollup = [c for c in view["statusCheckRollup"] if c.get("workflowName")]
        conclusions = {c["name"]: c.get("conclusion") or "" for c in rollup}
        state = view["mergeStateStatus"]
        done = all(c.get("status") == "COMPLETED" for c in rollup)
        if view["headRefOid"] == head and GATE_JOB in conclusions and done:
            # mergeStateStatus can lag the checks by a moment.
            time.sleep(10)
            state = gh_value(
                "pr", "view", pr_number, "--repo", repo,
                "--json", "mergeStateStatus", "-q", ".mergeStateStatus",
            )  # fmt: skip
            break
        time.sleep(10)
    return conclusions, state


def head_sha(dest: str) -> str:
    """Return the clone's HEAD commit.

    Returns:
        The commit's full SHA.

    """
    return run("git", "rev-parse", "HEAD", cwd=dest, capture=True).stdout.strip()


def check_python_jobs(repo: str, dest: str, module: str, failures: list[str]) -> None:
    """Merge a change under src/, then check each Python job PR Validation ran."""
    step("Checking Test (Auto): PR Validation's Python jobs")

    def edit_src(root: Path) -> None:
        with (root / "src" / module / "__init__.py").open(
            "a", encoding="utf-8", newline="\n"
        ) as f:
            f.write("# Integration test change.\n")

    run_id = open_pr_wait_and_merge(
        repo,
        dest,
        "integration-test/src-change",
        "chore: integration test change under src/",
        edit=edit_src,
    )
    jobs = run_jobs(repo, run_id)
    versions = listed_versions(Path(dest, "pyproject.toml").read_text(encoding="utf-8"))
    mise = tomllib.loads(Path(dest, "mise.toml").read_text(encoding="utf-8"))
    running = ".".join(str(mise["tools"]["python"]).split(".")[:2])
    for name in sorted(expected_jobs(versions, running)):
        check(
            failures,
            f"PR Validation's {name} job passes",
            jobs.get(name) == "success",
            f"its conclusion was {jobs.get(name)!r}",
        )
    rules = json.loads(gh_value("api", f"repos/{repo}/rules/branches/main"))
    contexts = {
        c["context"]
        for rule in rules
        if rule["type"] == "required_status_checks"
        for c in rule["parameters"]["required_status_checks"]
    }
    check(
        failures,
        f"branch protection requires {GATE_JOB}",
        GATE_JOB in contexts,
        f"required checks: {sorted(contexts)}",
    )


def check_lowest_dependencies_block(repo: str, dest: str, failures: list[str]) -> None:
    """Open a PR whose test fails only at the lowest versions; check it's blocked."""
    step("Checking a lowest-dependency failure blocks the merge")
    pr = open_pr(
        repo,
        dest,
        "integration-test/lowest-only-failure",
        "test: integration test failing only at the lowest versions",
        {"tests/test_integration_test_lowest.py": LOWEST_ONLY_TEST},
    )
    checks, state = settled_checks(repo, pr, head_sha(dest))
    check(
        failures,
        f"{LOWEST_JOB} fails on a test that fails only at the lowest versions",
        checks.get(LOWEST_JOB) == "FAILURE",
        f"checks: {checks}",
    )
    check(
        failures,
        f"{GATE_JOB} fails with it",
        checks.get(GATE_JOB) == "FAILURE",
        f"checks: {checks}",
    )
    check(
        failures,
        "branch protection blocks merging a PR whose lowest-dependency test fails",
        state == "BLOCKED",
        f"mergeStateStatus={state!r}",
    )
    run("gh", "pr", "close", pr, "--repo", repo, "--delete-branch")


def check_free_threaded_levels(repo: str, dest: str, failures: list[str]) -> None:
    """Check a free-threaded failure warns at 2 - Beta and blocks at 3 - Stable."""
    step("Checking a free-threaded failure warns at Beta and blocks at Stable")
    pr = open_pr(
        repo,
        dest,
        "integration-test/free-threaded-only-failure",
        "test: integration test failing only on free-threaded Python",
        {"tests/test_integration_test_free_threaded.py": FREE_THREADED_ONLY_TEST},
    )
    checks, state = settled_checks(repo, pr, head_sha(dest))
    failed = [n for n in checks if n.startswith(FREE_THREADED_JOB)]
    check(
        failures,
        f"{FREE_THREADED_JOB} fails on a test that fails only there",
        bool(failed) and all(checks[n] == "FAILURE" for n in failed),
        f"checks: {checks}",
    )
    check(
        failures,
        f"at 2 - Beta, {GATE_JOB} passes anyway",
        checks.get(GATE_JOB) == "SUCCESS",
        f"checks: {checks}",
    )
    check(
        failures,
        "at 2 - Beta, branch protection lets the PR merge",
        state in {"CLEAN", "UNSTABLE"},
        f"mergeStateStatus={state!r}",
    )

    pyproject = Path(dest, "pyproject.toml")
    pyproject.write_text(
        with_free_threading_level(pyproject.read_text(encoding="utf-8"), "3 - Stable"),
        encoding="utf-8",
        newline="\n",
    )
    run("git", "commit", "-am", "test: declare free-threading 3 - Stable", cwd=dest)
    run("git", "push", cwd=dest)
    checks, state = settled_checks(repo, pr, head_sha(dest))
    check(
        failures,
        f"at 3 - Stable, {GATE_JOB} fails on the free-threaded failure",
        checks.get(GATE_JOB) == "FAILURE",
        f"checks: {checks}",
    )
    check(
        failures,
        "at 3 - Stable, branch protection blocks the merge",
        state == "BLOCKED",
        f"mergeStateStatus={state!r}",
    )
    run("gh", "pr", "close", pr, "--repo", repo, "--delete-branch")


def check_python_versions_update(repo: str, dest: str, failures: list[str]) -> None:
    """Drop the newest classifier, then check Python Versions Update adds it back."""
    step("Checking Maint (Auto): Monthly Maintenance's Python Versions Update")
    pyproject = Path(dest, "pyproject.toml")
    newest = listed_versions(pyproject.read_text(encoding="utf-8"))[-1]

    def drop_newest(root: Path) -> None:
        path = root / "pyproject.toml"
        text = without_classifier(path.read_text(encoding="utf-8"), newest)
        path.write_text(text, encoding="utf-8", newline="\n")

    open_pr_wait_and_merge(
        repo,
        dest,
        "integration-test/drop-newest-python",
        f"chore: drop Python {newest} for the integration test",
        edit=drop_newest,
    )
    run_id = monthly_maintenance_run(repo, "python_versions")
    conclusion = wait_for_run(repo, run_id)
    check(
        failures, "Python Versions Update succeeds", conclusion == "success", conclusion
    )
    prs = json.loads(
        gh_value(
            "pr", "list", "--repo", repo, "--head", VERSIONS_BRANCH, "--state", "open",
            "--json", "number,title",
        )
        or "[]"
    )  # fmt: skip
    title = prs[0]["title"] if prs else ""
    check(
        failures,
        f"Python Versions Update opens a PR adding Python {newest}",
        title == f"feat: support Python {newest}",
        f"open PRs from {VERSIONS_BRANCH}: {prs}",
    )
    if not prs:
        return
    number = str(prs[0]["number"])
    try:
        wait_for_pr_checks(repo, number)
    except SystemExit as error:
        check(
            failures,
            "PR Validation passes on the Python Versions PR",
            False,
            str(error),
        )
        return
    check(failures, "PR Validation passes on the Python Versions PR", True)
    merge_pr(repo, number)
    run("git", "pull", cwd=dest)
    check(
        failures,
        f"merging it lists Python {newest} again",
        newest in listed_versions(pyproject.read_text(encoding="utf-8")),
    )


def check_python_audit(repo: str, failures: list[str]) -> None:
    """Run Repo Health Check and check its Python dependency audit passes."""
    step("Checking Repo Health Check's Python dependency audit")
    run_id = monthly_maintenance_run(repo, "repo_health_check")
    wait_for_run(repo, run_id)
    audit = step_conclusion(repo, run_id, PYTHON_AUDIT_STEP)
    check(
        failures,
        "Repo Health Check's Python dependency audit passes",
        audit == "success",
        f"the {PYTHON_AUDIT_STEP} step's conclusion was {audit!r}",
    )


def check_release_version(repo: str, dest: str, failures: list[str]) -> None:
    """Check the newest release's tag matches pyproject.toml's and uv.lock's version."""
    tags = [t for t in list_tags(repo) if re.fullmatch(r"v\d+\.\d+\.\d+", t)]
    if not tags:
        check(failures, "the release flow tagged a release", False)
        return
    tag = max(tags, key=lambda t: tuple(map(int, t[1:].split("."))))
    project = tomllib.loads(file_at(repo, "pyproject.toml", tag) or "[project]")
    version = project["project"].get("version")
    check(
        failures,
        f"pyproject.toml's version at {tag} matches the tag",
        version == tag[1:],
        f"version = {version!r}",
    )
    name = tomllib.loads(Path(dest, "pyproject.toml").read_text(encoding="utf-8"))[
        "project"
    ]["name"]
    locked = locked_version(file_at(repo, "uv.lock", tag), name)
    check(
        failures,
        f"uv.lock's version of the package at {tag} matches the tag",
        locked == tag[1:],
        f"locked version {locked!r}",
    )


def check_api_docs(repo: str, module: str, failures: list[str]) -> None:
    """Check the published latest docs' API reference page documents the package."""
    step("Checking the API reference page on the published docs")
    site = gh_value("api", f"repos/{repo}/pages", "-q", ".html_url").rstrip("/") + "/"
    anchor = f'id="{module}"'
    url = f"{site}latest/reference/api/"
    text = fetch_until(url, anchor)
    if anchor not in text:
        url = f"{site}latest/reference/api.html"
        text = fetch_text(url)
    check(
        failures,
        "the published API reference page documents the package",
        anchor in text,
        f"{url} doesn't contain {anchor!r}",
    )


def verify_python(repo: str, dest: str, source: str, failures: list[str]) -> None:
    """Exercise the package's CI, maintenance, and release against a real repo."""
    if setup := prepare_repo_b(source):
        step("Merging the setup PR")
        open_pr_wait_and_merge(
            repo,
            dest,
            "integration-test/setup",
            "chore: set up the repo for the integration test",
            edit=setup,
        )
    module = next(p.name for p in Path(dest, "src").iterdir() if p.is_dir())
    check_python_jobs(repo, dest, module, failures)
    check_lowest_dependencies_block(repo, dest, failures)
    check_free_threaded_levels(repo, dest, failures)
    check_python_versions_update(repo, dest, failures)
    check_python_audit(repo, failures)
    check_release_flow(repo, dest, failures)
    check_release_version(repo, dest, failures)
    check_api_docs(repo, module, failures)


def cleanup(owner: str, repo_prefix: str, *, yes: bool) -> None:
    """Delete every test repo main() created under `owner`, and its local clone.

    It finds them by name, so it covers runs that stopped partway. It lists them, then
    asks.

    Raises:
        SystemExit: if a local clone can't be deleted.

    """
    pattern = test_repo_pattern(repo_prefix)
    repos = json.loads(
        gh_value("repo", "list", owner, "--limit", "1000", "--json", "name")
    )
    names = sorted(r["name"] for r in repos if pattern.fullmatch(r["name"]))
    clones = local_clones(pattern, "github.com")
    if not names and not clones:
        say(f"No Python integration-test repos or clones under {owner}.")
        return
    say("Python integration-test repos and local clones to delete:")
    for name in names:
        say(f"  repo {owner}/{name}")
    for clone in clones:
        say(f"  clone {clone}")
    if not confirm("Delete all of these?", yes=yes):
        say("Nothing deleted.")
        return
    for name in names:
        run("gh", "repo", "delete", f"{owner}/{name}", "--yes")
    deleted = remove_clones(clones)
    say(f"Deleted {len(names)} repo(s) and {deleted} local clone(s).")
    if deleted < len(clones):
        raise SystemExit(1)


def main() -> None:
    """Create and verify one throwaway Standard repo, or clean up past runs.

    Raises:
        SystemExit: if required arguments are missing, or if any check failed (after
            printing every check's result; see check()).

    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", help="Copier template source URL")
    parser.add_argument("--repo-prefix", required=True, help="This repo's own name")
    parser.add_argument(
        "--owner",
        default=os.environ.get("usage_owner"),
        help=(
            "User or organization to create the test repo under, and for --cleanup to "
            "delete from. Defaults to the account gh is logged in as."
        ),
    )
    parser.add_argument(
        "--cleanup",
        action="store_true",
        help="Skip creating a repo; delete every repo a run made.",
    )
    parser.add_argument(
        "--yes", action="store_true", help="Don't ask before --cleanup deletes."
    )
    args = parser.parse_args()
    log_dir = start_log("python")
    say(f"Logging this run to {log_dir}")
    check_gh_installed()
    login = gh_value("api", "user", "--jq", ".login")
    owner = args.owner or login

    if args.cleanup:
        cleanup(owner, args.repo_prefix, yes=args.yes)
        return
    if not args.source:
        raise SystemExit("--source is required.")
    check_scopes()

    repo_name = f"{args.repo_prefix}-integration-test-python-{int(time.time())}"
    repo = f"{owner}/{repo_name}"
    dest = local_clone_dir(repo_name)
    heading(
        "A Standard copy at HEAD (zensical_target: GitHub Pages, cli, "
        "free_threading_support: 2 - Beta, api_docs)"
    )
    step(f"Creating {repo} at HEAD")
    # leaf=True leaves out the Template answers, so this copy is Standard by default.
    create(
        args.source,
        "HEAD",
        repo_name,
        dest,
        owner,
        login,
        "GitHub Pages",
        code_coverage=False,
        leaf=True,
        extra_answers=EXTRA_ANSWERS,
    )
    step("Setting test secrets")
    provision_test_secrets(repo)
    failures: list[str] = []
    verify_python(repo, dest, args.source, failures)
    summary(
        [
            RepoResult(
                "Python repo", repo, dest, failures, url=f"https://github.com/{repo}"
            )
        ]
    )
    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit("\nStopped. Run the cleanup task to delete what this run created.")
