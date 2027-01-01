# SPDX-FileCopyrightText: 2026 ELIXIR On-Cloud <cloud-service@elixir-europe.org>
#
# SPDX-License-Identifier: Apache-2.0

"""Run the demo workflow on Conquest, a GA4GH WES server.

Conquest runs workflows from a GitHub repository at a commit, not from TRS:
a run request names the repository as ``workflow_url`` and the commit and
the main workflow file in ``workflow_engine_parameters``. ``ga4gh-io-schema
wes-params`` stays server-neutral, so this script adds them. The host of the
form (``prototype/host/form_host.py``) does the same with ``--wes-profile
conquest``, by :func:`from_descriptor_url`. Both are workarounds until Conquest
runs workflows from TRS URLs (anuragxxd/conquest#22, anuragxxd/conquest#23).

Subcommands:

- ``request``: add Conquest's engine parameters to a run request from
  ``ga4gh-io-schema wes-params --request``;
- ``submit``: send a run request (``POST /runs``) and print the run ID;
- ``wait``: wait until a run has ended and print its ``RunLog``;
- ``run``: all of it, from the schema and the input values to the
  normalised outputs (``--dry-run`` prints the request only).

The base URL of the WES API is, e.g., ``https://conquest.example.org/ga4gh/wes/v1``.
An access token, if the server needs one, is read from the environment
variable ``WES_TOKEN``.
"""

import argparse
import json
import re
import sys
import time
import urllib.parse
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, NamedTuple

from demo_http import HTTPError, request_json
from jsonschema.exceptions import ValidationError
from register import (
    DEFAULT_REPOSITORY,
    REPOSITORY_DIR,
    check_repository,
    check_revision,
)

from ga4gh_io_schema.outputs import NormalisationError, normalise_outputs
from ga4gh_io_schema.wes import TranslationError, build_run_request

#: Directory of the demo.
DEMO_DIR = Path(__file__).resolve().parent
#: Path of the main workflow file in the repository.
DEFAULT_MAIN_WORKFLOW_PATH = f"{REPOSITORY_DIR}/demo.wdl"
#: URI schemes of input files that Conquest stages.
CONQUEST_SCHEMES = ("https", "s3")
#: Name of the environment variable with the access token.
TOKEN_ENV = "WES_TOKEN"
#: Conquest's engine parameter with the path of the main workflow file, by
#: the ``workflow_type`` of the request; it runs no other types.
MAIN_WORKFLOW_PARAMETERS = {
    "WDL": "main_workflow_path",
    "NFL": "main_script",
    "SMK": "snakefile",
}
#: Longest URL of a primary descriptor that is parsed.
MAX_URL = 2048
#: A file of a GitHub repository at a full commit SHA, by its raw URL or its
#: page. An allow-list, as the URL comes from a TRS: no user, port, query,
#: fragment or percent-encoding, and no ``.``, ``..`` or empty segment or
#: leading ``-`` in the path. The repository is checked further by
#: ``check_repository``.
_GITHUB_FILE = re.compile(
    r"https://(?:raw\.githubusercontent\.com/(?P<raw>[\w.-]+/[\w.-]+)"
    r"|github\.com/(?P<page>[\w.-]+/[\w.-]+)/blob)"
    r"/(?P<revision>[0-9a-f]{40})"
    r"/(?P<path>(?!-)(?!\.{1,2}(?:/|\Z))[\w.-]+(?:/(?!\.{1,2}(?:/|\Z))[\w.-]+)*)",
    re.ASCII,
)
#: States of WES runs that don't change any more.
FINAL_STATES = frozenset(
    {"COMPLETE", "EXECUTOR_ERROR", "SYSTEM_ERROR", "CANCELED", "PREEMPTED"}
)


class GitHubSource(NamedTuple):
    """A file of a GitHub repository at a commit.

    Attributes:
        repository: Root URL of the repository.
        revision: Full commit SHA.
        path: Path of the file in the repository.
    """

    repository: str
    revision: str
    path: str


def github_source(url: Any) -> GitHubSource:
    """Find the repository, the commit and the path that a GitHub URL names.

    Args:
        url: The ``url`` of a primary descriptor in TRS (untrusted):
            ``https://raw.githubusercontent.com/<owner>/<repo>/<sha>/<path>``
            or ``https://github.com/<owner>/<repo>/blob/<sha>/<path>``.

    Returns:
        The file.

    Raises:
        ValueError: If the URL is anything else. The message doesn't repeat
            the URL, whose query may hold a token.
    """
    if isinstance(url, str) and len(url) <= MAX_URL:
        match = _GITHUB_FILE.fullmatch(url)
        if match:
            repository = f"https://github.com/{match['raw'] or match['page']}"
            try:
                check_repository(repository)
            except ValueError:
                pass
            else:
                return GitHubSource(repository, match["revision"], match["path"])
    raise ValueError(
        "Conquest runs workflows from GitHub only, and the URL of the primary "
        "descriptor in TRS isn't that of a file on GitHub at a full commit SHA: "
        "https://raw.githubusercontent.com/<owner>/<repo>/<sha>/<path> or "
        "https://github.com/<owner>/<repo>/blob/<sha>/<path>"
    )


