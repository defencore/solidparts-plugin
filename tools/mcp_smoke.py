"""Run the installed plugin through SolidCraft's real headless MCP server."""

from itertools import count
import json
from math import atan2, degrees, hypot, isclose, pi
import os
from pathlib import Path
import subprocess
import tempfile
from threading import Timer
from unittest.mock import patch

import smoke


def all_pages(parts, entry, limit, **filters):
    rows = {}
    total = None
    while True:
        offset = len(rows)
        page = parts(entry, offset=offset, limit=limit, **filters)
        if total is None:
            total = page["total"]
        rows.update((item["id"], item) for item in page["items"])
        end = offset + len(page["items"])
        smoke.check(page["total"] == total and len(rows) == end and end <= offset + limit,
                    f"Inconsistent {entry} pagination at {offset}")
        if "next_offset" not in page:
            smoke.check(end == total, f"Incomplete {entry} results")
            return rows
        smoke.check(offset < page["next_offset"] == end < total, f"Invalid next {entry} offset")


def check_catalog(parts):
    root = parts("categories")
    families = all_pages(parts, "search", limit=64)
    sizes = sum(row["size_count"] for row in families.values())
    smoke.check(root["family_count"] == len(families) >= 1064 and root["size_count"] == sizes >= 4467,
                f"Incomplete catalog: {len(families)} families and {sizes} sizes")
    bearings = all_pages(parts, "sizes", limit=16, part="ball-bearing")
    smoke.check(len(bearings) == families["ball-bearing"]["size_count"] > 16, "Missing bearing sizes")
    robotics = all_pages(parts, "categories", limit=3, category="robotics")
    smoke.check(robotics["robotics/robots"]["assembly_count"] and "robotics/grippers" in robotics,
                "Missing robot or gripper categories")

    branch = parts("categories", category="mechanisms")
    smoke.check(any(row["id"] == "mechanisms/kinematic" and row["assembly_count"]
                    for row in branch["items"]), "Missing kinematic assemblies")
    filters = {"category": "mechanisms", "query": "Geneva drive"}
    matches = parts("search", assembly=True, **filters)["items"]
    smoke.check(any(row["id"] == "geneva-drive" for row in matches), "Assembly not found")
    for options in (dict(filters, assembly=False), dict(filters, category="fastening")):
        smoke.check(not any(row["id"] == "geneva-drive" for row in parts("search", **options)["items"]),
                    f"Search ignored filters {options}")
    matched = parts("search", query="ISO-4762 M6 × 30 mm", category="fastening/screws")["items"]
    smoke.check(any(row["id"] == "socket-head-cap" and row.get("matched_size") == "m6-30"
                    for row in matched), "Screw size not preselected")


def check_selection(parts, reject):
    filters = {"Bore": "8 mm", "Outside diameter": {"unit": "mm", "max": 22}, "Width": "7 mm"}
    bearings = parts("match", category="motion/bearings", filters=filters, editable=True)
    bearing = next(r for r in bearings["items"] if r["part"] == "ball-bearing" and r["size"] == "608")
    smoke.check(bearing["matched"]["Outside diameter"] == "22 mm", "Missing 608 dimensional match")
    smoke.check(not parts("match", part="ball-bearing", filters={**filters, "Width": "300 mm"})["total"],
                "Different sizes must never satisfy a constraint together")
    reject("match", filters={"Width": {"min": 2, "max": 1, "unit": "mm"}})
    reject("match", filters={"Unknown dimension": "2 mm"})
    gears = parts("match", part="spur-gear-pair", filters={"Input bore": "8 mm", "Ratio": "2:1",
                  "Center distance": {"max": 45, "unit": "mm"}})
    smoke.check(any(r["size"] == "m1-5-z20-z40" for r in gears["items"]), "Missed gear seat or ratio")
    size = parts("sizes", part="spur-gear-pair", query="m1-5-z20-z40")["items"][0]
    smoke.check(size["shafts"][0]["bore"] == "InputBore" and 8 in size["shafts"][0]["diameters"],
                "Missing shaft parameter or diameter choices")
    purchase = parts("engineering", part="rack-grip", supply="buy", limit=1)
    smoke.check(purchase["bom_lines"] == 3 and purchase["items"][0]["order"] == "SMC MHW2-20D1"
                and purchase["operation"]["phases"][0] == "Open", "Missing gripper motion or purchase data")
    first = parts("engineering", part="cnc-mill-3", limit=1)
    second = parts("engineering", part="cnc-mill-3", limit=1, offset=first["next_offset"])
    smoke.check(first["items"][0]["code"] != second["items"][0]["code"], "BOM pagination repeated a line")
    reject("engineering", part="unknown-component")
    reject("engineering", part="flat-washer", cycle=10)
    reject("engineering", part="rack-grip", cycle=101)


