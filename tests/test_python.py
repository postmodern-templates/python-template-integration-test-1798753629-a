"""Checks the Python package that Standard projects get.

The end-to-end test locks and runs a rendered project with uv and updates its Python
versions, so it needs uv on PATH and network access to PyPI and endoflife.date. The
python_versions.py tests use fixed endoflife.date data instead.
"""

import importlib.util
import json
import re
import shlex
import shutil
import sys
import tomllib
from pathlib import Path

import pytest
import yaml
from conftest import RENDERABLE_ANSWERS, _run, rendered_params


def _is_standard(answers: dict) -> bool:
    return answers.get("project_type", "Standard") == "Standard"


def _first_standard() -> dict:
    return next(a for a in RENDERABLE_ANSWERS if _is_standard(a))


@pytest.fixture
def standard_render(_render_cache) -> Path:
    """Return the shared render of the first Standard ANSWER_MATRIX entry.

    Returns:
        Path to the rendered project.

    """
    return _render_cache(_first_standard())


def _knope_regex(rust_regex: str) -> re.Pattern:
    """Compile a Knope (Rust) regex, whose named groups Python spells (?P<name>).

    Returns:
        The compiled pattern.

    """
    return re.compile(rust_regex.replace("(?<", "(?P<"))


def _names(answers: dict) -> tuple[str, str]:
    """Return the package's distribution and import names for an entry.

    Returns:
        The distribution name and the import name, as copier.yml derives them.

    """
    package = answers.get(
        "package_name", re.sub(r"[-_.]+", "-", answers["repo_name"].lower())
    )
    return package, re.sub(r"[-_.]+", "_", package.lower())


@pytest.mark.parametrize("answers", rendered_params(_is_standard))
def test_package_layout(rendered, answers):
    """pyproject.toml names the package, and src/ holds it under its import name.

    uv also waits 7 days for a release, as Renovate does, pytest runs in strict mode
    with warnings as errors, and on GitHub it annotates each failure on the PR's diff.
    """
    package, module = _names(answers)
    project = tomllib.loads((rendered / "pyproject.toml").read_text("utf-8"))
    assert project["tool"]["uv"]["exclude-newer"] == "7 days"
    dev = project["dependency-groups"]["dev"]
    annotations = "pytest-github-actions-annotate-failures==0.4.3"
    github = answers["developer_platform"] == "GitHub"
    assert (annotations in dev) == github
    pytest_config = project["tool"]["pytest"]
    assert pytest_config["strict"] is True
    assert pytest_config["filterwarnings"] == ["error"]
    assert project["project"]["name"] == package
    assert project["project"]["version"] == "0.0.0"
    assert (rendered / "src" / module / "__init__.py").is_file()
    assert (rendered / "src" / module / "py.typed").is_file()
    assert list((rendered / "tests").glob("test_*.py"))


@pytest.mark.parametrize("answers", rendered_params(_is_standard))
def test_ci_tests_every_maintained_python(rendered, answers):
    """PR Validation tests each Python pyproject.toml's classifiers list, in a matrix.

    No version is pinned in CI, and listing them needs no network. On GitHub, branch
    protection requires the job that gathers the matrix's results, and with code
    coverage the job summary shows the coverage report. A job tests the direct
    dependencies' lowest allowed versions, and its failure fails the build. Another
    tests each free-threaded build with the GIL off, and the build fails on its
    failures only from the Free Threading classifier's 3 - Stable up, which
    python_versions.py reports.
    """
    listing = "python scripts/python_versions.py --exclude-running --format "
    if answers["developer_platform"] == "GitHub":
        ci_path = rendered / ".github" / "workflows" / "test-auto-prvalidation.yml"
        ci = yaml.safe_load(ci_path.read_text(encoding="utf-8"))
        jobs = ci["jobs"]
        steps = jobs["python-versions"]["steps"]
        assert any(listing + "github" in s.get("run", "") for s in steps)
        matrix = jobs["python-tests"]["strategy"]["matrix"]["python"]
        assert "fromJSON(needs.python-versions.outputs.versions)" in matrix
        assert jobs["python-tests-passed"]["if"] == "always()"
        settings = yaml.safe_load(
            (rendered / ".github" / "settings.yml").read_text(encoding="utf-8")
        )
        rules = yaml.safe_dump(settings)
        assert "context: python-tests-passed" in rules
        # python-tests-passed, which branch protection requires, gathers both
        # lowest-dependencies and free-threaded-tests, and decides whether a
        # free-threaded failure blocks.
        assert "lowest-dependencies" not in rules
        assert "free-threaded-tests" not in rules
        assert jobs["lowest-dependencies"]["steps"][-1]["run"] == "mise run test-lowest"
        free = jobs["free-threaded-tests"]
        assert free["steps"][-1]["env"]["PYTHON_GIL"] == "0"
        matrix = free["strategy"]["matrix"]["python"]
        assert "fromJSON(needs.python-versions.outputs.free_threaded)" in matrix
        gate = jobs["python-tests-passed"]
        assert "lowest-dependencies" in gate["needs"]
        assert "free-threaded-tests" in gate["needs"]
        check = gate["steps"][-1]
        assert check["env"]["LOWEST"] == "${{ needs.lowest-dependencies.result }}"
        assert '[ "$LOWEST" != success ]' in check["run"]
        required = "needs.python-versions.outputs.free_threaded_required"
        assert required in check["env"]["FREE_THREADED_REQUIRED"]
        assert '[ "$FREE_THREADED_REQUIRED" = true ]' in check["run"]
        outputs = jobs["python-versions"]["outputs"]
        assert "free_threaded_required" in outputs
        summary = 'coverage report --format=markdown >> "$GITHUB_STEP_SUMMARY"'
        runs = "\n".join(s.get("run", "") for s in jobs["tests"]["steps"])
        assert (summary in runs) == bool(answers.get("code_coverage")), runs
    else:
        ci_path = rendered / ".azurepipelines" / "test-auto-prvalidation.yml"
        ci = yaml.safe_load(ci_path.read_text(encoding="utf-8"))
        jobs = {j["job"]: j for j in ci["stages"][0]["jobs"]}
        steps = jobs["python_versions"]["steps"]
        assert any(listing + "azdo" in s.get("bash", "") for s in steps)
        matrix = jobs["python_tests"]["strategy"]["matrix"]
        assert "outputs['versions.matrix']" in matrix
        step = jobs["lowest_dependencies"]["steps"][-1]
        assert step["bash"] == "mise run test-lowest"
        # A failure fails the PR's build validation.
        assert "continueOnError" not in step
        free = jobs["free_threaded_tests"]
        run = next(s for s in free["steps"] if "bash" in s and "pytest" in s["bash"])
        # The step itself decides, from the matrix's FREE_THREADING_REQUIRED, whether a
        # failure fails the build.
        assert "continueOnError" not in run
        assert '[ "$FREE_THREADING_REQUIRED" = true ]' in run["bash"]
        assert "task.complete result=SucceededWithIssues" in run["bash"]
        assert run["env"]["PYTHON_GIL"] == "0"
        matrix = free["strategy"]["matrix"]
        assert "outputs['free_threaded.matrix']" in matrix
    text = ci_path.read_text(encoding="utf-8")
    assert not re.search(r"--python \d", text), "CI pins a Python version"


