# Integration Test Runbook (TestPyPI)

What you do in a run that tests `publish_to_pypi` against real TestPyPI, and a record of each
run. It's not part of the per-release runbooks: run it when [When to Run It](#when-to-run-it)
applies, and add the run to [Test Records](#test-records). Each run creates one Standard repo on
GitHub that publishes development builds to TestPyPI; see
[Automated Checks](automated-checks.md#testpypi) for what it checks. It never publishes to PyPI,
which keeps every release for good.

!!! bug "Checkbox state isn't saved"
    You can tick the boxes as you go, but reloading or leaving the page clears them. Finish the
    list in one sitting.

## When to Run It

- A change to the publishing wiring: `release-auto-publishtestpypi.yml` or
  `release-auto-publishpypi.yml`, the `pypi` and `testpypi` environments in
  `.github/settings.yml`, Publish Release's PyPI dispatch, or `scripts/check_dist.py`, which
  both publish workflows run before they upload.
- A major-version bump of `pypa/gh-action-pypi-publish`.

The run publishes through the TestPyPI workflow only. The PyPI workflow builds and uploads the
same way, so a change to it needs the matching change in the TestPyPI workflow, which the run
then tests.

## Before You Start

- [ ] The GitHub CLI is logged in as an account that can create public repos under this repo's
  owner, or under the user or organization you pass as `--owner` below, with Git
  authentication set up.
- [ ] Give the GitHub CLI the scopes the run and its cleanup need:

    ```sh title="In any directory"
    gh auth refresh -h github.com -s repo,workflow,delete_repo
    ```

- [ ] You're signed in to [TestPyPI](https://test.pypi.org/), whose accounts are separate from
  PyPI's, as an account with two-factor authentication on, which adding a publisher requires.

## Running the Test

- [ ] Start the run:

    ```sh title="In this template's clone"
    mise run integration-test-testpypi
    ```

    Add `--owner <user-or-org>` to create the repo under another user or organization.

- [ ] When the run asks, open
  [TestPyPI's publishing page](https://test.pypi.org/manage/account/publishing/) and add a
  pending GitHub publisher with the five values the run prints. Once TestPyPI lists it, press
  Enter in the run's terminal.
- [ ] When the run finishes, its summary says "all checks passed". If a check failed, find out
  why in the run's log directory, which the run prints at its start and end. Fix the cause,
  clean up, and start again.
- [ ] Add the row the run's summary prints to [Test Records](#test-records), with a note on
  anything unusual, in a PR.

## Cleaning Up

- [ ] Delete the test repo, and confirm when it asks:

    ```sh title="In this template's clone"
    mise run integration-test-testpypi-cleanup
    ```

    If the run used `--owner`, add the same `--owner <user-or-org>` here.

- [ ] Delete each TestPyPI project the cleanup lists: open its link, choose **Settings**, then
  **Delete project**. TestPyPI has no API for that. A run that stopped before its first upload
  leaves no project, only a pending publisher; remove that from
  [TestPyPI's publishing page](https://test.pypi.org/manage/account/publishing/).

## Test Records

One row per run, newest last.

| Date | Template commit | Result | Notes |
| --- | --- | --- | --- |
