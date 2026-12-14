"""SolidCraft's native dockable catalog and its read-only commands."""


def entries():
    return [
        {
            "name": "browse", "effect": "read",
            "slots": [{"kind": "ribbon", "name": "Model", "label": "SolidParts"}],
            "input_schema": {
                "type": "object", "title": "SolidParts", "properties": {},
                "description": "Open the SolidParts catalog in a dockable panel.",
                "additionalProperties": False, "x-solidcraft-dialog": False,
                "x-solidcraft-icon": "solidparts.svg",
            },
        },
        {
            "name": "panel", "effect": "read", "host_ui": False,
            "input_schema": {
                "type": "object", "title": "SolidParts panel event",
                "description": "Desktop panel callback. Use solidparts.search for catalog queries.",
                "additionalProperties": True,
            },
        },
    ]


def layout():
    # SolidCraft checks the v1 widget tree against ui-provider.describe in src/panel.rs.
    controls = [
        {"form": {"bind": "/filter", "fields": [{
            "key": "query", "label": "Search", "kind": "text",
            "choices": [], "on_change": "panel",
        }]}},
        {"button": {"label": "Pictures", "icon": None, "entry": "panel"}},
        {"table": {
            "bind": "/parts", "row_id": "id", "select": "single",
            "columns": [{"key": "name", "label": "Choose a component", "unit": None}],
            "on_select": "panel", "on_edit": None,
        }},
    ]
    nodes = [{"widget": {"group": list(range(1, len(controls) + 1))}}]
    nodes.extend({"widget": widget} for widget in controls)
    return {
        "ui_version": 1, "workspaces": [],
        "panels": [{
            # The host prefixes this title with the plugin name.
            "id": "catalog", "title": "Catalog", "zones": ["left", "right"],
            "initially_visible": False, "default_height": 420,
            "layout": {"root": 0, "nodes": nodes},
        }],
    }
