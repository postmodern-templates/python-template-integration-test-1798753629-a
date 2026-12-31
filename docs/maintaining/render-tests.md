# Render Tests

The render tests check this template without contacting GitHub or Azure DevOps: each renders the
template into a temporary directory with a set of answers and checks the output. PR Validation
runs them on every PR, and `mise run test` runs them locally. What needs a real repo, such as
whether a workflow runs, is left to [integration testing](integration-testing/index.md).

Most tests run once per entry in `tests/answer_matrix.py`'s `ANSWER_MATRIX`, a set of answer
combinations chosen to use every value of every question at least once. `INVALID_ANSWER_MATRIX`
lists combinations the questions' validators must reject.

## `tests/test_render.py`

| Test | Checks |
| --- | --- |
| `test_render_combination` | Each `ANSWER_MATRIX` entry renders, and the output passes every structural check (below) |
| `test_update_from_last_tag` | A copy at this repo's last release tag updates to the current template, and the result passes the same checks |
| `test_update_from_prerelease` | A copy at a prerelease updates with no `--vcs-ref`, as the `copier-update` task does |
| `test_update_reminds_to_sync_settings` | An update prints the `sync-repo-settings` reminder when it changes `.github/settings.yml`, and not otherwise |
| `test_update_from_release_line` | A copy at a maintenance line's release updates to a newer major on main, and its changesets list main's changes since the line branched, less the fixes the line already backported |
| `test_update_from_own_history` | A project whose history has the source's commits, as a template updating from itself does, updates and gets no changesets |
| `test_author_prestaged_as_contributor` | A public project's first copy credits its author in `.all-contributorsrc` and README.md |
| `test_leaf_fold_keeps_output` | A leaf template's folded `template/` renders the same Standard project as this template |
| `test_github_only_fold_keeps_output` | A GitHub-only template's folded `template/` renders the same GitHub Standard project as this template |
| `test_first_fold_removes_renamed_files` | A Template child updated to a leaf or GitHub-only template across a parent rename keeps no stale copy of the renamed file: its `template/` matches a folded copy of the parent's |
| `test_fold_mixed_condition` | `fold_gates.py` folds a condition that mixes a gate it knows with a comparison, test, or filter, and the folded file renders as the original does |
| `test_nested_template` | A Template child copies with its tasks, and a project copies from that child; a leaf child and a GitHub-only child also get folded gates and pass their own suite, and a GitHub-only child's copier.yml and `template/` name GitHub alone |

The structural checks, in `_check_all()`:

| Check | Function |
| --- | --- |
| Every TOML, JSON, and YAML file parses | `_check_structured_files()` |
| Workflows pass arbitre | `_check_arbitre()` |
| TOML passes tombi | `_check_tombi()` |
| Markdown passes rumdl | `_check_rumdl()` |
| `.github/settings.yml` passes gh-infra's validation | `_check_gh_infra()` |
| The docs build with Zensical | `_check_zensical_build()` |
| Links resolve, checked by lychee | `_check_lychee()` |

## `tests/test_content.py`

Checks the rendered content and config agree with each other, per `ANSWER_MATRIX` entry.

