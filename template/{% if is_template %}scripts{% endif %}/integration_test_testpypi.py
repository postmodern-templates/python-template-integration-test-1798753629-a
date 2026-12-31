"""Create a throwaway Standard repo that publishes to TestPyPI, and verify its uploads.

Run it with `mise run integration-test-testpypi`, on demand rather than every release:
runbook-testpypi.md says when, and keeps a record of each run. It never publishes to
PyPI itself, only TestPyPI, since a release can't be taken back there.

TestPyPI has no API for trusted publishers, so the run first names its repo and asks
you to add it as a pending publisher. Then it copies the template at the source's
HEAD with `publish_to_pypi` on; the copy's first push to main publishes a development
build, which turns the pending publisher into the project's publisher. It checks that
upload, merges a change to check a second one, and checks that TestPyPI records each
file's attestation as published by this repo's workflow and environment.

The repo stays for inspection; delete it with
`mise run integration-test-testpypi-cleanup`. TestPyPI has no API to delete a project
either, so the cleanup lists each run's project to delete by hand.
"""

import argparse
import json
import os
import re
import sys
import time
import tomllib
from pathlib import Path

from console import RepoResult, ask, check, heading, run, say, start_log, step, summary
from integration_test_github import (
    check_gh_installed,
    check_scopes,
    confirm,
    create,
    gh_value,
    latest_run_id,
    open_pr_wait_and_merge,
    provision_test_secrets,
    wait_for_new_run,
    wait_for_run,
)
from repo_edits import local_clone_dir, local_clones, remove_clones, source_head
from web_checks import fetch

WORKFLOW = "release-auto-publishtestpypi.yml"
ENVIRONMENT = "testpypi"
TESTPYPI = "https://test.pypi.org"
PUBLISHING_URL = f"{TESTPYPI}/manage/account/publishing/"


def test_repo_pattern(repo_prefix: str) -> re.Pattern[str]:
    """Match the names main() gives its test repos, and nothing else.

    Returns:
        A pattern for `<repo_prefix>-integration-test-testpypi-<timestamp>`.

    """
    return re.compile(rf"{re.escape(repo_prefix)}-integration-test-testpypi-\d+")


def project_name(repo_name: str) -> str:
    """Name the TestPyPI project a test repo publishes, as package_name defaults it.

    Returns:
        The repo name, normalized as PyPI normalizes a project name.

    """
    return re.sub(r"[-_.]+", "-", repo_name).lower()


def dev_version(version: str, run_number: int | str) -> str:
    """Name the development build TestPyPI's workflow makes from a version.

    It bumps the patch and appends the workflow run's number, as `uv version --bump
    patch --bump dev=<run number>` does: 1.2.3 builds as 1.2.4.dev<run number>.

    Returns:
        The development version.

    """
    major, minor, patch = (int(part) for part in version.split(".")[:3])
    return f"{major}.{minor}.{patch + 1}.dev{run_number}"


def record_row(commit: str, failures: list[str]) -> str:
    """Return the run's row for the TestPyPI runbook's Test Records table.

    Returns:
        A Markdown table row, with an empty Notes cell to fill in.

    """
    result = f"Failed ({len(failures)} checks)" if failures else "Passed"
    return f"| {time.strftime('%Y-%m-%d')} | {commit} | {result} |  |"


def publisher_mismatches(provenance: dict, repo: str) -> list[str]:
    """Compare an Integrity API provenance's publishers with the expected one.

    Returns:
        A description of each bundle whose publisher isn't `repo`'s TestPyPI workflow
        and environment, plus one if there's no bundle at all.

    """
    bundles = provenance.get("attestation_bundles") or []
    if not bundles:
        return ["no attestation bundle"]
    expected = {
        "kind": "GitHub",
        "repository": repo.lower(),
        "workflow": WORKFLOW,
        "environment": ENVIRONMENT,
    }
    mismatches = []
    for bundle in bundles:
        publisher = dict(bundle.get("publisher") or {})
        publisher["repository"] = str(publisher.get("repository", "")).lower()
        found = {key: publisher.get(key) for key in expected}
        if found != expected:
            mismatches.append(f"publisher {found}")
    return mismatches


def fetch_json(url: str) -> dict | None:
    """Fetch a JSON document, bypassing caches.

    Returns:
        The parsed document, or None unless the request returned 200.

    """
    status, _, body = fetch(url, bust_cache=True)
    if status != 200:
        return None
    return json.loads(body)


def ask_for_pending_publisher(owner: str, repo_name: str, project: str) -> None:
    """Show the pending publisher to add on TestPyPI, and wait until it's added.

    Raises:
        SystemExit: if there's no terminal to answer from.

    """
    heading("Add a pending publisher on TestPyPI")
    say(f"At {PUBLISHING_URL}, add a pending GitHub publisher with:")
    say(f"  PyPI Project Name: {project}")
    say(f"  Owner:             {owner}")
    say(f"  Repository name:   {repo_name}")
    say(f"  Workflow name:     {WORKFLOW}")
    say(f"  Environment name:  {ENVIRONMENT}")
    try:
        ask("Press Enter once TestPyPI lists it, or Ctrl+C to stop: ")
    except EOFError:
        raise SystemExit(
            "This run needs a terminal, to wait for the pending publisher."
        ) from None