def parameters(result):
    return {row["name"]: row for row in result["parameters"]}


def center(body, axis):
    box = body["bbox"]
    return (box["min"][axis] + box["max"][axis]) / 2


def check_copies(call, parts, reject):
    washer = {"part": "flat-washer", "size": "m6"}

    def check_heights(*heights):
        model = call("measure")
        smoke.check(model["body_count"] == len(heights), "Unexpected number of washers")
        bodies = sorted(model["bodies"], key=lambda body: body["bbox"]["min"][0])
        for index, (body, height) in enumerate(zip(bodies, heights, strict=True)):
            box = body["bbox"]
            x = center(body, 0)
            smoke.check(isclose(x, 20 * index, abs_tol=1e-6), f"Unexpected washer position {x}")
            actual = box["max"][2] - box["min"][2]
            smoke.check(body["closed"] and isclose(actual, height, abs_tol=1e-6),
                        f"Washer height {actual}, expected {height}")

    first = parts("insert", **washer)
    check_heights(1.6)
    height = first["parameters"]["Height"]
    call("call_command", id="parameters.change", params={"changes": {height: "2 mm"}})
    live = parameters(parts("parameters", component=first["component"]))["Height"]
    smoke.check(live["actual"] == height and live["value"] == 2 and live["unit"] == "mm",
                "Parameter inspection missed an external edit")
    second = parts("insert", **washer, position=True, x=20, require_editable=True,
                   changes={"Height": "2.5 mm"})
    target = second["component"]
    smoke.check(second["parameters"]["Height"] != height, "Duplicate washers share a parameter")
    instances = parts("instances")["instances"]
    smoke.check({item["component"] for item in instances
                 if item["part"] == "flat-washer" and item["size"] == "m6" and item["mode"] == "model"}
                == {first["component"], target}, "Missing washer instance")
    check_heights(2, 2.5)
    changed = parts("configure", component=target, changes={"Height": "3 mm"})
    smoke.check(parameters(changed)["Height"]["value"] == 3, "Missing new height after edit")
    check_heights(2, 3)
    # Never write through a foreign parameter name or keep part of a failed batch.
    reject("configure", component=target, changes={"Height": "4 mm", height: "5 mm"})
    reject("configure", component=target, changes={"Height": "not_a_length"})
    check_heights(2, 3)
    call("call_command", id="edit.undo", params={})
    check_heights(2, 2.5)


