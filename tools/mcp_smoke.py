"""Run the installed plugin through SolidCraft's real headless MCP server."""

from itertools import count
import json
from math import isclose
import os
from pathlib import Path
import subprocess
import tempfile
from threading import Timer
from unittest.mock import patch

import smoke


def exercise(server, folder, approval):
    ids = count(1)

    def rpc(method, **params):
        request = {"jsonrpc": "2.0", "method": method, "params": params}
        if not method.startswith("notifications/"):
            request["id"] = next(ids)
        print(json.dumps(request), file=server.stdin, flush=True)
        if "id" not in request:
            return
        for line in server.stdout:
            reply = json.loads(line)
            if "id" not in reply:  # The host sends resource notifications after edits.
                continue
            smoke.check(reply["id"] == request["id"] and "error" not in reply,
                        f"{method} failed: {reply.get('error', 'unexpected response ID')}")
            return reply["result"]
        raise RuntimeError(f"MCP server stopped while handling {method}")

    def call(name, **arguments):
        reply = rpc("tools/call", name=name, arguments=arguments)
        smoke.check(not reply.get("isError"), f"{name} failed: {reply.get('content')}")
        return reply["structuredContent"]["result"]

    def panel_event(event, path, *, row=None, value=None):
        return {"entry": "panel", "path": folder, "approval": approval, "params": {},
                "ui_event": {"panel": "catalog", "event": event, "path": path,
                             "row": row, "value": value}}

    def check_washer(height):
        model = call("measure")
        smoke.check(model["body_count"] == 1 and model["bodies"][0]["closed"],
                    "Expected one closed solid")
        box = model["bodies"][0]["bbox"]
        actual = box["max"][2] - box["min"][2]
        smoke.check(isclose(actual, height, abs_tol=1e-6), f"Washer height {actual}, expected {height}")

    rpc("initialize", protocolVersion="2025-06-18", capabilities={},
        clientInfo={"name": "solidparts-test", "version": "1"})
    rpc("notifications/initialized")
    tools = {t["name"]: t["plugin"]["effect"] for t in rpc("tools/list")["tools"]
             if t.get("plugin", {}).get("id") == "solidparts"}
    for name, effect in (("browse", "read"), ("search", "read"), ("sizes", "read"), ("insert", "edit")):
        smoke.check(tools.get(f"solidparts.{name}") == effect, f"Expected {effect} tool {name}")

    # The panel may request a desktop form, but must never silently insert in a headless session.
    smoke.check(call("solidparts.browse")["result"]["panel"] == "catalog", "Missing catalog panel")
    change = panel_event("change", "/filter/query", value={"text": "ISO 4762"})
    changed = call("call_command", id="plugin.run", params=change)
    smoke.check(changed["usage"]["host_calls"] > 0, "Panel search did not update the host")
    select = panel_event("select", "/parts", row="socket-head-cap")
    reply = rpc("tools/call", name="call_command", arguments={"id": "plugin.run", "params": select})
    error = reply["structuredContent"].get("plugin_error", {})
    smoke.check(reply.get("isError") and error.get("kind") == "interactive_required"
                and error.get("entry") == "solidparts.insert", "Panel selection did not request the form")

    found = call("solidparts.search", query="ISO 4762")["result"]["items"]
    smoke.check(any(row["id"] == "socket-head-cap" for row in found), "ISO 4762 not found")
    matched = call("solidparts.search", query="ISO 4762 M6x30")["result"]["items"]
    smoke.check(any(row["id"] == "socket-head-cap" and row.get("matched_size") == "m6-30"
                    for row in matched), "Screw size not preselected")

    # Clients that only expose core tools can still discover and run the command.
    name = "solidparts.search"
    entries = call("call_command", id="plugin.tools", params={"name": name})["tools"]
    entry = next(item for item in entries if item["name"] == name)
    found = call("call_command", id=name, params={
        "approval": entry["approval"], "params": {"query": "flat washer"},
    })["result"]["items"]
    smoke.check(any(row["id"] == "flat-washer" for row in found), "Washer not found")
    sizes = call("solidparts.sizes", part="flat-washer", query="m6")["result"]["items"]
    smoke.check(any(row["id"] == "m6" and "model" in row["editable_modes"] for row in sizes),
                "Editable M6 washer not found")
    smoke.check(call("measure")["body_count"] == 0, "Catalog lookup changed the design")
    inserted = call("solidparts.insert", part="flat-washer", size="m6")["result"]
    smoke.check(inserted["part"] == "flat-washer" and inserted["size"] == "m6",
                "MCP insertion did not create an M6 washer")
    check_washer(1.6)
    height = inserted.get("parameters", {}).get("Height")
    smoke.check(isinstance(height, str) and height, "Missing generated parameter for washer Height")
    call("call_command", id="parameters.change", params={"changes": {height: "2 mm"}})
    check_washer(2)


def verify():
    with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, SOLIDCRAFT_SETTINGS_DIR=folder):
        host = [smoke.cli_path(), "--plugins-dir", str(Path(folder) / "plugins"), "--keep-plugin-approvals"]
        os.environ.pop("SOLIDCRAFT_CLI", None)  # Do not point the Python launcher at itself.
        source = {"path": str(Path(__file__).resolve().parents[1] / "dist/solidparts.zip")}
        info, package = smoke.install(host, source)
        # Only plugin.run needs a path. Scope access to this temporary installation.
        with subprocess.Popen([*host, "mcp", "--headless", "--structured", "--allow-path", package["folder"]],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding="utf-8") as server:
            timeout = Timer(180, server.kill)
            timeout.start()
            try:
                exercise(server, package["folder"], info["approval"])
            finally:
                timeout.cancel()
        smoke.check(server.returncode == 0, "MCP server did not shut down cleanly")
        print("Verified MCP discovery, panel events, search, size lookup, insertion and parameter edits.")


if __name__ == "__main__":
    verify()
