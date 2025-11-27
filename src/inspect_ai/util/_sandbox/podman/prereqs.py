import json
import shlex
from logging import getLogger
from typing import Callable

import semver
from pydantic import BaseModel

from inspect_ai._util.error import PrerequisiteError
from inspect_ai.util._subprocess import subprocess

logger = getLogger(__name__)


class PodmanClientVersion(BaseModel):
    Version: str


class PodmanVersion(BaseModel):
    Client: PodmanClientVersion


# Minimum Podman version (3.0 for rootless and compose support)
PODMAN_REQUIRED_VERSION = "3.0.0"

# Cache for detected compose command
_compose_command: list[str] | None = None


async def validate_prereqs() -> None:
    await validate_podman()
    await validate_compose()


async def validate_podman(version: str = PODMAN_REQUIRED_VERSION) -> None:
    def parse_version(stdout: str) -> semver.Version:
        version = PodmanVersion(**json.loads(stdout)).Client.Version
        return semver.Version.parse(version)

    await validate_version(
        cmd=["podman", "version", "--format", "json"],
        parse_fn=parse_version,
        required_version=version,
        feature="Podman",
    )


async def validate_compose() -> None:
    """Validate that a compose tool is available and cache the command."""
    global _compose_command

    # Try podman compose (built-in since Podman 3.0)
    try:
        result = await subprocess(["podman", "compose", "version"])
        if result.success:
            _compose_command = ["podman", "compose"]
            logger.debug("Using built-in 'podman compose'")
            return
    except FileNotFoundError:
        pass

    # Fall back to podman-compose (Python package)
    try:
        result = await subprocess(["podman-compose", "version"])
        if result.success:
            _compose_command = ["podman-compose"]
            logger.debug("Using 'podman-compose' (Python package)")
            return
    except FileNotFoundError:
        pass

    raise PrerequisiteError(
        "ERROR: Podman sandbox environments require a compose tool.\n\n"
        "Either:\n"
        "  - Use Podman >= 4.0 with built-in 'podman compose'\n"
        "  - Install podman-compose: pip install podman-compose"
    )


def get_compose_command() -> list[str]:
    """Get the cached compose command. Must call validate_compose() first."""
    if _compose_command is None:
        raise RuntimeError(
            "Compose command not initialized. Call validate_prereqs() first."
        )
    return _compose_command.copy()


async def validate_version(
    cmd: list[str],
    parse_fn: Callable[[str], semver.Version],
    required_version: str,
    feature: str,
) -> None:
    try:
        version = semver.Version(0)
        result = await subprocess(cmd)
        if result.success:
            version = parse_fn(result.stdout)
    except Exception as ex:
        if not isinstance(ex, FileNotFoundError):
            logger.warning(f"Unexpected error executing podman: {ex}")

        raise PrerequisiteError(
            "ERROR: Podman sandbox environments require Podman\n\n"
            + "Install: https://podman.io/docs/installation"
        )

    if not result.success:
        raise PrerequisiteError(
            "ERROR: Podman sandbox environments require a working Podman installation\n\n"
            + f"{cmd[0]} exited with return code {result.returncode} when executing: {shlex.join(cmd)}\n"
            + result.stderr
        )

    if version.compare(required_version) < 0:
        raise PrerequisiteError(
            f"ERROR: Podman sandbox environments require {feature} >= {required_version} (current: {version})\n\n"
            + "Upgrade: https://podman.io/docs/installation"
        )