def check_drives(call, parts):
    # The calculated center distance alone cannot tell whether the driven body moved.
    pair = parts("insert", part="spur-gear-pair", size="m1-5-z20-z40", require_editable=True)
    parts("configure", component=pair["component"], changes={"Ratio": 1.5})
    bodies = call("measure")["bodies"]
    smoke.check(len(bodies) == 2 and isclose(max(center(b, 0) for b in bodies), 37.5, abs_tol=1e-5),
                "Expected a 37.5 mm center distance for 20 and 30 teeth at module 1.5")
    tree = call("call_command", id="component.list", params={"compact": True})
    output = next(c for c in tree["components"] if c["parent"] == pair["component"]
                  and c["name"] == "Output wheel")
    # Column-major local transform. Half a tooth of phase is 180° / 30 teeth.
    x_axis = output["occurrences"][0]["transform"][0]
    phase = degrees(atan2(x_axis[1], x_axis[0]))
    smoke.check(isclose(phase, 6, abs_tol=1e-6), f"Output gear phase {phase}°, expected 6°")

    # An edited ratio must also affect real motion in the opposite direction.
    source, follower = pair["joints"]
    smoke.check(source["control"] == "input" and follower["control"] == "linked",
                "Input and linked joints must be distinguishable")
    call("call_command", id="joint.drive", params={"joint": source["id"], "value": 30})
    joints = call("call_command", id="joint.list", params={})
    driven = next(j for j in joints["joints"] if j["id"] == follower["id"])
    smoke.check(isclose(driven["values"][0]["value"], -20, abs_tol=1e-6)
                and not joints["errors"] and not joints["conflicts"], "Gear motion lost the edited ratio")
    call("call_command", id="edit.undo", params={})
    call("call_command", id="edit.undo", params={})
    call("call_command", id="edit.undo", params={})

    parts("insert", part="v-belt-drive", size="d50-r1p5-w10-c125", require_editable=True,
          changes={"CenterDistance": "144 mm"})
    belt = call("measure")["bodies"]
    smoke.check(len(belt) == 3 and isclose(max(center(b, 0) for b in belt), 144, abs_tol=1e-5),
                "Driven pulley did not follow the insertion override")
    call("call_command", id="edit.undo", params={})


def check_robotics(call, parts, reject):
    # At a quarter cycle check the solver's actual positions, not just the
    # input parameter. Mixed links use radians in .sc and degrees in commands.
    cases = {
        "machine-tending-arm": {"Shoulder": 3, "Elbow": -3.5, "Wrist pitch": 0.5},
        "rack-grip": {"Double acting rack": 4 * pi, "Left hinge": -90, "Right hinge": 90},
        "belt-xy-router": {"Near pulley rotation": 640, "Infeed traverse": 160, "Bin selection": -90},
        "amr-inventory-mast": {"Elevation screw": -360, "Camera elevation": 20},
    }
    for part, expected in cases.items():
        nominal = parts("engineering", part=part, cycle=25, limit=1)["nominal_pose"]
        predicted = {axis["name"]: axis["value"] for axis in nominal["axes"]}
        smoke.check(all(isclose(predicted[name], value, abs_tol=1e-5) for name, value in expected.items()),
                    f"{part} incorrect catalog trajectory")
        design = parts("describe", part=part, size="default")
        cycle = parameters(design)["Cycle"]
        smoke.check(design["assembly"] and cycle["editable"] and cycle["value"] == -1,
                    f"Missing manual mode on {part}")
        inserted = parts("insert", part=part, size="default", require_editable=True, fit=False)
        changed = parts("configure", component=inserted["component"], changes={"Cycle": 25})
        joints = call("call_command", id="joint.list", params={})
        smoke.check(not joints["errors"] and not joints["conflicts"], f"Unsolved motion on {part}")
        by_id = {j["id"]: j["values"][0]["value"] for j in joints["joints"]}
        values = {j["name"]: by_id[j["id"]] for j in changed["joints"]}
        for name, target in expected.items():
            smoke.check(name in values and isclose(values[name], target, abs_tol=1e-5),
                        f"{part} {name} at Cycle 25: expected {target}, got {values.get(name)}")
        call("call_command", id="edit.undo", params={})
        call("call_command", id="edit.undo", params={})

    # This assembly's 214 features fit on their own, but replaying its
    # parameters, placements, joints and finishes exceeds 256 host calls.
    bridge = {"part": "quad-tool-bridge", "size": "default"}
    design = parts("describe", **bridge)
    smoke.check(design["assembly"] and not design["editable"], "Oversized bridge advertised as editable")
    reject("insert", **bridge, require_editable=True)
    reject("insert", **bridge, changes={"Cycle": 25})
    snapshot = parts("insert", **bridge, fit=False)
    smoke.check(snapshot["bodies"] and not snapshot["editable"], "Expected a fixed bridge assembly")
    call("call_command", id="edit.undo", params={})
    smoke.check(not parts("instances")["instances"] and not call("measure")["body_count"],
                "Robot tests left a partial insertion")


