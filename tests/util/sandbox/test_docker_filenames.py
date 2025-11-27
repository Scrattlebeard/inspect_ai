import pytest
from test_helpers.utils import is_docker_installed, is_podman_installed

from inspect_ai import Task, eval, task
from inspect_ai.util._sandbox.environment import SandboxEnvironmentSpec


def get_available_runtimes():
    """Get list of available container runtimes for parameterization."""
    runtimes = []
    if is_docker_installed():
        runtimes.append("docker")
    if is_podman_installed():
        runtimes.append("podman")
    return runtimes


@task
def container_config_file(runtime: str, config_file: str | None):
    return Task(sandbox=SandboxEnvironmentSpec(type=runtime, config=config_file))


def check_container_config_file(runtime: str, config_file: str | None) -> None:
    log = eval(container_config_file(runtime, config_file), model="mockllm/model")[0]
    assert log.status == "success"


@pytest.mark.slow
@pytest.mark.parametrize("runtime", get_available_runtimes())
def test_dockerfile_none(runtime: str):
    check_container_config_file(runtime, None)


@pytest.mark.slow
@pytest.mark.parametrize("runtime", get_available_runtimes())
def test_dockerfile_standard(runtime: str):
    check_container_config_file(runtime, "Dockerfile")


@pytest.mark.slow
@pytest.mark.parametrize("runtime", get_available_runtimes())
def test_dockerfile_stem(runtime: str):
    check_container_config_file(runtime, "debug.Dockerfile")


@pytest.mark.slow
@pytest.mark.parametrize("runtime", get_available_runtimes())
def test_dockerfile_extension(runtime: str):
    check_container_config_file(runtime, "Dockerfile.debug")