def _python_versions(rendered: Path):
    """Import a render's scripts/python_versions.py.

    Returns:
        The module.

    """
    path = rendered / "scripts" / "python_versions.py"
    spec = importlib.util.spec_from_file_location("python_versions", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# endoflife.date's releases, as of 3.15's release: newest first, as the API lists them.
RELEASES = [
    {"name": name, "isEol": eol}
    for name, eol in [
        ("3.15", False),
        ("3.14", False),
        ("3.13", False),
        ("3.12", False),
        ("3.11", False),
        ("3.10", True),
        ("3.9", True),
        ("2.7", True),
    ]
]


@pytest.mark.parametrize(
    ("requires_python", "expected"),
    [
        (">=3.11", ["3.11", "3.12", "3.13", "3.14", "3.15"]),
        (">=3.9", ["3.11", "3.12", "3.13", "3.14", "3.15"]),
        (">=3.12,<3.15", ["3.12", "3.13", "3.14"]),
        (">3.11", ["3.11", "3.12", "3.13", "3.14", "3.15"]),
        ("~=3.13", ["3.13", "3.14", "3.15"]),
        ("==3.13.*", ["3.13"]),
        (">=3.11, !=3.12.*", ["3.11", "3.13", "3.14", "3.15"]),
    ],
)
def test_python_versions_maintained(standard_render, requires_python, expected):
    """Each maintained Python 3 minor that requires-python allows is supported.

    `>3.11` allows 3.11's later patch releases, so it keeps 3.11.
    """
    module = _python_versions(standard_render)
    assert module.maintained(RELEASES, requires_python) == expected


def test_python_versions_rejects_unknown_specifier(standard_render):
    """A requires-python form the script can't read fails loudly, not silently."""
    module = _python_versions(standard_render)
    with pytest.raises(ValueError, match="Unsupported requires-python clause"):
        module.maintained(RELEASES, ">=3.11; python_version")


def test_python_versions_ci_output(standard_render, tmp_path, monkeypatch, capsys):
    """GitHub gets a JSON list output, and Azure Pipelines a matrix variable."""
    module = _python_versions(standard_render)
    output = tmp_path / "github_output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    module.emit(["3.11", "3.12"], "github")
    assert output.read_text(encoding="utf-8") == 'versions=["3.11", "3.12"]\n'
    module.emit(["3.11"], "azdo")
    variable = "##vso[task.setvariable variable=matrix;isOutput=true]"
    line = next(x for x in capsys.readouterr().out.splitlines() if variable in x)
    matrix = json.loads(line.removeprefix(variable))
    assert matrix == {"py3_11": {"PYTHON_VERSION": "3.11"}}


def _free_threading_project(text: str, level: str | None) -> str:
    """Give a pyproject.toml's text this Free Threading level, or none.

    Returns:
        The new text.

    """
    text = re.sub(
        r'\n  "Programming Language :: Python :: Free Threading :: [^"]*",', "", text
    )
    if level is None:
        return text
    last = '  "Programming Language :: Python :: 3.15",\n'
    entry = f'  "Programming Language :: Python :: Free Threading :: {level}",\n'
    return text.replace(last, last + entry)


def test_python_versions_free_threading_level(standard_render):
    """The Free Threading classifier's level comes from its number, 0 without one."""
    module = _python_versions(standard_render)
    text = (standard_render / "pyproject.toml").read_text(encoding="utf-8")
    assert module.free_threading_level(_free_threading_project(text, None)) == 0
    for level in ("1 - Unstable", "2 - Beta", "3 - Stable", "4 - Resilient"):
        project = _free_threading_project(text, level)
        assert module.free_threading_level(project) == int(level[0]), level
    # The bare parent classifier declares no level.
    bare = _free_threading_project(text, None).replace(
        '"Programming Language :: Python :: 3 :: Only",',
        '"Programming Language :: Python :: 3 :: Only",\n'
        '  "Programming Language :: Python :: Free Threading",',
    )
    assert module.free_threading_level(bare) == 0


@pytest.mark.parametrize(
    ("level", "listed", "required"),
    [
        (None, [], "false"),
        ("2 - Beta", ["3.14t", "3.15t"], "false"),
        ("3 - Stable", ["3.14t", "3.15t"], "true"),
    ],
)
def test_python_versions_free_threaded(
    standard_render, tmp_path, monkeypatch, capsys, level, listed, required
):
    """--free-threaded lists each 3.14-up build the classifier's level calls for.

    It lists none without the classifier. GitHub gets free_threaded and
    free_threaded_required, and Azure Pipelines a matrix whose entries carry
    FREE_THREADING_REQUIRED; failures count from 3 - Stable up.
    """
    module = _python_versions(standard_render)
    assert module.free_threaded(["3.12", "3.13", "3.14", "3.15"]) == [
        "3.14t",
        "3.15t",
    ]
    pyproject = _project_copy(standard_render, tmp_path, monkeypatch, [])
    pyproject.write_text(
        _free_threading_project(pyproject.read_text(encoding="utf-8"), level),
        encoding="utf-8",
    )
    output = tmp_path / "github_output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setattr(
        sys, "argv", ["python_versions.py", "--free-threaded", "--format", "github"]
    )
    assert module.main() == 0
    lines = output.read_text(encoding="utf-8").splitlines()
    assert lines == [
        f"free_threaded={json.dumps(listed)}",
        f"free_threaded_required={required}",
    ]
    capsys.readouterr()
    monkeypatch.setattr(
        sys, "argv", ["python_versions.py", "--free-threaded", "--format", "azdo"]
    )
    assert module.main() == 0
    variable = "##vso[task.setvariable variable=matrix;isOutput=true]"
    line = next(x for x in capsys.readouterr().out.splitlines() if variable in x)
    matrix = json.loads(line.removeprefix(variable))
    assert matrix == {
        "py" + v.replace(".", "_"): {
            "PYTHON_VERSION": v,
            "FREE_THREADING_REQUIRED": required,
        }
        for v in listed
    }
    # With nothing to test, --test --free-threaded says why and passes.
    if not listed:
        monkeypatch.setattr(
            sys, "argv", ["python_versions.py", "--test", "--free-threaded"]
        )
        assert module.main() == 0
        assert "declares no free-threading support" in capsys.readouterr().out