def check_planets(call, radius, width):
    gears = [body for body in call("measure")["bodies"] if body["bbox"]["min"][0] > 50]
    smoke.check(len(gears) == 5 and all(body["closed"] and isclose(body["bbox"]["max"][2], width)
                                        for body in gears), "Expected five rebuilt planetary gears")
    # Ring and sun stay at the translated origin. All three planet centers must
    # move with the pitch radius when the active tooth counts change.
    smoke.check(any(isclose(center(b, 0), 100 + radius, abs_tol=1e-5)
                    and isclose(center(b, 1), 0, abs_tol=1e-5) for b in gears),
                "The carrier rotated away from its original phase")
    radii = sorted(hypot(center(body, 0) - 100, center(body, 1)) for body in gears)
    smoke.check(all(isclose(r, expected, abs_tol=1e-5)
                    for r, expected in zip(radii, [0, 0, radius, radius, radius], strict=True)),
                f"Planetary gear radii {radii}, expected all three planets at {radius} mm")


def check_mechanism(call, parts, reject):
    gear = {"part": "planetary-gear-set", "size": "m1-s18-p18-r54"}
    design = parts("describe", **gear)
    inputs = parameters(design)
    smoke.check(design["editable"] and design["assembly"] and inputs["Ratio"]["editable"]
                and "3.5" in inputs["Ratio"]["allowed"] and not inputs["SunTeeth"]["editable"],
                "Missing planetary ratio choices or unlocked derived dimension")
    inserted = parts("insert", **gear, require_editable=True, position=True, x=100)
    target = inserted["component"]
    check_planets(call, 18, 6)
    smoke.check(design["joints"][0]["control"] == "input" and len(inserted["joints"]) == 5,
                "Missing joint controls on planetary gear set")
    changed = parts("configure", component=target, changes={"Ratio": 3.5, "FaceWidth": "8 mm"})
    values = parameters(changed)
    smoke.check(values["Ratio"]["value"] == 3.5 and values["SunTeeth"]["value"] == 24
                and values["FaceWidth"]["value"] == 8, "Planetary edits did not propagate")
    check_planets(call, 21, 8)
    reject("configure", component=target, changes={"SunTeeth": 20})
    reject("configure", component=target, changes={"Ratio": 99, "FaceWidth": "9 mm"})
    live = parameters(parts("parameters", component=target))
    smoke.check(live["Ratio"]["value"] == 3.5 and live["FaceWidth"]["value"] == 8,
                "An invalid gear ratio partially changed the mechanism")
    call("call_command", id="edit.undo", params={})
    restored = parameters(parts("parameters", component=target))
    smoke.check(restored["Ratio"]["value"] == 4 and restored["SunTeeth"]["value"] == 18
                and restored["FaceWidth"]["value"] == 6, "Batch edit was not a single undo step")
    check_planets(call, 18, 6)


def check_reopened(call, parts):
    # A new headless process must rediscover bindings from the design alone.
    rows = parts("instances")["instances"]
    smoke.check(len(rows) == 3, "Expected two washers and a gear set after reopening")
    washers = [parameters(parts("parameters", component=row["component"]))["Height"]["value"]
               for row in rows if row["part"] == "flat-washer"]
    smoke.check(sorted(washers) == [2, 2.5], "Washer edits did not survive reopening")
    gear = next(row["component"] for row in rows if row["part"] == "planetary-gear-set")
    check_planets(call, 18, 6)
    changed = parts("configure", component=gear, changes={"Ratio": 3.5})
    smoke.check(parameters(changed)["SunTeeth"]["value"] == 24, "Reopened gear lost its rules")
    live = {j["id"]: j["name"] for j in call("call_command", id="joint.list", params={})["joints"]}
    smoke.check(len(changed["joints"]) == 5 and all(live[j["id"]] == j["actual"] for j in changed["joints"]),
                "Reopened gear lost its joint IDs")
    check_planets(call, 21, 6)


