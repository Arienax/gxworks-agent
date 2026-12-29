# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Independent MCP launcher, with explicit Web bridge and saved-snapshot modes."""

import argparse
import json
import logging
import os
import sys
from contextlib import redirect_stdout
from pathlib import Path
from shared.project_info import PROJECT_URL


class _StderrParser(argparse.ArgumentParser):
    def _print_message(self, message, file=None):
        super()._print_message(message, sys.stderr)


def _has_option(raw_args, name):
    return any(value == name or value.startswith(name + "=") for value in raw_args)


def _service_connection(args, raw_args, parser):
    from .service_credentials import load_service_binding
    from .service_client import validate_service_url

    token = os.environ.get(args.service_token_env, "").strip()
    # A fully specified headless connection must not touch local credentials.
    binding = {} if args.service_url and token and (args.project or args.check) else (load_service_binding() or {})
    explicit_url = bool(args.service_url)
    service_url = args.service_url or binding.get("service_url") or "http://127.0.0.1:8765"
    service_url = validate_service_url(service_url)
    matching_binding = binding if binding.get("service_url") == service_url else {}
    if not token and binding:
        bound_url = validate_service_url(binding.get("service_url"))
        if explicit_url and bound_url != service_url:
            parser.error("The saved MCP credential belongs to another local Web service. Start that service or provide the matching token environment variable.")
        if bound_url == service_url:
            token = str(binding.get("agent_token") or "").strip()
    if not token:
        parser.error(
            "No local MCP credential was found. Start GXWorks Agent Web once to publish its credential, "
            f"or set {args.service_token_env} explicitly."
        )
    # A project bound to another origin is never a default for this service.
    project_id = args.project or matching_binding.get("project_id")
    return service_url, token, project_id