def from_descriptor_url(
    request: Any, url: Any, listed_path: str | None = None
) -> dict[str, Any]:
    """Turn a WES run request into Conquest's, by the descriptor's URL in TRS.

    Args:
        request: The run request, e.g. with a TRS URL as ``workflow_url``.
        url: The ``url`` of the primary descriptor in TRS (see
            :func:`github_source`).
        listed_path: The path that TRS lists for the primary descriptor, if
            known: the path on GitHub has to end with it.

    Returns:
        The request for Conquest (see :func:`add_engine_parameters`).

    Raises:
        ValueError: If the URL or the request can't be used.
    """
    source = github_source(url)
    # Finds wrong registrations; the TRS is trusted for the rest
    if listed_path is not None and not f"/{source.path}".endswith(
        "/" + "/".join(part for part in listed_path.split("/") if part not in ("", "."))
    ):
        raise ValueError(
            "The file on GitHub that the TRS names isn't the primary descriptor "
            "that it lists: their paths differ"
        )
    return add_engine_parameters(
        request, source.revision, source.repository, source.path
    )


def add_engine_parameters(
    request: Any,
    revision: str,
    repository: str = DEFAULT_REPOSITORY,
    main_workflow_path: str = DEFAULT_MAIN_WORKFLOW_PATH,
) -> dict[str, Any]:
    """Turn a WES run request into one that Conquest accepts.

    Args:
        request: The run request, e.g. from ``wes-params --request``.
        revision: Full commit SHA of the repository to run.
        repository: Root URL of the GitHub repository.
        main_workflow_path: Path of the main workflow file in the repository.

    Returns:
        A copy of the request, with ``workflow_url`` set to the repository
        and ``workflow_engine_parameters`` to the revision and the path, by
        the name that Conquest has for the ``workflow_type`` (see
        :data:`MAIN_WORKFLOW_PARAMETERS`).

    Raises:
        ValueError: If the request isn't a JSON object, the revision or the
            repository is malformed, or Conquest doesn't run the
            ``workflow_type``.
    """
    if not isinstance(request, dict):
        raise ValueError("The run request must be a JSON object")
    check_revision(revision)
    check_repository(repository)
    workflow_type = request.get("workflow_type")
    if workflow_type not in tuple(MAIN_WORKFLOW_PARAMETERS):
        raise ValueError(
            "Conquest runs only workflows of the types "
            f"{', '.join(MAIN_WORKFLOW_PARAMETERS)} (workflow_type)"
        )
    return {
        **request,
        "workflow_url": repository,
        "workflow_engine_parameters": {
            "revision": revision,
            MAIN_WORKFLOW_PARAMETERS[workflow_type]: main_workflow_path,
        },
    }


def submit(wes_url: str, request: dict[str, Any]) -> str:
    """Submit a run request.

    Args:
        wes_url: Base URL of the WES API.
        request: The run request.

    Returns:
        The ID of the run.

    Raises:
        HTTPError: If the request fails or the response has no run ID.
    """
    response = request_json("POST", f"{wes_url.rstrip('/')}/runs", request, TOKEN_ENV)
    if not isinstance(response, dict) or not isinstance(response.get("run_id"), str):
        raise HTTPError("The response of POST /runs has no run_id")
    return response["run_id"]