def exercise(server, model, reopen):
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

    def parts(entry, **arguments):
        return call(f"solidparts.{entry}", **arguments)["result"]

    def reject(entry, **arguments):
        reply = rpc("tools/call", name=f"solidparts.{entry}", arguments=arguments)
        smoke.check(reply.get("isError"), f"Unexpected success for {entry} {arguments}")

    rpc("initialize", protocolVersion="2025-06-18", capabilities={},
        clientInfo={"name": "solidparts-test", "version": "1"})
    rpc("notifications/initialized")
    if reopen:
        check_reopened(call, parts)
        return

    tools = {t["name"]: t["plugin"]["effect"] for t in rpc("tools/list")["tools"]
             if t.get("plugin", {}).get("id") == "solidparts"}
    for name in ("status", "categories", "search", "sizes", "match", "engineering", "describe", "instances", "parameters",
                 "insert", "configure"):
        effect = "edit" if name in ("insert", "configure") else "read"
        smoke.check(tools.get(f"solidparts.{name}") == effect, f"Expected {effect} tool {name}")

    smoke.check(not parts("status")["revision"], "Expected embedded catalog")
    check_catalog(parts)
    check_selection(parts, reject)

    # Clients that only expose core tools can still discover and run the command.
    name = "solidparts.search"
    entries = call("call_command", id="plugin.tools", params={"name": name})["tools"]
    entry = next(item for item in entries if item["name"] == name)
    found = call("call_command", id=name, params={
        "approval": entry["approval"], "params": {"query": "flat washer"},
    })["result"]["items"]
    smoke.check(any(row["id"] == "flat-washer" for row in found), "Washer not found")
    sizes = parts("sizes", part="flat-washer", query="m6")["items"]
    smoke.check(any(row["id"] == "m6" and "model" in row["editable_modes"] for row in sizes),
                "Editable M6 washer not found")
    smoke.check(call("measure")["body_count"] == 0, "Catalog lookup changed the design")
    screw = {"part": "socket-head-cap", "size": "m3-6"}
    reject("insert", **screw, method="snapshot", require_editable=True)
    # A zero-length shank fails in the kernel after the component has been created.
    reject("insert", **screw, changes={"Length": "0 mm"})
    smoke.check(not parts("instances")["instances"] and call("measure")["body_count"] == 0
                and len(call("call_command", id="component.list", params={"compact": True})["components"]) == 1
                and not call("call_command", id="parameters.list", params={"filter": "user"})["parameters"],
                "Failed insertion left a partial model")
    check_drives(call, parts)
    check_robotics(call, parts, reject)
    check_copies(call, parts, reject)
    check_mechanism(call, parts, reject)
    call("call_command", id="file.save", params={"path": str(model)})


def verify():
    with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, SOLIDCRAFT_SETTINGS_DIR=folder):
        host = [smoke.cli_path(), "--plugins-dir", str(Path(folder) / "plugins"), "--keep-plugin-approvals"]
        os.environ.pop("SOLIDCRAFT_CLI", None)  # Do not point the Python launcher at itself.
        source = {"path": str(Path(__file__).resolve().parents[1] / "dist/solidparts.zip")}
        smoke.install(host, source)
        model = Path(folder) / "designs" / "parts.sc"
        model.parent.mkdir()
        for reopen in (False, True):
            args = ["--in", str(model)] if reopen else ["--allow-path", str(model.parent)]
            with subprocess.Popen([*host, "mcp", "--headless", "--structured", *args],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding="utf-8") as server:
                timeout = Timer(480, server.kill)
                timeout.start()
                try:
                    exercise(server, model, reopen)
                finally:
                    timeout.cancel()
            smoke.check(server.returncode == 0, "MCP server did not shut down cleanly")
        print("Verified MCP pagination, robot motion, fixed fallback, independent edits, undo and reopen.")


if __name__ == "__main__":
    verify()
