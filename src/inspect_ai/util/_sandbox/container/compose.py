import contextlib
import json
import os
import shlex
from logging import getLogger
from pathlib import Path
from typing import Any, Literal, cast

import yaml
from pydantic import BaseModel

from inspect_ai._util.error import PrerequisiteError
from inspect_ai._util.trace import trace_message
from inspect_ai.util._concurrency import concurrency as concurrency_manager
from inspect_ai.util._display import display_type, display_type_plain
from inspect_ai.util._subprocess import ExecResult, subprocess

from .prereqs import get_compose_command
from .runtime import ContainerRuntime
from .service import ComposeService, services_healthcheck_time
from .util import ComposeProject, is_inspect_project

logger = getLogger(__name__)

# How long to wait for compose environment to pass a health check
COMPOSE_WAIT = 120


async def compose_up(
    project: ComposeProject,
    services: dict[str, ComposeService],
    runtime: ContainerRuntime,
) -> ExecResult[str]:
    up_command = ["up", "--detach", "--wait"]

    # are there healthchecks in the service definitions? if so then peg our timeout
    # at the maximum total wait time. otherwise, pick a reasonable default
    healthcheck_time = services_healthcheck_time(services)
    if healthcheck_time > 0:
        timeout: int = healthcheck_time
        trace_message(
            logger,
            runtime.name,
            f"{runtime.name} services healthcheck timeout: {timeout}",
        )
    else:
        timeout = COMPOSE_WAIT

    # align global wait timeout to maximum healthcheck timeout
    up_command.extend(["--wait-timeout", str(timeout + 1)])

    # Start the environment. Note that we don't check the result because compose will
    # return a non-zero exit code for services that exit (even successfully) when
    # passing the --wait flag. In practice, we will catch any errors when calling
    # compose_check_running() immediately after we call compose_up().
    result = await compose_command(
        up_command, project=project, runtime=runtime, timeout=timeout
    )
    return result


async def compose_down(
    project: ComposeProject, runtime: ContainerRuntime, quiet: bool = True
) -> None:
    # set cwd to config file directory
    cwd = os.path.dirname(project.config) if project.config else None

    # shut down containers. default internal timeout is 10 seconds
    # but we've seen reports of this hanging, so add a process timeout
    # of 60 seconds for belt and suspenders
    TIMEOUT = 60
    try:
        result = await compose_command(
            ["down", "--volumes"],
            project=project,
            runtime=runtime,
            cwd=cwd,
            timeout=TIMEOUT,
            capture_output=quiet,
            ansi="never",
        )

        if not result.success:
            msg = f"Failed to stop {runtime.name.lower()} service {result.stderr}"
            logger.warning(msg)

    except TimeoutError:
        logger.warning(
            f"{runtime.name} compose down for project '{project.name}' timed out after {TIMEOUT} seconds."
        )

    try:
        await compose_cleanup_images(
            project=project, runtime=runtime, cwd=cwd, timeout=TIMEOUT
        )
    except TimeoutError:
        logger.warning(
            f"{runtime.name} image cleanup for project '{project.name}' timed out after {TIMEOUT} seconds."
        )


async def compose_cp(
    src: str,
    dest: str,
    project: ComposeProject,
    runtime: ContainerRuntime,
    cwd: str | Path | None = None,
    output_limit: int | None = None,
) -> None:
    result = await compose_command(
        ["cp", "-L", "--", src, dest],
        project=project,
        runtime=runtime,
        timeout=120,  # 2-minute timeout for file copies
        cwd=cwd,
        output_limit=output_limit,
    )
    if not result.success:
        msg = f"Failed to copy file from '{src}' to '{dest}': {result.stderr}"
        raise RuntimeError(msg)