def publish_run(repo: str, before: str, failures: list[str], name: str) -> int | None:
    """Wait for TestPyPI's workflow to run on a push to main, and check it succeeded.

    Returns:
        The run's number, which the development version carries, or None if it
        didn't succeed.

    """
    run_id = wait_for_new_run(
        repo, WORKFLOW, before, event="push", branch="main", timeout=300
    )
    conclusion = wait_for_run(repo, run_id)
    check(
        failures, f"{name} publishes to TestPyPI", conclusion == "success", conclusion
    )
    if conclusion != "success":
        return None
    number = gh_value(
        "run", "view", str(run_id), "--repo", repo, "--json", "number", "-q", ".number"
    )
    return int(number)


def check_upload(repo: str, project: str, version: str, failures: list[str]) -> None:
    """Check TestPyPI has a version's sdist and wheel, each attested by this repo."""
    release = None
    deadline = time.time() + 300
    while release is None and time.time() < deadline:
        release = fetch_json(f"{TESTPYPI}/pypi/{project}/{version}/json")
        if release is None:
            time.sleep(15)
    check(
        failures,
        f"TestPyPI lists {project} {version}",
        release is not None,
        f"{TESTPYPI}/project/{project}/{version}/ wasn't found",
    )
    if release is None:
        return
    files = {f["packagetype"]: f["filename"] for f in release.get("urls", [])}
    check(
        failures,
        f"{version} has an sdist and a wheel",
        {"sdist", "bdist_wheel"} <= set(files),
        f"files: {sorted(files.values())}",
    )
    for filename in sorted(files.values()):
        url = f"{TESTPYPI}/integrity/{project}/{version}/{filename}/provenance"
        provenance = fetch_json(url) or {}
        mismatches = publisher_mismatches(provenance, repo)
        check(
            failures,
            f"{filename}'s attestation names this repo's {ENVIRONMENT} workflow",
            not mismatches,
            f"{url}: {'; '.join(mismatches)}",
        )


def verify_testpypi(repo: str, dest: str, project: str, failures: list[str]) -> None:
    """Check the copy's first upload, then a second one after a merge to main."""
    version = tomllib.loads(Path(dest, "pyproject.toml").read_text(encoding="utf-8"))[
        "project"
    ]["version"]
    step("Checking the copy's first push publishes to TestPyPI")
    number = publish_run(repo, "", failures, "the copy's first push")
    if number is not None:
        check_upload(repo, project, dev_version(version, number), failures)

    step("Checking a merge to main publishes again")
    before = latest_run_id(repo, WORKFLOW, event="push", branch="main")
    open_pr_wait_and_merge(
        repo,
        dest,
        "integration-test/testpypi-change",
        "chore: integration test change for TestPyPI",
        "INTEGRATION_TEST_TESTPYPI.md",
    )
    number = publish_run(repo, before, failures, "a merge to main")
    if number is not None:
        check_upload(repo, project, dev_version(version, number), failures)
    say(f"Project: {TESTPYPI}/project/{project}/")


def cleanup(owner: str, repo_prefix: str, *, yes: bool) -> None:
    """Delete every test repo main() created under `owner`, and its local clone.

    It finds them by name, so it covers runs that stopped partway, lists them, then
    asks. It can't delete their TestPyPI projects, so it lists those to delete by hand.

    Raises:
        SystemExit: if a local clone can't be deleted.

    """
    pattern = test_repo_pattern(repo_prefix)
    repos = json.loads(
        gh_value("repo", "list", owner, "--limit", "1000", "--json", "name")
    )
    names = sorted(r["name"] for r in repos if pattern.fullmatch(r["name"]))
    clones = local_clones(pattern, "github.com")
    projects = sorted(
        {project_name(n) for n in names} | {project_name(c.name) for c in clones}
    )
    if names or clones:
        say("TestPyPI integration-test repos and local clones to delete:")
        for name in names:
            say(f"  repo {owner}/{name}")
        for clone in clones:
            say(f"  clone {clone}")
        if confirm("Delete all of these?", yes=yes):
            for name in names:
                run("gh", "repo", "delete", f"{owner}/{name}", "--yes")
            deleted = remove_clones(clones)
            say(f"Deleted {len(names)} repo(s) and {deleted} local clone(s).")
            if deleted < len(clones):
                raise SystemExit(1)
        else:
            say("Nothing deleted.")
    else:
        say(f"No TestPyPI integration-test repos or clones under {owner}.")
    for project in projects:
        say(f"Delete by hand, if it exists: {TESTPYPI}/manage/project/{project}/")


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
    log_dir = start_log("testpypi")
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
    commit = source_head(args.source)

    repo_name = f"{args.repo_prefix}-integration-test-testpypi-{int(time.time())}"
    repo = f"{owner}/{repo_name}"
    project = project_name(repo_name)
    ask_for_pending_publisher(owner, repo_name, project)
    dest = local_clone_dir(repo_name)
    heading(f"A Standard copy at HEAD ({commit[:7]}) with publish_to_pypi on")
    step(f"Creating {repo}")
    # leaf=True leaves out the Template answers, so this copy is Standard by default.
    create(
        args.source,
        commit,
        repo_name,
        dest,
        owner,
        login,
        "None",
        code_coverage=False,
        leaf=True,
        extra_answers=("-d", "publish_to_pypi=true"),
    )
    step("Setting test secrets")
    provision_test_secrets(repo)
    failures: list[str] = []
    verify_testpypi(repo, dest, project, failures)
    summary(
        [
            RepoResult(
                "TestPyPI repo", repo, dest, failures, url=f"https://github.com/{repo}"
            )
        ]
    )
    say("\n  Record this run in the TestPyPI runbook's Test Records table:")
    say(f"  {record_row(commit[:7], failures)}")
    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit("\nStopped. Run the cleanup task to delete what this run created.")