| Test | Checks |
| --- | --- |
| `test_nav_completeness` | `zensical.toml`'s nav and the `docs/` tree list the same pages |
| `test_hook_tools_available` | Every tool a prek hook runs is installed by mise |
| `test_prek_pins_renovate_can_update` | Every prek hook is local or builtin, so `mise.toml` pins its tool where Renovate can update it |
| `test_github_only_template_omits_azdo` | A template whose projects are always on GitHub (`template_offers_azdo: false`) names GitHub alone in its README, docs, and copier.yml |
| `test_lychee_skips_own_docs` | The lychee hook's exclude for the project's own docs also skips `zensical.toml`'s `site_url`, which has no trailing slash |
| `test_python_lint_clean` | Every Python file passes the render's own `ruff check` and `ruff format` |
| `test_typos_skips_test_records_hashes` | A Template project's typos config skips the commit hash in an integration-test Test Records row and still checks the rest of the row |
| `test_azdo_pipelines_registered` | Every Azure Pipelines file has a matching `_tasks` entry that registers it |
| `test_azdo_api_urls_use_project_id` | Azure Pipelines REST calls name the project by ID, not by name |
| `test_renovate_parent_dependencies_listed` | Renovate's parent-dependencies rule lists every dependency the template pins |
| `test_template_keeps_jinja_tooling` | Every Template project, whatever platforms it offers, gets VS Code's Jinja file associations and a Renovate manager for mise-action's version pin in each `.jinja` workflow |
| `test_no_release_tooling_without_releases` | A project that doesn't publish releases gets no release tooling, no mike, and no maintenance-line wiring or docs |
| `test_release_lines_wired` | A project that publishes releases, Template or Standard, runs its release workflows or pipeline on `release/*`, protects those branches on GitHub, leaves the release branch and PR out of `knope.toml`, has a `start-release-line` task, and documents maintenance lines |
| `test_cli_retries_transient_errors` | A Template project's integration-test scripts retry a `gh` or `az` call that fails with a 5xx or 499 response or a dropped connection, and no other failure |
| `test_azdo_requeues_expired_pr_policy` | A Template project's Azure DevOps integration test queues a new PR Validation build when a merge to main expires the last one's result, once per stale build |
| `test_key_vault_passes_data_answers` | A Template project's Key Vault integration test adds each `--data QUESTION=ANSWER` answer to its test repo's copy, after the Key Vault one, and rejects a malformed one |
| `test_copier_update_stays_within_major` | Every project's `scripts/copier_update.py` updates to the newest parent release by default, to the newest in the parent's current major with `--within-major` or on a `release/<major>.x` branch, and to an explicit `--vcs-ref` as given |
| `test_copier_update_report` | Every project's `scripts/copier_update.py --report`, the Copier Update Check's notification body, names the newest release in the current parent major apart from a new major |
| `test_key_vault_wiring` | Each job that reads a secret fetches it from Key Vault, or none does |
| `test_before_migrations_read_no_answers` | No before-stage migration's `when:` reads an answer, which Copier leaves unset there |

## `tests/test_python.py`

Checks the Python package that Standard projects get.

