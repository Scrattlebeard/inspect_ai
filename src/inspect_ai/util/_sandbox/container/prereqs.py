import json
import shlex
from logging import getLogger
from typing import Callable

import semver
from pydantic import BaseModel

from inspect_ai._util.error import PrerequisiteError
from inspect_ai.util._subprocess import subprocess

from .runtime import ContainerRuntime

logger = getLogger(__name__)


class ClientVersion(BaseModel):
    Version: str


class VersionInfo(BaseModel):
    Client: ClientVersion


# Cache for detected compose commands per runtime
_compose_commands: dict[str, list[str]] = {}


async def validate_prereqs(runtime: ContainerRuntime) -> None:
    """Validate prerequisites for the given container runtime."""
    await validate_runtime_version(runtime)
    await validate_compose(runtime)


async def validate_runtime_version(runtime: ContainerRuntime) -> None:
    """Validate that the container runtime is installed and meets version requirements."""

    def parse_version(stdout: str) -> semver.Version:
        version = VersionInfo(**json.loads(stdout)).Client.Version
        return semver.Version.parse(version)

    await validate_version(
        cmd=[runtime.cli_command, "version", "--format", "json"],
        parse_fn=parse_version,
        required_version=runtime.min_version,
        runtime=runtime,
    )


async def validate_compose(runtime: ContainerRuntime) -> None:
    """Validate that a compose tool is available and cache the command."""
    global _compose_commands

    # If compose command is explicitly configured, validate it works
    if runtime.compose_command is not None:
        try:
            result = await subprocess(runtime.compose_command + ["version"])
            if result.success:
                _compose_commands[runtime.name] = runtime.compose_command.copy()
                return
        except FileNotFoundError:
            pass

        raise PrerequisiteError(
            f"ERROR: {runtime.name} sandbox environments require {' '.join(runtime.compose_command)}\n\n"
            f"Install: {runtime.install_url}"
        )

    # Auto-detect compose command (for Podman)
    # Try built-in compose first
    try:
        result = await subprocess([runtime.cli_command, "compose", "version"])
        if result.success:
            _compose_commands[runtime.name] = [runtime.cli_command, "compose"]
            logger.debug(f"Using built-in '{runtime.cli_command} compose'")
            return
    except FileNotFoundError:
        pass

    # Try standalone compose tool (e.g., podman-compose)
    standalone_cmd = f"{runtime.cli_command}-compose"
    try:
        result = await subprocess([standalone_cmd, "version"])
        if result.success:
            _compose_commands[runtime.name] = [standalone_cmd]
            logger.debug(f"Using '{standalone_cmd}'")
            return
    except FileNotFoundError:
        pass

    raise PrerequisiteError(
        f"ERROR: {runtime.name} sandbox environments require a compose tool.\n\n"
        f"Either:\n"
        f"  - Use {runtime.name} with built-in '{runtime.cli_command} compose'\n"
        f"  - Install {standalone_cmd}: pip install {standalone_cmd}"
    )


def get_compose_command(runtime: ContainerRuntime) -> list[str]:
    """Get the cached compose command for a runtime. Must call validate_prereqs() first."""
    if runtime.name not in _compose_commands:
        raise RuntimeError(
            f"Compose command not initialized for {runtime.name}. Call validate_prereqs() first."
        )
    return _compose_commands[runtime.name].copy()


async def validate_version(
    cmd: list[str],
    parse_fn: Callable[[str], semver.Version],
    required_version: str,
    runtime: ContainerRuntime,
) -> None:
    try:
        version = semver.Version(0)
        result = await subprocess(cmd)
        if result.success:
            version = parse_fn(result.stdout)
    except Exception as ex:
        if not isinstance(ex, FileNotFoundError):
            logger.warning(f"Unexpected error executing {runtime.cli_command}: {ex}")

        raise PrerequisiteError(
            f"ERROR: {runtime.name} sandbox environments require {runtime.name}\n\n"
            f"Install: {runtime.install_url}"
        )

    if not result.success:
        raise PrerequisiteError(
            f"ERROR: {runtime.name} sandbox environments require a working {runtime.name} installation\n\n"
            f"{cmd[0]} exited with return code {result.returncode} when executing: {shlex.join(cmd)}\n"
            + result.stderr
        )

    if version.compare(required_version) < 0:
        raise PrerequisiteError(
            f"ERROR: {runtime.name} sandbox environments require {runtime.name} >= {required_version} (current: {version})\n\n"
            f"Upgrade: {runtime.install_url}"
        )
