from dataclasses import dataclass


@dataclass
class ContainerRuntime:
    """Configuration for a container runtime (Docker or Podman)."""

    name: str
    """Display name for the runtime (e.g., 'Docker', 'Podman')."""

    cli_command: str
    """Base CLI command (e.g., 'docker', 'podman')."""

    min_version: str
    """Minimum required version of the runtime."""

    project_suffix: str
    """Suffix for project names to distinguish runtimes (e.g., 'i' for docker, 'p' for podman)."""

    concurrency_env_var: str
    """Environment variable for CLI concurrency limit."""

    install_url: str
    """URL for installation instructions."""

    compose_command: list[str] | None = None
    """
    Compose command to use. If None, will be auto-detected.
    For Docker this is typically ['docker', 'compose'].
    For Podman this is auto-detected between ['podman', 'compose'] and ['podman-compose'].
    """


# Pre-configured runtimes
DOCKER_RUNTIME = ContainerRuntime(
    name="Docker",
    cli_command="docker",
    min_version="24.0.6",
    project_suffix="i",
    concurrency_env_var="INSPECT_DOCKER_CLI_CONCURRENCY",
    install_url="https://docs.docker.com/engine/install/",
    compose_command=["docker", "compose"],
)

PODMAN_RUNTIME = ContainerRuntime(
    name="Podman",
    cli_command="podman",
    min_version="3.0.0",
    project_suffix="p",
    concurrency_env_var="INSPECT_PODMAN_CLI_CONCURRENCY",
    install_url="https://podman.io/docs/installation",
    compose_command=None,  # Auto-detect
)