@pytest.mark.parametrize("answers", rendered_params(_is_standard))
def test_free_threading_classifier(rendered, answers):
    """free_threading_support writes its level's classifier into pyproject.toml.

    None writes none, and rewriting the version classifiers keeps it.
    """
    text = (rendered / "pyproject.toml").read_text(encoding="utf-8")
    classifiers = tomllib.loads(text)["project"]["classifiers"]
    level = answers.get("free_threading_support", "None")
    free = [c for c in classifiers if "Free Threading" in c]
    expected = (
        []
        if level == "None"
        else [f"Programming Language :: Python :: Free Threading :: {level}"]
    )
    assert free == expected
    module = _python_versions(rendered)
    rewritten = module.with_versions(text, ["3.12", "3.16"])
    assert [
        c for c in tomllib.loads(rewritten)["project"]["classifiers"] if "Free" in c
    ] == expected


def test_python_versions_lowest_direct(standard_render, tmp_path, monkeypatch):
    """--test --lowest-direct runs pytest once, on the oldest listed Python.

    uv resolves each direct dependency to its lowest allowed version in an isolated
    environment, not from uv.lock, so the lockfile stays as it is.
    """
    module = _python_versions(standard_render)
    _project_copy(standard_render, tmp_path, monkeypatch, ["--test", "--lowest-direct"])
    commands = []

    def run(command, **_kwargs):
        commands.append(command)
        return module.subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(module.shutil, "which", lambda _name: "uv")
    monkeypatch.setattr(module.subprocess, "run", run)
    assert module.main() == 0
    oldest = module.listed_versions(
        (tmp_path / "pyproject.toml").read_text(encoding="utf-8")
    )[0]
    assert commands == [
        [
            "uv",
            "run",
            "--isolated",
            "--resolution",
            "lowest-direct",
            "--managed-python",
            "--python",
            oldest,
            "pytest",
        ]
    ]


def test_python_versions_warns_of_untested(standard_render):
    """requires-python allowing a minor older than every listed one draws a warning."""
    module = _python_versions(standard_render)
    assert module.untested_warnings(">=3.11", ["3.11", "3.12"]) == []
    warnings = module.untested_warnings(">=3.10", ["3.11", "3.12"])
    assert len(warnings) == 1
    assert "allows Python 3.10" in warnings[0]


