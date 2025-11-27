from ..container.environment import ContainerSandboxEnvironment
from ..container.runtime import PODMAN_RUNTIME
from ..registry import sandboxenv


@sandboxenv(name="podman")
class PodmanSandboxEnvironment(ContainerSandboxEnvironment):
    """Podman-based sandbox environment."""

    runtime = PODMAN_RUNTIME
