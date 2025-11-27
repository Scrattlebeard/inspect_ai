from ..container.environment import ContainerSandboxEnvironment
from ..container.runtime import DOCKER_RUNTIME
from ..registry import sandboxenv


@sandboxenv(name="docker")
class DockerSandboxEnvironment(ContainerSandboxEnvironment):
    """Docker-based sandbox environment."""

    runtime = DOCKER_RUNTIME