def main(argv=None) -> int:
    # Frozen Windows launchers must also emit UTF-8 diagnostic/install JSON.
    for stream in (sys.stdout, sys.stderr):
        if callable(getattr(stream, "reconfigure", None)):
            stream.reconfigure(encoding="utf-8")
    raw_args = list(argv) if argv is not None else list(sys.argv[1:])
    if raw_args and raw_args[0] in {'inspect_native_environment', 'configure_native_environment'}:
        from application.native_environment import run_native_environment_cli

        return run_native_environment_cli(raw_args)
    parser = _StderrParser(description="GXWorks Agent MCP server (Python 3.10+).",
                           epilog=f"GitHub project: {PROJECT_URL}")
    parser.add_argument("--stdio", action="store_true", help="Use stdio (the current MCP transport and default).")
    parser.add_argument("--dev", action="store_true",
                        help="Reload source between calls on a local stdio connection. Use --local with --workspace.")
    parser.add_argument("--tool-mode", choices=("direct", "compact"), default="direct",
                        help="Expose named tools (default) or a fixed discovery, read and change interface.")
    parser.add_argument("--read-budget-tokens", type=int,
        default=os.environ.get("GXWORKS_MCP_READ_BUDGET_TOKENS", "").strip() or None,
        help="Estimated tokens the host can receive in one assembled engineering read (1000–128000).")
    parser.add_argument("--check", action="store_true", help="Check the selected runtime and print a small JSON result instead of starting MCP stdio.")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--mode", choices=("local", "service", "standalone"), help="Select the runtime mode explicitly.")
    modes.add_argument("--local", action="store_true", help="Independent engineering runtime (default); local edits save without workbench review.")
    modes.add_argument("--service", action="store_true", help="Connect to the running Web service using its local binding and approval policy.")
    modes.add_argument("--standalone", action="store_true", help="Read an existing saved SessionStore snapshot without saving or executing GX.")
    parser.add_argument("--install-codex", action="store_true", help="Install the independent launcher into Codex's gxworks MCP configuration; no Web setup is needed.")
    parser.add_argument("--state-dir", type=Path, help="Independent runtime state directory outside the engineering workspace.")
    parser.add_argument("--approval-mode", choices=("ask", "auto", "full"), help="Operator startup consent for the independent runtime's existing external actions.")
    parser.add_argument("--confirm-full-access", action="store_true", help="Explicitly consent to --approval-mode full; cannot be set by tool arguments.")
    parser.add_argument(
        "--workspace", type=Path,
        default=os.environ.get("PLC_AI_WORKSPACE_DIR", "").strip() or None,
        help="Workspace directory. Use --local --workspace for an independent writer; legacy --workspace alone selects snapshot mode.",
    )
    parser.add_argument("--project", help="Optional local project selection; snapshot mode requires it, and service mode can use its saved binding.")
    parser.add_argument("--version", help="Pin a version ID; otherwise follow the current active version.")
    parser.add_argument(
        "--service-url",
        default=os.environ.get("GXWORKS_AGENT_SERVICE_URL", "").strip() or None,
        help="Optional explicit loopback Web origin. Normally discovered automatically from the running Web workbench.",
    )
    parser.add_argument(
        "--service-token-env",
        default=os.environ.get("GXWORKS_AGENT_TOKEN_ENV", "").strip() or "PLC_WEB_AGENT_TOKEN",
        help="Optional environment variable containing the Agent token. Normal Windows use reads Credential Manager instead.",
    )
    args = parser.parse_args(raw_args)
    args.local |= args.mode == "local"
    args.service |= args.mode == "service"
    args.standalone |= args.mode == "standalone"
    if args.read_budget_tokens is not None and not 1000 <= args.read_budget_tokens <= 128000:
        parser.error("--read-budget-tokens must be between 1000 and 128000")
    explicit_workspace = _has_option(raw_args, "--workspace")
    service_mode = bool(args.service or args.service_url or _has_option(raw_args, "--service-token-env"))
    standalone = bool(args.standalone or (explicit_workspace and not args.local and not service_mode and not args.install_codex))
    if args.dev and (standalone or service_mode or args.check or args.install_codex or getattr(sys, "frozen", False)):
        parser.error("--dev requires a local stdio server running from source. Specify --local with --workspace.")
    if (args.local or args.standalone or args.install_codex) and service_mode:
        parser.error("independent/snapshot mode cannot be combined with service connection options")
    if service_mode and explicit_workspace:
        parser.error("service mode uses the running service's workspace")
    if standalone and args.workspace is None:
        parser.error("--standalone requires --workspace or PLC_AI_WORKSPACE_DIR")
    if standalone and not args.project:
        parser.error("standalone mode requires --project")
    if standalone and (_has_option(raw_args, "--service-url") or _has_option(raw_args, "--service-token-env") or args.check):
        parser.error("standalone mode cannot be combined with service connection/check options")
    if (standalone or service_mode) and (args.approval_mode or args.confirm_full_access or args.state_dir or args.install_codex):
        parser.error("startup consent, state-dir and install-codex require the independent local runtime")
    if args.approval_mode == "full" and not args.confirm_full_access:
        parser.error("--approval-mode full requires --confirm-full-access")
    if args.confirm_full_access and args.approval_mode != "full":
        parser.error("--confirm-full-access requires --approval-mode full")
    if args.check and args.install_codex:
        parser.error("choose either --check or --install-codex")
    if sys.version_info < (3, 10):
        parser.error("MCP requires Python 3.10+")
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(levelname)s %(name)s: %(message)s")

    session = None
    try:
        with redirect_stdout(sys.stderr):
            if standalone:
                import anyio
                from .context_provider import SessionToolContextProvider
                from .server import serve_stdio

                provider = SessionToolContextProvider(args.workspace, args.project, args.version)
                runner, runner_args = serve_stdio, (provider,)
                check_result = None
            elif service_mode:
                from .service_client import ApplicationServiceClient

                service_url, token, project_id = _service_connection(args, raw_args, parser)
                client = ApplicationServiceClient(service_url, token)
                if args.check:
                    tools = client.list_tools()
                    check_result = {
                        "ok": True,
                        "service_url": service_url,
                        "project_id": project_id,
                        "tool_count": len(tools),
                    }
                    runner = runner_args = None
                else:
                    import anyio
                    from .service_client import ServiceMCPToolAdapter
                    from .server import serve_service_stdio

                    if not project_id:
                        parser.error("No MCP project is bound. Open Web → Settings → Integrations / MCP and connect the current project once.")
                    ServiceMCPToolAdapter(client, project_id, args.version)
                    runner, runner_args = serve_service_stdio, (client, project_id, args.version)
                    check_result = None
            elif args.dev:
                import anyio
                from .runtime_manager import serve_dev_stdio

                runner = serve_dev_stdio
                runner_args = (dict(workspace=args.workspace, project_id=args.project, version_id=args.version,
                                    state_dir=args.state_dir, approval_mode=args.approval_mode,
                                    confirm_full_access=args.confirm_full_access),)
            else:
                from application.engineering_session import EngineeringSession
                from .server import serve_local_stdio

                session = EngineeringSession(args.workspace, project_id=args.project, version_id=args.version,
                    state_dir=args.state_dir, approval_mode=args.approval_mode,
                    confirm_full_access=args.confirm_full_access)
                if args.install_codex:
                    from application.mcp_integrations import install_local_codex
                    check_result = install_local_codex(session, read_budget_tokens=args.read_budget_tokens,
                                                       tool_mode=args.tool_mode)
                    runner = runner_args = None
                elif args.check:
                    check_result = session.check()
                    runner = runner_args = None
                else:
                    import anyio
                    runner, runner_args = serve_local_stdio, (session,)
                    check_result = None
    except ImportError:
        parser.error("Install the optional dependencies: python -m pip install -r requirements/mcp.txt")
    except (OSError, ValueError, RuntimeError, KeyError) as error:
        parser.error(str(error))

    if args.check or args.install_codex:
        # --check is an explicit diagnostic command, not an MCP protocol stream.
        if args.tool_mode == "compact":
            check_result.update(tool_mode="compact", tool_count=3)
        print(json.dumps(check_result, ensure_ascii=False))
        return 0 if check_result["ok"] else 1
    try:
        if args.read_budget_tokens is not None or args.tool_mode != "direct":
            runner_args += (args.read_budget_tokens,)
        if args.tool_mode != "direct":
            runner_args += (args.tool_mode,)
        anyio.run(runner, *runner_args)
    except KeyboardInterrupt:
        pass
    finally:
        if session is not None:
            session.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