def _project_copy(rendered: Path, tmp_path, monkeypatch, module_args):
    """Copy a Standard render's pyproject.toml into tmp_path and chdir there.

    Returns:
        The copied pyproject.toml.

    """
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        (rendered / "pyproject.toml").read_text(encoding="utf-8"), encoding="utf-8"
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["python_versions.py", *module_args])
    return pyproject


def _tombi_clean(pyproject: Path) -> None:
    result = _run(["tombi", "format", "--check", str(pyproject)])
    assert result.returncode == 0, result.stdout + result.stderr


def test_python_versions_update_writes_the_pr(standard_render, tmp_path, monkeypatch):
    """A change to the maintained versions rewrites pyproject.toml and the PR.

    A version's end of life raises requires-python past it. The classifiers stay as
    tombi formats them, so prek leaves the PR's commit alone.
    With nothing to change, no PR files appear.
    """
    module = _python_versions(standard_render)
    pyproject = _project_copy(
        standard_render, tmp_path, monkeypatch, ["--update", "--pr-dir", "pr"]
    )
    monkeypatch.setattr(module, "fetch_releases", lambda: RELEASES)
    assert module.main() == 0
    assert not (tmp_path / "pr").exists()

    # A year on: 3.16 is out, and 3.11 has reached its end of life.
    releases = [
        {"name": "3.16", "isEol": False},
        *RELEASES[:4],
        {"name": "3.11", "isEol": True},
        *RELEASES[5:],
    ]
    monkeypatch.setattr(module, "fetch_releases", lambda: releases)
    assert module.main() == 0
    text = pyproject.read_text(encoding="utf-8")
    listed = module.listed_versions(text)
    assert listed == ["3.12", "3.13", "3.14", "3.15", "3.16"]
    project = tomllib.loads(text)["project"]
    assert project["requires-python"] == ">=3.12"
    classifiers = project["classifiers"]
    assert "Programming Language :: Python :: 3 :: Only" in classifiers
    _tombi_clean(pyproject)
    title = (tmp_path / "pr" / "title.txt").read_text(encoding="utf-8").strip()
    assert title == "feat: support Python 3.16, drop Python 3.11"
    body = (tmp_path / "pr" / "body.md").read_text(encoding="utf-8")
    assert "Raises requires-python from `>=3.11` to `>=3.12`" in body


@pytest.mark.parametrize(
    ("requires_python", "expected"),
    [
        (">=3.12", ">=3.12"),
        (">=3.13", ">=3.13"),
        (">=3.11", ">=3.12"),
        (">=3.9, <4", ">=3.12, <4"),
        (">3.10,!=3.13.*", ">=3.12,!=3.13.*"),
        ("~=3.11", "~=3.12"),
        ("<4", ">=3.12,<4"),
    ],
)
def test_python_versions_raise_floor(standard_render, requires_python, expected):
    """requires-python's lower bound rises to the oldest listed minor, never falls.

    Its other clauses stay, and a `~=` clause keeps its upper bound.
    """
    module = _python_versions(standard_render)
    assert module.raise_floor(requires_python, "3.12") == expected


def test_python_versions_describe_floor_only(standard_render):
    """Raising requires-python with the same versions listed still titles the PR."""
    module = _python_versions(standard_render)
    versions = ["3.11", "3.12"]
    title, body = module.describe(versions, versions, ">=3.10", ">=3.11")
    assert title == "feat: require Python 3.11"
    assert "from `>=3.10` to `>=3.11`" in body


def test_python_versions_copy_starts_at_oldest(standard_render, tmp_path, monkeypatch):
    """A copy starts at the oldest maintained minor, and changes nothing offline."""
    module = _python_versions(standard_render)
    pyproject = _project_copy(standard_render, tmp_path, monkeypatch, ["--copy"])

    def offline():
        raise SystemExit("Couldn't read the API.")

    monkeypatch.setattr(module, "fetch_releases", offline)
    before = pyproject.read_text(encoding="utf-8")
    assert module.main() == 0
    assert pyproject.read_text(encoding="utf-8") == before

    releases = [{"name": "3.16", "isEol": False}, *RELEASES[:4]]
    monkeypatch.setattr(module, "fetch_releases", lambda: releases)
    assert module.main() == 0
    text = pyproject.read_text(encoding="utf-8")
    assert tomllib.loads(text)["project"]["requires-python"] == ">=3.12"
    listed = module.listed_versions(text)
    assert listed == ["3.12", "3.13", "3.14", "3.15", "3.16"]
    _tombi_clean(pyproject)


