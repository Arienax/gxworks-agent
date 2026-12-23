# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Single-worker local service launcher. Never start GX on page load."""
import argparse
import os
import secrets
import sys
import threading
from pathlib import Path


def _wait_for_server(server, stopped):
    while not stopped.wait(0.1):
        if server.started:
            return True
    return False


def _open_when_started(server, url, stopped):
    """Open only after this server bound its port, never an unrelated listener."""
    if not _wait_for_server(server, stopped):
        return
    import webbrowser

    try:
        if not webbrowser.open(url, new=2):
            print("Browser did not open; use the Workbench link above.", file=sys.stderr)
    except Exception:
        print("Browser could not open; use the Workbench link above.", file=sys.stderr)


def _report_knowledge_when_started(server, stopped):
    if not _wait_for_server(server, stopped):
        return
    from application.execution import knowledge_runtime_status

    knowledge = knowledge_runtime_status()
    if knowledge["status"] != "available" and not stopped.is_set():
        import json
        print("PLC knowledge unavailable in this Web runtime: " + json.dumps(knowledge, ensure_ascii=True), file=sys.stderr)
        print("Check the manual catalog or the configured full_facts mount for this runtime: " + sys.executable, file=sys.stderr)


def _watch_launcher_stop(server, name, stopped):
    import win32event

    event = win32event.CreateEvent(None, True, False, name)
    try:
        while not stopped.is_set():
            if win32event.WaitForSingleObject(event, 200) == win32event.WAIT_OBJECT_0:
                server.should_exit = True
                return
    finally:
        event.Close()


def main(argv=None):
    parser = argparse.ArgumentParser(description="GXWorks Agent local web workbench")
    # The workspace is normally chosen in the browser; passing one keeps scripted
    # and unattended runs working without an interactive step.
    parser.add_argument("--workspace", type=Path, default=None,
                        help="Engineering workspace. Omit to choose it in the browser.")
    parser.add_argument("--state-dir", type=Path)
    parser.add_argument("--static-dir", type=Path, help="Serve a separately built frontend directory.")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--read-only", action="store_true")
    parser.add_argument("--open-browser", action="store_true", help="Open the workbench page once this service is ready.")
    parser.add_argument("--no-service-discovery", action="store_true", help="Do not replace the local MCP service credential (isolated validation).")
    parser.add_argument("--launcher-event", help=argparse.SUPPRESS)
    parser.add_argument("--launcher-log", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--gxworks2-directory", action="store_true", help="Print the detected GX Works2 executable directory and exit.")
    args = parser.parse_args(argv)
    if args.gxworks2_directory:
        from application.gxw_delivery import installation

        executable = installation()
        print(executable.parent if executable is not None else "")
        return 0
    if not 1024 <= args.port <= 65535:
        parser.error("Use a port from 1024 to 65535")
    if args.static_dir and not (args.static_dir / "index.html").is_file():
        parser.error("--static-dir must contain a built index.html")
    if args.launcher_log is not None:
        from contextlib import redirect_stderr, redirect_stdout
        with args.launcher_log.open("w", encoding="utf-8", buffering=1) as log, redirect_stdout(log), redirect_stderr(log):
            return _serve(args)
    return _serve(args)


def _serve(args):
    from .app import create_app
    import uvicorn
    agent_token = os.environ.get("PLC_WEB_AGENT_TOKEN") or secrets.token_urlsafe(32)
    origin = "http://127.0.0.1:" + str(args.port)
    app = create_app(args.workspace, state_dir=args.state_dir, read_only=args.read_only,
        origin=origin, agent_token=agent_token, static_dir=args.static_dir)
    print("Workbench link: " + origin, file=sys.stderr)

    credential_published = False
    if not args.no_service_discovery:
        try:
            from integrations.mcp.service_credentials import load_service_binding, save_service_binding
            previous = load_service_binding() or {}
            previous_project = previous.get("project_id")
            try:
                bound = app.state.service
                known_projects = {str(item.get("id") or "") for item in bound.projects.list_projects()}
            except Exception:
                # The workspace is chosen in the browser; publish the endpoint now.
                known_projects = set()
            project_binding = previous_project if previous_project in known_projects else None
            credential_published = save_service_binding(origin, agent_token, project_binding)
        except Exception:
            # Discovery is convenience only; startup remains available without it.
            credential_published = False
    if credential_published:
        print("MCP service credential saved locally; MCP clients can connect without copying a token.", file=sys.stderr)
    elif args.no_service_discovery:
        print("MCP credential publication disabled for this service.", file=sys.stderr)
    elif os.name != "nt":
        print("MCP automatic credential discovery is Windows-only; use PLC_WEB_AGENT_TOKEN on this platform.", file=sys.stderr)
    else:
        print("MCP credential auto-save is unavailable; set PLC_WEB_AGENT_TOKEN explicitly if MCP is needed.", file=sys.stderr)

    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=args.port, workers=1, access_log=False))
    stopped = threading.Event()
    # The catalog check can load the SQLite registry. Keep it off the listening path.
    threading.Thread(target=_report_knowledge_when_started, args=(server, stopped), daemon=True, name="web-knowledge-check").start()
    if args.launcher_event:
        threading.Thread(target=_watch_launcher_stop, args=(server, args.launcher_event, stopped), daemon=True).start()
    if args.open_browser:
        threading.Thread(target=_open_when_started, args=(server, origin, stopped), daemon=True, name="web-login-launcher").start()
    try:
        server.run()
    finally:
        stopped.set()
        # Keep the private local binding in Credential Manager.  Once this Web
        # process exits its token is harmless because no service accepts it;
        # the next startup atomically replaces the token/origin and can retain
        # the previously bound project when it still exists in this workspace.
    return 0 if server.started else 1


if __name__ == "__main__":
    # Child-process mode: the folder dialog needs its own single-threaded
    # apartment, so the service asks a separate process for one path.
    if "--pick-directory" in sys.argv[1:]:
        from .native_picker import main as pick_main
        raise SystemExit(pick_main())
    raise SystemExit(main())