| Test | Checks |
| --- | --- |
| `test_package_layout` | `pyproject.toml` names the package by `package_name`, and `src/` holds it, with `py.typed`, under its import name; uv resolves only releases at least 7 days old, and pytest runs in strict mode with warnings as errors, with failure annotations on GitHub |
| `test_ci_tests_every_maintained_python` | PR Validation tests each Python version `pyproject.toml`'s classifiers list, in a matrix, offline and with no version pinned; on GitHub, branch protection requires `python-tests-passed`, which gathers the matrix's results, and with `code_coverage` the job summary shows the coverage report; a job tests the direct dependencies' lowest allowed versions, and its failure fails the build (on GitHub, through `python-tests-passed`); a job tests each free-threaded build with the GIL off when `pyproject.toml` has a Free Threading classifier, and `python-tests-passed` (or, on Azure DevOps, the test step) fails on its failures only from `3 - Stable` up |
| `test_python_versions_maintained` | `python_versions.py` supports each maintained Python 3 minor that `requires-python` allows, across its specifier forms, given fixed endoflife.date data |
| `test_python_versions_rejects_unknown_specifier` | `python_versions.py` fails on a `requires-python` form it can't read |
| `test_python_versions_ci_output` | `python_versions.py` writes GitHub's JSON list output and Azure Pipelines' matrix variable |
| `test_python_versions_free_threading_level` | `python_versions.py` reads each Free Threading classifier's level from its number, and 0 from no classifier or the bare parent one |
| `test_python_versions_free_threaded` | `python_versions.py` reads the Free Threading classifier's level, names the free-threaded build of each version from 3.14 up, and writes GitHub's `free_threaded` and `free_threaded_required` outputs and Azure Pipelines' matrix with `FREE_THREADING_REQUIRED`, listing none without the classifier |
| `test_python_versions_lowest_direct` | `python_versions.py --test --lowest-direct` runs pytest once, on the oldest listed Python, resolving each direct dependency to its lowest allowed version in an isolated environment instead of from `uv.lock` |
| `test_python_versions_warns_of_untested` | `python_versions.py` warns when `requires-python` allows a version older than every listed one |
| `test_python_versions_update_writes_the_pr` | A change to the maintained versions rewrites the classifiers as tombi formats them, raises `requires-python` past a version at its end of life, and writes the PR's title and body; no change writes no PR |
| `test_python_versions_raise_floor` | `python_versions.py` raises `requires-python`'s lower bound to the oldest listed minor, never lowers it, and keeps its other clauses, across its specifier forms |
| `test_python_versions_describe_floor_only` | Raising `requires-python` with no change to the listed versions still gets a PR title |
| `test_python_versions_copy_starts_at_oldest` | A copy raises `requires-python` to the oldest maintained minor and lists each one, and changes nothing when endoflife.date is unreachable |
| `test_monthly_maintenance_updates_python_versions` | Monthly Maintenance's Python Versions Update job opens a PR for a change to the supported versions, and on Azure DevOps notifies `APPRISE_URL`; a manual run can pick it alone |
| `test_monthly_maintenance_audits_dependencies` | Monthly Maintenance's Repo Health Check runs `uv audit` on `uv.lock`'s packages, even when an earlier check in the job fails |
| `test_knope_versions_the_package` | A release bumps `pyproject.toml` and the project's own entry in `uv.lock`, by its normalized name |
| `test_project_urls` | A GitHub project's `pyproject.toml` lists its changelog, docs, issues, and source under PEP 753's well-known labels, with its GitHub Pages site as the homepage; an Azure DevOps project lists none |
| `test_free_threading_classifier` | `free_threading_support` writes its level's Free Threading classifier into `pyproject.toml`, None writes none, and rewriting the version classifiers keeps it |
| `test_api_docs` | A project with `api_docs` gets `docs/reference/api.md`, listed in the nav, with mkdocstrings configured to read `src/` and mkdocstrings-python in Zensical's mise tool; one without gets none of it |
| `test_cli_layout` | A project that answers yes to `cli` gets cyclopts, a command named for the package's normalized name, `__main__.py`, and `tests/test_cli.py`; one that answers no has no runtime dependencies or command |
| `test_pypi_publishing` | A public GitHub Standard project with releases publishes to PyPI from a release tag and to TestPyPI from `main`: each upload job alone gets an OIDC token, in an environment `settings.yml` limits to `v*` tags or `main`, with `pypi_publish_review` the `pypi` environment requires the owner's approval, each build runs `mise run test-dist` before upload, both release paths dispatch the PyPI workflow, and `SECURITY.md` shows how to verify a file's attestation; every other project, and one that answers no to `publish_to_pypi`, gets none of it |
| `test_python_integration_test_edits` | The Python integration test's helpers drop a version's classifier and change the Free Threading level in a real Standard `pyproject.toml`, name the PR Validation jobs each listed version gets, and read the package's version from `uv.lock` |
| `test_testpypi_integration_test_helpers` | The TestPyPI integration test's helpers name the project and development versions as PyPI does, check each file's Integrity API provenance against the repo's TestPyPI workflow and environment, and print the runbook's Test Records row |
| `test_template_projects_get_no_package` | A Template project gets no `pyproject.toml` or `src/` |
| `test_starter_project_passes_its_checks` | The starter package locks with uv, passes its tests through the `test` task (writing `coverage.xml` with branch coverage) and ty, its command and `python -m` run, `check_dist.py` builds a wheel that passes the tests and runs the command, the tests pass at the lowest dependency versions, with cyclopts at its `5.0.0` floor, without changing `uv.lock`, its docs build documents the package on the API reference page, its `uv.lock` matches Knope's regex, `python_versions.py --update` leaves tombi-clean classifiers from the live API, and its tests pass on each free-threaded build from 3.14 up with the GIL off; needs network access to PyPI, endoflife.date, and uv's Python downloads |

## `tests/test_validators.py`

| Test | Checks |
| --- | --- |
| `test_invalid_combination_rejected` | Each `INVALID_ANSWER_MATRIX` entry is rejected with its expected error |

## `tests/test_answer_matrix_coverage.py`

| Test | Checks |
| --- | --- |
| `test_answer_matrix_covers_all_choices` | Every choice of every question appears in some `ANSWER_MATRIX` entry |
| `test_warn_on_unanswered_required_questions` | Warns about a question with no default that no entry answers |