@pytest.mark.parametrize("answers", rendered_params(_is_standard))
def test_monthly_maintenance_updates_python_versions(rendered, answers):
    """Monthly Maintenance opens a PR for a change to the supported versions.

    On Azure DevOps it also notifies APPRISE_URL. Each platform's manual run can pick
    the job alone.
    """
    update = "python scripts/python_versions.py --update --pr-dir"
    if answers["developer_platform"] == "GitHub":
        path = rendered / ".github" / "workflows" / "maint-auto-monthlymaintenance.yml"
        workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
        # PyYAML reads the bare `on` key as True.
        options = workflow[True]["workflow_dispatch"]["inputs"]["job"]["options"]
        assert "python_versions" in options
        job = workflow["jobs"]["python-versions"]
        assert job["permissions"] == {
            "contents": "write",
            "pull-requests": "write",
            "actions": "write",
        }
        runs = "\n".join(step.get("run", "") for step in job["steps"])
        assert update in runs
        assert "gh pr create" in runs
        assert "apprise" not in runs
    else:
        path = rendered / ".azurepipelines" / "maint-auto-monthlymaintenance.yml"
        pipeline = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert "python_versions" in pipeline["parameters"][0]["values"]
        text = path.read_text(encoding="utf-8")
        job = text[text.index("- job: python_versions") :]
        for expected in (update, "az repos pr create", "mise x -- apprise"):
            assert expected in job, expected


@pytest.mark.parametrize("answers", rendered_params(_is_standard))
def test_monthly_maintenance_audits_dependencies(rendered, answers):
    """The Repo Health Check audits uv.lock's packages, even after a failed check."""
    audit = "mise x -- uv audit --locked --preview-features audit-command"
    if answers["developer_platform"] == "GitHub":
        path = rendered / ".github" / "workflows" / "maint-auto-monthlymaintenance.yml"
        steps = yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"][
            "repo-health-check"
        ]["steps"]
        step = next(s for s in steps if s.get("run") == audit)
        assert step["if"] == "${{ !cancelled() }}"
    else:
        path = rendered / ".azurepipelines" / "maint-auto-monthlymaintenance.yml"
        text = path.read_text(encoding="utf-8")
        job = text[text.index("- job: repo_health_check") :]
        assert f"- bash: {audit}" in job


@pytest.mark.parametrize("answers", rendered_params(_is_standard))
def test_knope_versions_the_package(rendered, answers):
    """A release bumps pyproject.toml and the project's own entry in uv.lock."""
    if not (rendered / "knope.toml").is_file():
        pytest.skip("This entry doesn't publish releases.")
    package, _ = _names(answers)
    knope = tomllib.loads((rendered / "knope.toml").read_text(encoding="utf-8"))
    files = knope["package"]["versioned_files"]
    assert "pyproject.toml" in files
    lock = next(f for f in files if isinstance(f, dict) and f["path"] == "uv.lock")
    # uv.lock records the normalized name, as PEP 503 spells it.
    normalized = re.sub(r"[-_.]+", "-", package.lower())
    entry = f'name = "{normalized}"\nversion = "1.2.3"\n'
    lock_text = f'[[package]]\n{entry}source = {{ editable = "." }}\n'
    match = _knope_regex(lock["regex"]).search(lock_text)
    assert match, lock["regex"]
    assert match["version"] == "1.2.3"


