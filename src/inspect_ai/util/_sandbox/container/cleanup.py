from contextvars import ContextVar
from pathlib import Path
from typing import Awaitable, Callable, Set

import anyio
from rich import box, print
from rich.panel import Panel
from rich.table import Table

from inspect_ai._util._async import coro_print_exceptions

from .compose import compose_down, compose_ls, compose_ps
from .config import is_auto_compose_file, safe_cleanup_auto_compose
from .runtime import ContainerRuntime
from .util import ComposeProject


class CleanupState:
    """Per-runtime cleanup state."""

    def __init__(self) -> None:
        self.running_projects: list[ComposeProject] = []
        self.auto_compose_files: Set[str] = set()
        self.cleanup_completed: bool = False


# Cleanup state per runtime
_cleanup_states: dict[str, CleanupState] = {}


def _get_cleanup_state(runtime: ContainerRuntime) -> CleanupState:
    if runtime.name not in _cleanup_states:
        _cleanup_states[runtime.name] = CleanupState()
    return _cleanup_states[runtime.name]


def project_cleanup_startup(runtime: ContainerRuntime) -> None:
    state = _get_cleanup_state(runtime)
    state.running_projects = []
    state.auto_compose_files = set()
    state.cleanup_completed = False


def project_startup(project: ComposeProject, runtime: ContainerRuntime) -> None:
    state = _get_cleanup_state(runtime)
    # track running projects
    state.running_projects.append(project)

    # track auto compose we need to cleanup
    project_record_auto_compose(project, runtime)


def project_record_auto_compose(
    project: ComposeProject, runtime: ContainerRuntime
) -> None:
    state = _get_cleanup_state(runtime)
    if project.config and is_auto_compose_file(project.config):
        state.auto_compose_files.add(project.config)


async def project_cleanup(
    project: ComposeProject, runtime: ContainerRuntime, quiet: bool = True
) -> None:
    state = _get_cleanup_state(runtime)
    # bring down services
    await compose_down(project=project, runtime=runtime, quiet=quiet)

    # remove the project from the list of running projects
    if project in state.running_projects:
        state.running_projects.remove(project)


async def project_cleanup_shutdown(runtime: ContainerRuntime, cleanup: bool) -> None:
    state = _get_cleanup_state(runtime)
    # cleanup is global so we do it only once
    if not state.cleanup_completed:
        # get projects that still need shutting down
        shutdown_projects = state.running_projects.copy()

        # full cleanup if requested
        if len(shutdown_projects) > 0:
            if cleanup:
                await cleanup_projects(shutdown_projects, runtime)

            elif not state.cleanup_completed:
                print("")
                table = Table(
                    title=f"{runtime.name} Sandbox Environments (not yet cleaned up):",
                    box=box.SQUARE_DOUBLE_HEAD,
                    show_lines=True,
                    title_style="bold",
                    title_justify="left",
                )
                table.add_column("Sample ID")
                table.add_column("Epoch")
                table.add_column("Container(s)", no_wrap=True)
                for project in shutdown_projects:
                    containers = await compose_ps(project, runtime, include_all=True)
                    table.add_row(
                        str(project.sample_id) if project.sample_id is not None else "",
                        str(project.epoch if project.epoch is not None else ""),
                        "\n".join(container["Name"] for container in containers),
                    )
                print(table)
                print(
                    "\n"
                    f"Cleanup all containers  : [blue]inspect sandbox cleanup {runtime.name.lower()}[/blue]\n"
                    f"Cleanup single container: [blue]inspect sandbox cleanup {runtime.name.lower()} <container-id>[/blue]",
                    "\n",
                )

        # remove auto-compose files
        for file in state.auto_compose_files.copy():
            safe_cleanup_auto_compose(file)

        state.cleanup_completed = True


async def cleanup_projects(
    projects: list[ComposeProject],
    runtime: ContainerRuntime,
    cleanup_fn: Callable[[ComposeProject, ContainerRuntime, bool], Awaitable[None]]
    | None = None,
) -> None:
    if cleanup_fn is None:
        cleanup_fn = project_cleanup

    # urge the user to let this operation complete
    print(
        Panel(
            f"[bold][blue]Cleaning up {runtime.name} environments "
            + "(please do not interrupt this operation!):[/blue][/bold]",
        )
    )

    # cleanup all of the projects in parallel
    async with anyio.create_task_group() as tg:
        for project in projects:
            tg.start_soon(
                coro_print_exceptions,
                f"cleaning up {runtime.name} environment",
                cleanup_fn,
                project,
                runtime,
                False,
            )


async def cli_cleanup(project_name: str | None, runtime: ContainerRuntime) -> None:
    # enumerate all inspect projects
    projects = await compose_ls(runtime)

    # filter by project name
    if project_name:
        projects = list(filter(lambda p: p.Name == project_name, projects))

    # if the config files are missing then blank them out so we get auto-compose
    for project in projects:
        if project.ConfigFiles and not Path(project.ConfigFiles).exists():
            project.ConfigFiles = None

    # clean them up
    if len(projects) > 0:
        # create compose projects
        compose_projects = [
            await ComposeProject.create(name=project.Name, config=project.ConfigFiles)
            for project in projects
        ]

        # do the cleanup
        async def down_cleanup(
            project: ComposeProject, rt: ContainerRuntime, quiet: bool
        ) -> None:
            await compose_down(project, rt, quiet)

        await cleanup_projects(compose_projects, runtime, cleanup_fn=down_cleanup)

        # remove auto compose files
        for compose_project in compose_projects:
            safe_cleanup_auto_compose(compose_project.config)