async def compose_check_running(
    services: list[str], project: ComposeProject, runtime: ContainerRuntime
) -> list[str]:
    # Check to ensure that the status of containers is healthy
    running_services = await compose_ps(
        project=project, runtime=runtime, status="running"
    )
    exited_services = await compose_ps(
        project=project, runtime=runtime, status="exited"
    )
    successful_services = running_services + [
        service for service in exited_services if service["ExitCode"] == 0
    ]

    if len(successful_services) > 0:
        if len(successful_services) != len(services):
            unhealthy_services = services
            for successful_service in successful_services:
                unhealthy_services.remove(successful_service["Service"])
            return []
    else:
        return []

    return [service["Service"] for service in running_services]


async def compose_ps(
    project: ComposeProject,
    runtime: ContainerRuntime,
    status: Literal[
        "paused", "restarting", "removing", "running", "dead", "created", "exited"
    ]
    | None = None,
    include_all: bool = False,
) -> list[dict[str, Any]]:
    command = ["ps", "--format", "json"]
    if include_all:
        command.append("--all")
    if status:
        command = command + ["--status", status]
    result = await compose_command(
        command, project=project, runtime=runtime, timeout=60
    )
    if not result.success:
        msg = f"Error querying for running services: {result.stderr}"
        raise RuntimeError(msg)

    output = result.stdout.strip()
    if len(output) > 0:
        return [
            cast(dict[str, Any], json.loads(service)) for service in output.split("\n")
        ]
    else:
        return []


async def compose_build(
    project: ComposeProject, runtime: ContainerRuntime, capture_output: bool = False
) -> None:
    result = await compose_command(
        ["build"],
        project=project,
        runtime=runtime,
        timeout=None,  # no timeout for build
        capture_output=capture_output,
    )
    if not result.success:
        msg = f"Failed to build {runtime.name.lower()} containers"
        raise PrerequisiteError(msg)


async def compose_pull(
    service: str,
    project: ComposeProject,
    runtime: ContainerRuntime,
    capture_output: bool = False,
) -> ExecResult[str]:
    return await compose_command(
        ["pull", service],
        project=project,
        runtime=runtime,
        timeout=None,  # no timeout for pull
        capture_output=capture_output,
    )


async def compose_exec(
    command: list[str],
    *,
    project: ComposeProject,
    runtime: ContainerRuntime,
    timeout: int | None,
    timeout_retry: bool = True,
    concurrency: bool = True,
    input: str | bytes | None = None,
    output_limit: int | None = None,
) -> ExecResult[str]:
    return await compose_command(
        ["exec"] + command,
        project=project,
        runtime=runtime,
        timeout=timeout,
        timeout_retry=timeout_retry,
        input=input,
        forward_env=False,
        output_limit=output_limit,
        concurrency=concurrency,
    )


async def compose_services(
    project: ComposeProject, runtime: ContainerRuntime
) -> dict[str, ComposeService]:
    result = await compose_command(
        ["config"], project=project, runtime=runtime, timeout=60
    )
    if not result.success:
        raise RuntimeError(
            f"Error reading {runtime.name.lower()} config: {result.stderr}"
        )
    return cast(dict[str, ComposeService], yaml.safe_load(result.stdout)["services"])


class Project(BaseModel):
    Name: str
    Status: str
    ConfigFiles: str | None


async def compose_ls(runtime: ContainerRuntime) -> list[Project]:
    compose_cmd = get_compose_command(runtime)
    result = await subprocess(compose_cmd + ["ls", "--all", "--format", "json"])
    if result.success:
        projects: list[dict[str, Any]] = json.loads(result.stdout)
        projects = list(
            filter(lambda p: is_inspect_project(p["Name"], runtime), projects)
        )
        return [Project(**project) for project in projects]
    else:
        raise RuntimeError(result.stderr)


