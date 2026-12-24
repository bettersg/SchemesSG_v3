import sys
from pathlib import Path
from subprocess import run

import pytest
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

pytestmark = pytest.mark.unit

BACKEND = Path(__file__).resolve().parents[2]


def _requirements_by_name(declarations):
    requirements = {}
    for declaration in declarations:
        requirement = Requirement(declaration)
        name = canonicalize_name(requirement.name)
        requirements.setdefault(name, set()).add(requirement)
    return requirements


def test_firebase_deployment_uses_the_same_runtime_dependencies_as_uv():
    with (BACKEND / "pyproject.toml").open("rb") as manifest:
        local_dependencies = tomllib.load(manifest)["project"]["dependencies"]

    deploy_manifest = BACKEND / "functions" / "requirements.txt"
    deploy_lines = (line.partition(" #")[0].strip() for line in deploy_manifest.read_text().splitlines())
    deployed = _requirements_by_name(line for line in deploy_lines if line and not line.startswith("#"))
    local = _requirements_by_name(local_dependencies)

    assert deployed == local, (
        "Keep Functions runtime dependencies in sync in pyproject.toml and functions/requirements.txt."
    )


def test_repository_index_excludes_local_credentials_exports_and_alternate_lockfiles():
    repository = BACKEND.parent
    if not (repository / ".git").exists():
        pytest.skip("Tracked-path validation needs a Git checkout")

    run([sys.executable, repository / "scripts/check-tracked-paths.py"], check=True)