def wait(
    wes_url: str,
    run_id: str,
    interval: float = 10.0,
    timeout: float = 3600.0,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    """Wait until a run has ended, and return its ``RunLog``.

    Args:
        wes_url: Base URL of the WES API.
        run_id: The ID of the run.
        interval: Seconds between two checks of the state.
        timeout: Seconds to wait at most.
        sleep: Function that waits (for tests).
        clock: Monotonic clock in seconds (for tests).

    Returns:
        The ``RunLog`` of the run (``GET /runs/{run_id}``).

    Raises:
        HTTPError: If a request fails.
        TimeoutError: If the run hasn't ended in time.
    """
    base = f"{wes_url.rstrip('/')}/runs/{urllib.parse.quote(run_id, safe='')}"
    deadline = clock() + timeout
    while True:
        status = request_json("GET", f"{base}/status", token_env=TOKEN_ENV)
        state = status.get("state") if isinstance(status, dict) else None
        if state in FINAL_STATES:
            break
        if clock() + interval > deadline:
            raise TimeoutError(f"Run {run_id} hasn't ended (state {state})")
        print(f"Run {run_id}: {state}", file=sys.stderr)
        sleep(interval)
    run_log = request_json("GET", base, token_env=TOKEN_ENV)
    if not isinstance(run_log, dict):
        raise HTTPError(f"The RunLog of run {run_id} isn't a JSON object")
    return run_log


def _load_json(path: str) -> Any:
    """Read a JSON file, or standard input for ``-``."""
    if path == "-":
        return json.load(sys.stdin)
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _print_json(value: Any) -> None:
    """Print a JSON value, indented."""
    print(json.dumps(value, indent=2))


def _cmd_request(args: argparse.Namespace) -> int:
    """Add Conquest's engine parameters to a run request."""
    request = _load_json(args.request)
    _print_json(
        add_engine_parameters(
            request, args.revision, args.repository, args.main_workflow_path
        )
    )
    return 0


def _cmd_submit(args: argparse.Namespace) -> int:
    """Submit a run request and print the run ID."""
    print(submit(args.wes_url, _load_json(args.request)))
    return 0


def _cmd_wait(args: argparse.Namespace) -> int:
    """Wait until a run has ended and print its RunLog."""
    _print_json(wait(args.wes_url, args.run_id, args.interval, args.timeout))
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    """Build, submit and wait for a run, then normalise its outputs."""
    schema = _load_json(args.schema)
    values = _load_json(args.values)
    request = build_run_request(
        schema,
        values,
        workflow_url=args.repository,
        allowed_schemes=CONQUEST_SCHEMES,
    )
    request = add_engine_parameters(
        request, args.revision, args.repository, args.main_workflow_path
    )
    if args.dry_run:
        _print_json(request)
        return 0
    if not args.wes_url:
        raise ValueError("--wes-url is required unless --dry-run is given")
    run_id = submit(args.wes_url, request)
    print(f"Run {run_id} submitted", file=sys.stderr)
    run_log = wait(args.wes_url, run_id, args.interval, args.timeout)
    _print_json(normalise_outputs(schema, run_log).to_json())
    if run_log.get("state") != "COMPLETE":
        print(f"Run {run_id} ended in state {run_log.get('state')}", file=sys.stderr)
        return 1
    return 0


def _parser() -> argparse.ArgumentParser:
    """Build the parser of the command line."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)

    def engine_options(sub: argparse.ArgumentParser) -> None:
        sub.add_argument(
            "--revision",
            required=True,
            help="full commit SHA of the repository that contains the demo",
        )
        sub.add_argument(
            "--repository",
            default=DEFAULT_REPOSITORY,
            help=f"GitHub repository with the demo (default: {DEFAULT_REPOSITORY})",
        )
        sub.add_argument(
            "--main-workflow-path",
            default=DEFAULT_MAIN_WORKFLOW_PATH,
            help=f"main workflow file (default: {DEFAULT_MAIN_WORKFLOW_PATH})",
        )

    def wait_options(sub: argparse.ArgumentParser) -> None:
        sub.add_argument(
            "--interval", type=float, default=10.0, help="seconds between checks"
        )
        sub.add_argument(
            "--timeout", type=float, default=3600.0, help="seconds to wait at most"
        )

    request = commands.add_parser("request", help=_cmd_request.__doc__)
    request.add_argument("request", help="run request (JSON file, or - for stdin)")
    engine_options(request)
    request.set_defaults(func=_cmd_request)

    submit_cmd = commands.add_parser("submit", help=_cmd_submit.__doc__)
    submit_cmd.add_argument("request", help="run request (JSON file, or - for stdin)")
    submit_cmd.add_argument("--wes-url", required=True, help="base URL of the WES API")
    submit_cmd.set_defaults(func=_cmd_submit)

    wait_cmd = commands.add_parser("wait", help=_cmd_wait.__doc__)
    wait_cmd.add_argument("run_id", help="ID of the run")
    wait_cmd.add_argument("--wes-url", required=True, help="base URL of the WES API")
    wait_options(wait_cmd)
    wait_cmd.set_defaults(func=_cmd_wait)

    run = commands.add_parser("run", help=_cmd_run.__doc__)
    run.add_argument(
        "--schema",
        default=str(DEMO_DIR / "ga4gh-io.schema.json"),
        help="I/O Schema (default: the demo's)",
    )
    run.add_argument(
        "--values",
        default=str(DEMO_DIR / "values.json"),
        help="input values (default: the demo's values.json)",
    )
    run.add_argument("--wes-url", help="base URL of the WES API")
    run.add_argument(
        "--dry-run", action="store_true", help="print the run request only"
    )
    engine_options(run)
    wait_options(run)
    run.set_defaults(func=_cmd_run)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run a subcommand.

    Args:
        argv: Command-line arguments, without the program name.

    Returns:
        The exit status: 0 on success, 1 on errors (invalid arguments or
        values, a schema that doesn't comply with the profile, a failed
        request, a run that hasn't ended in time, or, for
        ``run``, a run that ended in another state than ``COMPLETE``, whose
        outputs are printed nonetheless).
    """
    args = _parser().parse_args(argv)
    try:
        return args.func(args)
    except (
        HTTPError,
        NormalisationError,
        OSError,
        TimeoutError,
        TranslationError,
        ValidationError,
        ValueError,
    ) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