def _integration_test_python(
    rendered: Path, monkeypatch, name: str = "integration_test_python"
):
    """Import a Template render's scripts/integration_test_python.py, or another.

    Returns:
        The module.

    """
    scripts = rendered / "scripts"
    monkeypatch.syspath_prepend(str(scripts))
    for sibling in (
        "console", "azure_cli", "docs_links", "repo_edits", "web_checks",
        "integration_test_github",
    ):  # fmt: skip
        monkeypatch.delitem(sys.modules, sibling, raising=False)
    spec = importlib.util.spec_from_file_location(
        f"{name}_under_test", scripts / f"{name}.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("answers", rendered_params(lambda a: not _is_standard(a)))
def test_python_integration_test_edits(rendered, answers, standard_render, monkeypatch):
    """The Python integration test edits and reads a real Standard pyproject.toml.

    It drops one version's classifier, changes the Free Threading level, names the
    PR Validation jobs each listed version gets, and reads the package's version
    from uv.lock.
    """
    script = _integration_test_python(rendered, monkeypatch)
    pyproject = (standard_render / "pyproject.toml").read_text(encoding="utf-8")
    versions = script.listed_versions(pyproject)
    assert versions == _python_versions(standard_render).listed_versions(pyproject)
    newest = versions[-1]
    dropped = script.without_classifier(pyproject, newest)
    assert script.listed_versions(dropped) == versions[:-1]
    with pytest.raises(ValueError, match="no Programming Language"):
        script.without_classifier(dropped, newest)
    stable = script.with_free_threading_level(pyproject, "3 - Stable")
    classifiers = tomllib.loads(stable)["project"]["classifiers"]
    assert "Programming Language :: Python :: Free Threading :: 3 - Stable" in (
        classifiers
    )
    no_level = _free_threading_project(pyproject, None)
    with pytest.raises(ValueError, match="no Free Threading classifier"):
        script.with_free_threading_level(no_level, "3 - Stable")
    assert script.expected_jobs(["3.13", "3.14", "3.15"], "3.15") == {
        "python-versions",
        "lowest-dependencies",
        "python-tests-passed",
        "python-tests (3.13)",
        "python-tests (3.14)",
        "free-threaded-tests (3.14t)",
        "free-threaded-tests (3.15t)",
    }
    lock = (
        'version = 1\n\n[[package]]\nname = "cyclopts"\nversion = "5.11.0"\n\n'
        '[[package]]\nname = "my-package"\nversion = "0.1.0"\n'
    )
    assert script.locked_version(lock, "My_Package") == "0.1.0"
    assert script.locked_version(lock, "missing") is None


@pytest.mark.parametrize("answers", rendered_params(lambda a: not _is_standard(a)))
def test_testpypi_integration_test_helpers(rendered, answers, monkeypatch):
    """The TestPyPI integration test names its project and versions as PyPI does.

    It checks each file's Integrity API provenance against the repo's TestPyPI
    workflow and environment, and prints a row for the runbook's Test Records.
    """
    script = _integration_test_python(
        rendered, monkeypatch, "integration_test_testpypi"
    )
    assert script.project_name("My_Repo..Test") == "my-repo-test"
    assert script.dev_version("0.0.0", 7) == "0.0.1.dev7"
    assert script.dev_version("1.2.3", 41) == "1.2.4.dev41"
    good = {
        "kind": "GitHub",
        "repository": "Octo/Repo",
        "workflow": "release-auto-publishtestpypi.yml",
        "environment": "testpypi",
    }
    assert (
        script.publisher_mismatches(
            {"attestation_bundles": [{"publisher": good}]}, "octo/repo"
        )
        == []
    )
    assert script.publisher_mismatches({}, "octo/repo") == ["no attestation bundle"]
    other = {**good, "environment": "pypi"}
    assert (
        len(
            script.publisher_mismatches(
                {"attestation_bundles": [{"publisher": other}]}, "octo/repo"
            )
        )
        == 1
    )
    row = script.record_row("abc1234", ["a", "b"])
    assert re.fullmatch(
        r"\| \d{4}-\d{2}-\d{2} \| abc1234 \| Failed \(2 checks\) \|  \|", row
    )


@pytest.mark.parametrize("answers", rendered_params(lambda a: not _is_standard(a)))
def test_template_projects_get_no_package(rendered, answers):
    """A Template project ships no package of its own."""
    assert not (rendered / "pyproject.toml").exists()
    assert not (rendered / "src").exists()


def _publishes(answers: dict) -> bool:
    """Whether an entry publishes to PyPI, as publish_to_pypi's `when:` and default say.

    Returns:
        True for a public GitHub Standard project with releases that doesn't opt out.

    """
    return (
        _is_standard(answers)
        and answers["developer_platform"] == "GitHub"
        and answers.get("project_visibility") == "Public"
        and answers.get("releases", True)
        and answers.get("publish_to_pypi", True)
    )


def _load(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _runs(job: dict) -> str:
    return "\n".join(step.get("run", "") for step in job["steps"])


@pytest.mark.parametrize("answers", rendered_params())
def test_pypi_publishing(rendered, answers):
    """A release publishes to PyPI, and each push to main to TestPyPI.

    Each upload job alone gets an OIDC token, in an environment settings.yml limits to
    release tags or main, and both release paths dispatch the PyPI workflow on the
    release's tag. SECURITY.md shows how to verify a file's attestation. Every other
    project gets none of it.
    """
    workflows = rendered / ".github" / "workflows"
    pypi = workflows / "release-auto-publishpypi.yml"
    testpypi = workflows / "release-auto-publishtestpypi.yml"
    settings = rendered / ".github" / "settings.yml"
    if not _publishes(answers):
        assert not pypi.exists()
        assert not testpypi.exists()
        for path in workflows.glob("*.yml"):
            assert "publishpypi" not in path.read_text(encoding="utf-8"), path
        if settings.exists():
            names = {e["name"] for e in _load(settings)["spec"].get("environments", [])}
            assert not names & {"pypi", "testpypi"}
        security = rendered / "SECURITY.md"
        if security.exists():
            text = security.read_text(encoding="utf-8")
            assert "pypi-attestations" not in text
        return

    for path, environment in ((pypi, "pypi"), (testpypi, "testpypi")):
        jobs = _load(path)["jobs"]
        assert jobs["build"]["permissions"] == {"contents": "read"}
        assert jobs["publish"]["permissions"] == {"id-token": "write"}
        assert jobs["publish"]["environment"] == environment
        uses = [step.get("uses", "") for step in jobs["publish"]["steps"]]
        assert any(u.startswith("pypa/gh-action-pypi-publish@") for u in uses)
    # PyYAML reads the bare `on` key as True.
    assert _load(pypi)[True] == {"workflow_dispatch": None}
    assert 'uv version "${GITHUB_REF_NAME#v}"' in _runs(_load(pypi)["jobs"]["build"])
    for path in (pypi, testpypi):
        assert "mise run test-dist" in _runs(_load(path)["jobs"]["build"])
    assert _load(testpypi)[True] == {"push": {"branches": ["main"]}}
    upload = _load(testpypi)["jobs"]["publish"]["steps"][-1]["with"]
    assert upload["repository-url"] == "https://test.pypi.org/legacy/"

    dispatch = "gh workflow run release-auto-publishpypi.yml --ref"
    release = _load(workflows / "release-auto-publishrelease.yml")["jobs"]
    prepare = _load(workflows / "release-auto-preparereleasepr.yml")["jobs"]
    for job in (
        release["release-on-knope-pr-merge"],
        prepare["create-prerelease-via-knope"],
    ):
        assert job["permissions"]["actions"] == "write"
        assert dispatch in _runs(job)

    repo = f"https://github.com/{answers['github_username']}/{answers['repo_name']}"
    verify = f'pypi-attestations verify pypi --repository {repo} "pypi:$FILE"'
    assert verify in (rendered / "SECURITY.md").read_text(encoding="utf-8")

    environments = {e["name"]: e for e in _load(settings)["spec"]["environments"]}
    reviewers = [{"user": answers["github_username"]}]
    if answers.get("pypi_publish_review"):
        assert environments["pypi"]["reviewers"] == reviewers
        assert environments["pypi"]["prevent_self_review"] is False
    else:
        assert "reviewers" not in environments["pypi"]
    assert "reviewers" not in environments["testpypi"]
    policies = {
        name: environments[name]["deployment_branch_policy"]["custom_branch_policies"]
        for name in ("pypi", "testpypi")
    }
    assert policies == {
        "pypi": [{"name": "v*", "type": "tag"}],
        "testpypi": [{"name": "main"}],
    }


@pytest.mark.parametrize("answers", rendered_params(_is_standard))
def test_cli_layout(rendered, answers):
    """A CLI project gets cyclopts, a command named for the package, and its tests.

    The command takes the package's normalized name, and `python -m` runs it too. A
    project without one has no runtime dependencies.
    """
    package, module = _names(answers)
    project = tomllib.loads((rendered / "pyproject.toml").read_text("utf-8"))
    files = [
        rendered / "src" / module / "cli.py",
        rendered / "src" / module / "__main__.py",
        rendered / "tests" / "test_cli.py",
    ]
    if not answers.get("cli"):
        assert project["project"]["dependencies"] == []
        assert "scripts" not in project["project"]
        assert not any(f.exists() for f in files)
        return
    assert all(f.is_file() for f in files)
    dependencies = project["project"]["dependencies"]
    assert [d for d in dependencies if d.startswith("cyclopts")]
    command = re.sub(r"[-_.]+", "-", package.lower())
    assert project["project"]["scripts"] == {command: f"{module}.cli:app"}


@pytest.mark.parametrize("answers", rendered_params(_is_standard))
def test_project_urls(rendered, answers):
    """A GitHub project lists its source, issues, docs, and changelog for PyPI.

    The labels are PEP 753's well-known ones. A project whose docs are on GitHub Pages
    links them as its homepage too. Azure DevOps projects never publish, so they list
    none.
    """
    project = tomllib.loads((rendered / "pyproject.toml").read_text("utf-8"))
    urls = project["project"].get("urls")
    if answers["developer_platform"] != "GitHub":
        assert urls is None
        return
    repo = f"https://github.com/{answers['github_username']}/{answers['repo_name']}"
    expected = {
        "Documentation": f"{repo}/tree/main/docs",
        "Source": repo,
        "Issues": f"{repo}/issues",
    }
    if answers.get("zensical_target") == "GitHub Pages":
        root = f"https://{answers['github_username']}.github.io/{answers['repo_name']}/"
        latest = "latest/" if answers.get("releases", True) else ""
        expected |= {"Homepage": root, "Documentation": root + latest}
    if answers.get("releases", True):
        expected["Changelog"] = f"{repo}/blob/main/CHANGELOG.md"
    assert urls == expected


@pytest.mark.parametrize(
    "answers",
    rendered_params(lambda a: _is_standard(a) and a.get("zensical_target") != "None"),
)
def test_api_docs(rendered, answers):
    """An API reference page renders the package's docstrings through mkdocstrings.

    mkdocstrings-python joins Zensical's mise tool, which loads it as a plugin, and
    reads src/ without installing the package.
    """
    _, module = _names(answers)
    page = rendered / "docs" / "reference" / "api.md"
    zensical = tomllib.loads((rendered / "zensical.toml").read_text(encoding="utf-8"))
    mise = tomllib.loads((rendered / "mise.toml").read_text(encoding="utf-8"))
    tool = mise["tools"]["pipx:zensical"]
    plugins = zensical["project"]["plugins"]
    reference = next(
        e["Reference"] for e in zensical["project"]["nav"] if "Reference" in e
    )
    if not answers.get("api_docs"):
        assert not page.exists()
        assert "mkdocstrings" not in plugins
        assert "with" not in tool
        return
    assert f"::: {module}" in page.read_text(encoding="utf-8")
    assert {"API Reference": "reference/api.md"} in reference
    handler = plugins["mkdocstrings"]["handlers"]["python"]
    assert handler["paths"] == ["src"]
    assert handler["options"]["docstring_style"] == "google"
    assert any(w.startswith("mkdocstrings-python==") for w in tool["with"])


STARTER_ENTRY = "github-standard-private-none-docs-site-stable"


@pytest.mark.parametrize("answers", rendered_params(lambda a: a["id"] == STARTER_ENTRY))
def test_starter_project_passes_its_checks(
    rendered, answers, tmp_path: Path, monkeypatch
):
    """The starter package locks, passes its tests and ty, and lists its Pythons.

    Its uv.lock also has to match Knope's regex, its command has to run, its built
    wheel has to pass the tests and run the command too, and its tests have to pass at
    the lowest dependency versions without changing uv.lock, and on each
    free-threaded build; its docs build has to document the package. This entry has a
    package name of its own, code coverage, a CLI, free-threading support, and an API
    reference page, so the lock, the import name, the coverage options, the installed
    command, the free-threaded tests, and mkdocstrings all get exercised.
    """
    # This suite's own pytest options would reach the project's pytest, and the
    # project's mise.toml has uv run its Python on mise's pin.
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    monkeypatch.setenv("UV_NO_MANAGED_PYTHON", "true")
    project = tmp_path / "project"
    shutil.copytree(rendered, project)
    uv = shutil.which("uv")
    assert uv, "uv isn't on PATH; run the suite through `mise x --`."
    # The test task's own command, which measures coverage.
    mise = tomllib.loads((project / "mise.toml").read_text(encoding="utf-8"))
    test_task = shlex.split(mise["tasks"]["test"]["run"])
    assert test_task[:3] == ["uv", "run", "--locked"]
    for command in (
        [uv, "lock"],
        [uv, *test_task[1:]],
        [uv, "run", "--locked", "ty", "check"],
    ):
        result = _run(command, cwd=project)
        assert result.returncode == 0, (
            f"{' '.join(command[1:])} failed:\n{result.stdout}\n{result.stderr}"
        )
    assert (project / "coverage.xml").is_file()
    locked = (project / "uv.lock").read_text(encoding="utf-8")
    report = _run([uv, "run", "--locked", "coverage", "report"], cwd=project)
    assert report.returncode == 0, report.stdout + report.stderr
    assert "Branch" in report.stdout, report.stdout
    package, module = _names(answers)
    command = re.sub(r"[-_.]+", "-", package.lower())
    for cli in ([command], ["python", "-m", module]):
        result = _run([uv, "run", "--locked", *cli, "hello"], cwd=project)
        assert result.stdout == "Hello, world!\n", result.stderr

    dist = _run([sys.executable, "scripts/check_dist.py"], cwd=project)
    assert dist.returncode == 0, dist.stdout + dist.stderr
    assert f"{command} --help" in dist.stdout

    lowest = _run(
        [sys.executable, "scripts/python_versions.py", "--test", "--lowest-direct"],
        cwd=project,
    )
    assert lowest.returncode == 0, lowest.stdout + lowest.stderr
    assert (project / "uv.lock").read_text(encoding="utf-8") == locked
    # The same resolution really lowers the CLI's dependency to its floor.
    floor = _run(
        [
            uv,
            "run",
            "--isolated",
            "--resolution",
            "lowest-direct",
            "python",
            "-c",
            "from importlib.metadata import version; print(version('cyclopts'))",
        ],
        cwd=project,
    )
    assert floor.returncode == 0, floor.stdout + floor.stderr
    assert floor.stdout.strip() == "5.0.0", floor.stdout

    # The docs build, with Zensical and mkdocstrings-python at mise.toml's pins, renders
    # the package's docstring on its API reference page.
    zensical = mise["tools"]["pipx:zensical"]
    build = _run(
        [
            uv,
            *("tool", "run", "--from", f"zensical=={zensical['version']}"),
            *(arg for package in zensical["with"] for arg in ("--with", package)),
            *("zensical", "build"),
        ],
        cwd=project,
    )
    assert build.returncode == 0, build.stdout + build.stderr
    # The site's page URLs depend on its plugins (offline writes api.html), so match
    # either layout.
    pages = list((project / "docs-site" / "reference").glob("api*/**/*.html"))
    pages += list((project / "docs-site" / "reference").glob("api.html"))
    api = "".join(p.read_text(encoding="utf-8") for p in pages)
    assert f'id="{module}"' in api, "the API page doesn't document the package"

    script = [sys.executable, "scripts/python_versions.py"]
    updated = _run([*script, "--update"], cwd=project)
    assert updated.returncode == 0, updated.stdout + updated.stderr
    listed = _run(script, cwd=project)
    assert listed.returncode == 0, listed.stdout + listed.stderr
    versions = json.loads(listed.stdout)
    assert versions, "endoflife.date listed no maintained Python"
    _tombi_clean(project / "pyproject.toml")
    # This entry declares free-threading support, so the starter passes its tests on
    # each free-threaded build, with the GIL off.
    free = _run([*script, "--free-threaded"], cwd=project)
    assert free.returncode == 0, free.stdout + free.stderr
    builds = [f"{v}t" for v in versions if tuple(map(int, v.split("."))) >= (3, 14)]
    assert builds, "endoflife.date listed no Python from 3.14 up"
    assert json.loads(free.stdout) == builds
    monkeypatch.delenv("UV_NO_MANAGED_PYTHON")
    tested = _run([*script, "--test", "--free-threaded"], cwd=project)
    assert tested.returncode == 0, tested.stdout + tested.stderr
    assert f"Tests passed on Python {', '.join(builds)}." in tested.stdout

    knope = tomllib.loads((project / "knope.toml").read_text(encoding="utf-8"))
    lock = next(
        f
        for f in knope["package"]["versioned_files"]
        if isinstance(f, dict) and f["path"] == "uv.lock"
    )
    match = _knope_regex(lock["regex"]).search(
        (project / "uv.lock").read_text(encoding="utf-8")
    )
    assert match, "knope.toml's uv.lock regex doesn't match the real uv.lock"
    assert match["version"] == "0.0.0"