async def compose_cleanup_images(
    project: ComposeProject,
    runtime: ContainerRuntime,
    *,
    cwd: str | None = None,
    timeout: int | None,
) -> None:
    # List the images that would be created for this compose
    images_result = await compose_command(
        ["config", "--images"],
        project=project,
        runtime=runtime,
        timeout=timeout,
        cwd=cwd,
    )

    # Remove those images explicitly
    if images_result.success:
        for image in images_result.stdout.strip().split("\n"):
            # See if this image was created by inspect directly
            if image.startswith(project.name):
                # see if this image is present
                image_result = await subprocess(
                    [runtime.cli_command, "images", "-q", image],
                    timeout=timeout,
                    capture_output=True,
                )

                remove_image = True
                if image_result.success:
                    remove_image = len(image_result.stdout) != 0

                # remove the image
                if remove_image:
                    result = await subprocess(
                        [runtime.cli_command, "rmi", image],
                        timeout=timeout,
                        capture_output=True,
                    )
                    if not result.success:
                        msg = f"Failed to cleanup {runtime.name.lower()} image {result.stderr}"
                        logger.warning(msg)


async def compose_command(
    command: list[str],
    *,
    project: ComposeProject,
    runtime: ContainerRuntime,
    timeout: int | None,
    timeout_retry: bool = True,
    concurrency: bool = True,
    input: str | bytes | None = None,
    cwd: str | Path | None = None,
    forward_env: bool = True,
    capture_output: bool = True,
    output_limit: int | None = None,
    ansi: Literal["never", "always", "auto"] | None = None,
) -> ExecResult[str]:
    # Get the detected compose command
    compose_cmd = get_compose_command(runtime)

    # env to forward
    env = project.env if (project.env and forward_env) else {}

    # Check if using standalone podman-compose (doesn't support --ansi or --progress)
    is_standalone_podman_compose = compose_cmd == ["podman-compose"]

    # ansi (apply global override) - not supported by standalone podman-compose
    if not is_standalone_podman_compose:
        if display_type_plain():
            ansi = "never"
        if ansi:
            compose_cmd = compose_cmd + ["--ansi", ansi]

        # quiet if display is none - not supported by standalone podman-compose
        if display_type() == "none":
            compose_cmd = compose_cmd + ["--progress", "quiet"]

    # add project scope
    compose_cmd = compose_cmd + ["--project-name", project.name]

    # add config file if specified
    if project.config:
        compose_cmd = compose_cmd + ["-f", project.config]

    # build final command
    compose_cmd = compose_cmd + command

    # set a concurrency limit for CLI invocations.
    # this should help with running more containers in parallel while avoiding hangs on some systems
    DEFAULT_CLI_CONCURRENCY = max((os.cpu_count() or 1) * 2, 4)
    cli_concurrency = int(
        os.environ.get(runtime.concurrency_env_var, DEFAULT_CLI_CONCURRENCY)
    )

    # function to run command (wrapped in concurrency limiter)
    async def run_command(command_timeout: int | None) -> ExecResult[str]:
        concurrency_ctx = (
            concurrency_manager(
                f"{runtime.name.lower()}-cli", cli_concurrency, visible=False
            )
            if concurrency
            else contextlib.nullcontext()
        )
        async with concurrency_ctx:
            result = await subprocess(
                compose_cmd,
                input=input,
                cwd=cwd,
                env=env,
                timeout=command_timeout,
                capture_output=capture_output,
                output_limit=output_limit,
                concurrency=concurrency,
            )
            return result

    # retry logic for timeout handling
    if timeout is not None:
        MAX_RETRIES = 2
        retries = 0
        while True:
            try:
                command_timeout = max(
                    timeout if retries == 0 else (min(timeout, 60) // retries), 1
                )
                return await run_command(command_timeout)
            except TimeoutError as e:
                retries += 1
                if timeout_retry and (retries <= MAX_RETRIES):
                    logger.info(
                        f"Retrying {runtime.name.lower()} compose command: {shlex.join(compose_cmd)}"
                    )
                else:
                    raise TimeoutError(
                        f"{runtime.name} compose command '{command}' timed out after {timeout} seconds"
                    ) from e

    else:
        return await run_command(timeout)
