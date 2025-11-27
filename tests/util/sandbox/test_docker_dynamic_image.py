from pathlib import Path

import pytest
from test_helpers.utils import is_docker_installed, is_podman_installed

from inspect_ai import Task, eval
from inspect_ai.dataset import Sample

COMPOSE_FILE = Path(__file__).parent / "compose.dynamic-image.yaml"


def get_available_runtimes():
    """Get list of available container runtimes for parameterization."""
    runtimes = []
    if is_docker_installed():
        runtimes.append("docker")
    if is_podman_installed():
        runtimes.append("podman")
    return runtimes


@pytest.mark.slow
@pytest.mark.parametrize("runtime", get_available_runtimes())
def test_dynamic_image(runtime: str):
    task = Task(
        dataset=[
            Sample(
                input="Say hello.",
                metadata=dict(docker_image="python:3.12-bookworm"),
            ),
            Sample(
                input="Say hello, world",
                metadata=dict(docker_image="python:3.13-bookworm"),
            ),
        ],
        sandbox=(runtime, COMPOSE_FILE.as_posix()),
    )
    log = eval(task, model="mockllm/model")[0]
    assert log.status == "success"
