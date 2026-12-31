# Releasing

[Knope](https://knope.tech/) computes versions, updates the changelog, and publishes
GitHub Releases from
[Conventional Commits](https://www.conventionalcommits.org/).

## Normal Releases

Every push to `main` opens or updates a release PR (branch `knope/release`) for the next
version, computed from the commit messages since the last release:

- `fix:` bumps the patch version, `feat:` bumps minor, and a `!` or `BREAKING CHANGE:` commit
  bumps major.
- Before `1.0.0`, each shifts down one place: a breaking change bumps minor (`0.1.2` to
  `0.2.0`), and `feat:` and `fix:` both bump patch (`0.2.0` to `0.2.1`).
- Renovate's `chore(deps):` PRs add a `Dependency-Update:` footer for each bump, so they bump
  patch too, under a **Dependencies** heading.
- Changesets from [template updates](updating-from-template.md) are included.

Merging the release PR tags and publishes the release.

A push with nothing release-worthy, such as a `docs:` commit or a `chore:` commit other than
Renovate's, logs "Nothing to release yet." and leaves the release PR as it is.

Each push to `main` also adds a commit to the release PR, authored as `github-actions[bot]`.
GitHub holds the PR's required check on each of those commits until someone clicks **Approve
and run workflow** in the Actions tab, and branch protection blocks the merge until then. That's
the cost of not needing a repo-wide Personal Access Token, which enterprise accounts often can't
use.

The changelog dates each release by the day its release PR was last rebuilt, not the day it
merged, so a release PR left open with no pushes to its base branch releases under an earlier
date. To date it today, rebuild the PR just before merging:
on GitHub, re-run the newest push-triggered run of the "Release (Auto): Prepare Release PR"
workflow on the PR's base branch; on Azure DevOps, run the "Release (Auto) - Prepare & Publish
Release" pipeline on that branch with the label `none`.

## Prereleases

To cut a prerelease (`alpha`, `beta`, or `rc`), run the "Release (Auto): Prepare Release PR" workflow from the Actions tab on GitHub, or the
"Release (Auto) - Prepare & Publish Release" pipeline from Azure Pipelines on Azure DevOps, and choose a label (on Azure DevOps, a label other than `none`). Each run increments that label's number (`1.1.0-alpha.0`, then
`.1`). The same label can't run twice at the same commit, so push a new commit first; a
different label (`alpha` to `beta`) can run at any commit.

## Graduating to 1.0.0

While the lifecycle is Pre-Alpha, Alpha, or Beta, commits only bump the minor or patch version
(see [Normal Releases](#normal-releases)), so Knope never reaches `1.0.0` on its own. When you're
ready, run `mise run set-lifecycle` and choose `Stable`. That sets
`.config/knope-release-override.json` to `1.0.0`. Once that change is on `main`, the release PR
proposes `1.0.0`, and prereleases count up toward it (`1.0.0-rc.0`, `1.0.0-rc.1`). Merging the
release PR publishes it.

The same file pins any other version: change the version in it and merge. Knope ignores it once
the released version reaches it, so it never needs removing.

## Releasing from a Line

A [maintenance line](branching.md#maintenance-lines), `release/<major>.x`, releases the same way
as `main`: each push to it opens or updates its own release PR, from branch
`knope/release-<major>.x`, and merging that PR publishes the release. Knope computes the version
from the line's own last release, so a line's fixes and `main`'s never mix. A line differs from
`main` in these ways:

- It releases only its own major. When its commits would bump past it, as a breaking change
  does after `1.0.0`, its release PR fails; revert that change on the line.
- Prereleases run from `main` only.
- `.config/knope-release-override.json` applies to `main` only.
- Its changelog entries stay on its branch; `main`'s `CHANGELOG.md` doesn't list them.
- On GitHub, the **Latest** badge stays on the newest release, and the
  line's docs publish under the release's version and its major's alias (such as `1.x`),
  leaving `latest` on the newest release.

## Verifying a Release

On GitHub, `.github/settings.yml` turns on [immutable
releases](https://docs.github.com/en/code-security/supply-chain-security/understanding-your-software-supply-chain/immutable-releases).
Once a release is published, its tag can't move or be deleted and its assets can't change, and
GitHub signs a release attestation recording the tag, commit, and assets. Its title and notes
stay editable. Deleting a release frees its tag for deletion, but never for reuse. Immutability
covers only releases published after it's turned on.

To check the latest release against its attestation, run this in a clone:

```sh
gh release verify
```

Pass a tag, such as `gh release verify v1.2.0`, to check an older one.

## Publishing to PyPI

With [`publish_to_pypi`](../reference/template-questions.md#publish_to_pypi-yes-no), each release, prereleases and maintenance lines' included,
publishes the package to [PyPI](https://pypi.org/): the release workflow dispatches "Release
(Auto): Publish to PyPI" on the release's tag, which builds the package at the tag's version,
runs the tests against the built wheel (`mise run test-dist`), and uploads it with a
[PEP 740](https://peps.python.org/pep-0740/) attestation. Each push to
`main` publishes a development build to [TestPyPI](https://test.pypi.org/), versioned past the
last release (`1.2.3` builds as `1.2.4.dev<run number>`).

To install the newest one, set the package's name, the `name` in `pyproject.toml`:

```sh
PACKAGE=<package>
```

Then run:

```sh
pip install --pre --index-url https://test.pypi.org/simple/ --extra-index-url https://pypi.org/simple/ "$PACKAGE"
```

Both upload through [trusted publishing](https://docs.pypi.org/trusted-publishers/): PyPI
accepts a short-lived token from GitHub's OIDC provider in place of a stored API token. Each
index's trusted publisher names its workflow and an environment, `pypi` or `testpypi`, which
`.github/settings.yml` limits to `v*` tags and `main`. Until a project adds them, each upload
fails with `invalid-publisher`. To add them, on
[PyPI](https://pypi.org/manage/account/publishing/) and on
[TestPyPI](https://test.pypi.org/manage/account/publishing/), add a pending publisher with:

| Field | PyPI | TestPyPI |
| --- | --- | --- |
| PyPI Project Name | the `name` in `pyproject.toml` | the same |
| Owner and Repository name | this repo's | the same |
| Workflow name | `release-auto-publishpypi.yml` | `release-auto-publishtestpypi.yml` |
| Environment name | `pypi` | `testpypi` |

With [`pypi_publish_review`](../reference/template-questions.md#pypi_publish_review-yes-no), each publish to PyPI waits for a reviewer named on the `pypi`
environment in `.github/settings.yml`: in the "Release (Auto): Publish to PyPI" run, choose
**Review deployments**, then approve `pypi`.

The first upload creates the project. If one fails, run "Release (Auto): Publish to PyPI" from
the Actions tab on the release's tag (**Use workflow from > Tags**) to publish it again.

A version's files on PyPI never change: PyPI rejects a file whose name it has seen, even after
a deletion, and since July 2026 it rejects any new file for a release more than 14 days old.
So fix a broken or incomplete release with a new release, never by uploading a file by hand.
A hand upload would also lack the attestation, and PyPI's project page flags a release whose
files were published inconsistently. `SECURITY.md` shows users how to verify a file's
attestation.
