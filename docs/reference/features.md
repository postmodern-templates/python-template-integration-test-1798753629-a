# Features

## Core

### Support for Multiple CI/CD Platforms

- GitHub **Recommended**
    - Creating repos under both users and orgs is supported
- Azure DevOps **Deprecated**
    - See [Azure DevOps Limitations](azure-devops.md) for the features it lacks and why it's being phased out

### Support for Public (Open-Source) and Private (Closed-Source) Repositories

Both public (open-source) and private (closed-source) repos are supported. See [`project_visibility`](template-questions.md#project_visibility-public-private) for what differs.

### Support for Existing Projects

The template can create a new project or apply to an existing repo. See [Applying to an Existing Project](../getting-started/existing-project.md).

### Support for Template Updates

[Copier](https://github.com/copier-org/copier) keeps projects in sync with their parent template. A scheduled GitHub Actions workflow/Azure DevOps pipeline checks for new template releases, and `mise run copier-update` applies them. See [Updating from the Parent Template](../maintaining/updating-from-template.md).

### Support for Child/Recursive Templates

Build your own template from this one; it can keep receiving this template's updates. See [Template Projects](#template-projects) and [Extending This Template](../maintaining/extending-the-template.md).

### Project Lifecycle

A project's [`lifecycle`](template-questions.md#lifecycle-pre-alpha-alpha-beta-stable-inactive) (Pre-Alpha, Alpha, Beta, Stable, or Inactive) drives a managed notice at the top of the README. Lifecycle only moves forward (Pre-Alpha to Alpha to Beta to Stable); Inactive is reachable from any state. Change it with `mise run set-lifecycle`.

### AI Agent Instructions

Optionally (via [`agent_instructions`](template-questions.md#agent_instructions-yes-no)), an `AGENTS.md` describes the project's conventions for AI coding agents.

### Code Coverage Reporting

Optionally (via [`code_coverage`](template-questions.md#code_coverage-yes-no)), PR validation publishes a Cobertura `coverage.xml` from the repo root to [Codecov](https://about.codecov.io/) on GitHub, or to Azure Pipelines' built-in coverage reporting on Azure DevOps. In a Standard project, `mise run test` writes it through [pytest-cov](https://github.com/pytest-dev/pytest-cov), measuring branch coverage, and on GitHub the job summary shows the coverage report; a Template project's own test command has to produce it.

### Azure Key Vault Secrets

Optionally (via [`secrets_store`](template-questions.md#secrets_store-platform-secrets-azure-key-vault)), CI reads its secrets from an Azure Key Vault at run time instead of from platform secrets, signing in through a federated identity, so no Azure credential is stored on either platform. See [Azure Key Vault](../secret-management/azure-key-vault.md).

## Python Package

A Standard project is a Python package, named by [`package_name`](template-questions.md#package_name):

- A `src/` layout, with a `py.typed` marker so type checkers read the package's annotations
- On GitHub, project URLs in `pyproject.toml` for the source, issues, docs, and changelog, which PyPI shows on the project's page
- Builds via [uv](https://docs.astral.sh/uv/)'s `uv_build` backend; `uv.lock` pins every dependency, and CI installs from it with `--locked`. uv resolves only releases at least 7 days old (`exclude-newer`), the same wait Renovate applies, so a malicious release is usually pulled before it reaches the lockfile
- Tests via [pytest](https://docs.pytest.org/) (`mise run test`), in strict mode with warnings as errors, which PR Validation runs (on GitHub, marking each failure on the PR's diff), in parallel, on each Python minor version that `pyproject.toml`'s `Programming Language :: Python :: 3.X` classifiers list. Monthly Maintenance keeps that list to the versions python.org maintains, per [endoflife.date](https://endoflife.date/python), that `requires-python` allows, and `requires-python`'s lower bound to the oldest of them. When a version is released, it opens a PR that adds it to the classifiers; when one reaches its end of life, the PR drops it and raises `requires-python` past it. On Azure DevOps it also notifies `APPRISE_URL`. PR Validation warns when `requires-python` allows a version older than every listed one. A new project starts with every maintained version listed, and `requires-python` at the oldest
- With a `Programming Language :: Python :: Free Threading` classifier in `pyproject.toml` (set by [`free_threading_support`](template-questions.md#free_threading_support-none-1-unstable-2-beta-3-stable-4-resilient) on a new project), tests on free-threaded Python (3.14t and later) with the GIL off, in PR Validation (`mise run test-free-threaded`); from the classifier's `3 - Stable` up, a failure blocks the merge
- Tests at each direct dependency's lowest allowed version, on the oldest supported Python, in PR Validation (`mise run test-lowest`), so the code can't outgrow a lower bound in `pyproject.toml` unnoticed while `uv.lock` holds the newest versions
- With [`api_docs`](template-questions.md#api_docs-yes-no), an API reference page in the docs, generated from the package's docstrings by [mkdocstrings](https://mkdocstrings.github.io/)
- Type checking via [ty](https://github.com/astral-sh/ty) (`mise run type-check`), on each commit that changes Python and in every PR Validation run
- With [`cli`](template-questions.md#cli-yes-no), a command-line interface built with [cyclopts](https://cyclopts.readthedocs.io/), installed as a command named for the package, with a sample command and its tests
- With releases, Knope bumps the version in `pyproject.toml` and `uv.lock` along with the changelog
- With [`publish_to_pypi`](template-questions.md#publish_to_pypi-yes-no), publishing to [PyPI](https://pypi.org/) on each release, prereleases included, and of a development build of each push to `main` to [TestPyPI](https://test.pypi.org/), through trusted publishing, with no stored token; see [Releasing](../maintaining/releasing.md#publishing-to-pypi)

## Repository Management

- Creation of new repos and branches
- Repo settings and branch protection (on GitHub, applied from `.github/settings.yml` by [gh-infra](https://github.com/babarot/gh-infra)); see [Manual Repo Settings](manual-repo-settings.md)
- On Azure DevOps, a build validation policy requiring PR Validation to pass before a PR completes, with a Project Administrator override
- Creation of useful non-default issue labels: `awaiting pr` and `blocked`
- On public GitHub repos, [CodeQL](https://codeql.github.com/) code scanning and private vulnerability reporting are enabled
- Contributor management and crediting via [All Contributors](https://allcontributors.org/)
- Dependency updates via [Renovate](https://www.mend.io/renovate/); the [GitHub Marketplace
  App](https://github.com/marketplace/renovate/) on GitHub, a self-hosted scheduled pipeline on
  Azure DevOps
- `mise run renovate-lookup`, a local Renovate dry run that shows which dependencies it detects before you push
- Locked tool installs: `mise.lock` records each mise tool's download and checksum, CI installs with `--locked`, and each Renovate PR is relocked before it's validated (by a workflow on GitHub, by Renovate's own run on Azure DevOps)
- A monthly repo health check that link-checks the whole repo and checks each pinned tool version against [OSV.dev](https://osv.dev/) with `mise audit`, plus, in a Standard project, each package `uv.lock` pins with `uv audit`
- On GitHub, each scheduled workflow re-enables itself on each scheduled run, so GitHub doesn't disable it after 60 days without repo activity
- Notifications via [apprise-go](https://github.com/unraid/apprise-go), a Go port of [Apprise](https://github.com/caronc/apprise) (Slack, Teams, email, and many more) when a template update is available (with `template_update_alerts`), plus on Azure DevOps when Renovate opens PRs and when a docs PR merges or needs attention; `mise run provision-secrets` sets the secrets these need (see [Secrets and Tokens](token-permissions.md))

## Documentation

Documentation is set up with [Zensical](https://zensical.org/), the successor to the end-of-life [mkdocs-material](https://squidfunk.github.io/mkdocs-material/).

- Multiple choices of documentation target:
    - GitHub Pages: built and versioned for each release, keeping earlier versions
    - A `docs-site` folder in the repo: rendered HTML for offline use, rebuilt from the latest `main`
    - None (Standard projects only): no site; `docs/` stays as Markdown in the repo
- Local preview via `mise run docs-server`
- Fonts served from the docs site itself, so readers' browsers never contact Google
- Starter pages for prerequisites, branching, releasing, updating from the parent template, secrets, and manual repo settings

## Code Management and Formatting

- Repo-local dev tool installation via [mise](https://github.com/jdx/mise), with tool caches kept under `.cache/`; see [Development](../maintaining/development.md)
- Linting and formatting on every commit via [prek](https://prek.j178.dev/):
    - Commit message linting via [committed](https://github.com/crate-ci/committed)
    - GitHub Actions linting and security checks via [arbitre](https://github.com/jdx/arbitre)
    - `.github/settings.yml` validation via [gh-infra](https://github.com/babarot/gh-infra) (GitHub only); PR Validation also reminds you to apply a changed file after merging
    - Link checking via [lychee](https://github.com/lycheeverse/lychee)
    - Markdown linting via [rumdl](https://github.com/rvben/rumdl)
    - Python linting and formatting via [Ruff](https://github.com/astral-sh/ruff)
    - Python type checking via [ty](https://github.com/astral-sh/ty) (Standard projects only)
    - Secret scanning via [betterleaks](https://github.com/betterleaks/betterleaks), which also runs in PR Validation; see [Secret Management](../secret-management/index.md#keeping-secrets-out-of-the-repo)
    - Shell script linting via [ShellCheck](https://github.com/koalaman/shellcheck)
    - Spell checking via [typos](https://github.com/crate-ci/typos)
    - TOML linting and formatting via [Tombi](https://github.com/tombi-toml/tombi)
    - YAML linting via [ryl](https://github.com/owenlamont/ryl)
    - General hygiene: merge conflict markers, trailing whitespace, final newlines, byte order marks, LF line endings, and filename case conflicts

## CI/CD

- PR validation: the PR title must be a [Conventional Commit](https://www.conventionalcommits.org/), and prek runs against every file the PR changes, or every file when a tool pin or tool config changes (link checks run on every file only when lychee's own pin or config changes)
- Version number calculation, changelog updating, releasing, and tagging via
  [Knope](https://knope.tech/): each push to `main` updates a release PR, and merging it publishes the release; see [Releasing](../maintaining/releasing.md)
- A manually triggered prerelease (alpha, beta, or rc) workflow/pipeline
- Maintenance lines (`release/<major>.x` branches) that release fixes for an older major with their own release PR; see [Branching](../maintaining/branching.md#maintenance-lines)
- On GitHub, immutable releases: each published release's tag and assets are locked, and GitHub signs a release attestation that `gh release verify` checks; see [Verifying a Release](../maintaining/releasing.md#verifying-a-release)
- On GitHub, third-party actions are pinned to commit SHAs, and Renovate keeps those pins current

## Support Files

- `.gitignore`, set to ignore macOS `.DS_Store` files, Windows `Thumbs.db` files, tool caches, and Python bytecode caches, plus, in Standard projects, `.venv/` and build output
- `CHANGELOG.md`, maintained by Knope
- `AGENTS.md`, instructions for AI coding agents
- `CODE_OF_CONDUCT.md`, derived from [The Contributor Covenant](https://www.contributor-covenant.org/) (public projects only)
- `CONTRIBUTING.md`, a guide for first-time contributors (public projects only)
- Issue forms for bug reports, feature requests, and questions, plus a chooser link for private vulnerability reports (public projects only)
- A pull request template reminding contributors that PR titles must be Conventional Commits (public projects only)
- `LICENSE`, a copy of the [MIT License](https://choosealicense.com/licenses/mit/) (public projects only)
- `README.md`, laid out for a product (Standard projects) or a template (Template projects)
- `SECURITY.md`, pointing vulnerability reports to GitHub's private reporting (public projects only)

## Template Projects

Choosing `project_type: Template` adds tooling for building and maintaining a template of your own (see [Development](../maintaining/development.md#tasks) for the full task list):

- An unrendered copy of the parent template's `template/` directory, so your template starts from (and can keep receiving) everything above. A leaf template (`extensible_template: No`) gets it without the template-only files or the project-type conditions in the rest, since its projects are never templates
- A pytest render-validation suite that renders every answer combination in an answer matrix and checks the output (`mise run test`)
- [Integration tests](../maintaining/integration-testing/index.md) that create real throwaway repos on GitHub or Azure DevOps (`mise run integration-test-gh` / `mise run integration-test-azdo`)
- `mise run template-docs-server`, a live preview of your template's docs rendered under every answer combination
- Python linting and formatting via Ruff for the template's own scripts and tests
- On every `copier update`, any parent template change worth releasing is turned into a Knope changeset, so it reaches your own changelog and version bump instead of disappearing into a single update commit

## Editor Configuration

[Visual Studio Code](https://code.visualstudio.com/) settings and extension recommendations are included.
