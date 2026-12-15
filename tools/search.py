"""Build the offline catalog lookup tables and their read-only command schemas."""

import json

import zstandard

import feed


def entries():
    paging = {
        "limit": {"type": "integer", "minimum": 1, "maximum": 256, "default": 20},
        "offset": {"type": "integer", "minimum": 0, "default": 0},
    }

    def entry(name, description, fields, required):
        return {
            "name": name, "effect": "read", "host_ui": False,
            "input_schema": {
                "type": "object", "description": description, "additionalProperties": False,
                "properties": {**fields, **paging}, "required": required,
            },
        }

    return [
        entry("search", "Find SolidParts families. Pass an item id to solidparts.sizes.", {
            "query": {"type": "string", "description": "Name, keyword, standard or size, e.g. ISO 4762 M6x20 or 608-2RS."},
            "category": {"type": "string", "description": "Category path, e.g. motion or motion/bearings."},
        }, []),
        entry("sizes", "List size ids, dimensions and insertion modes for solidparts.insert.", {
            "part": {"type": "string", "description": "Family id from solidparts.search."},
            "query": {"type": "string", "description": "Size or designation, e.g. M6x20 or 608."},
        }, ["part"]),
    ]


def build_index(catalog, build):
    def encode(data):
        return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()

    # Preserve catalog order. Keep the text for filtering out of the public replies.
    families = []
    offsets = {}
    compressor = zstandard.ZstdCompressor(level=8)
    with (build / "sizes.bin").open("wb") as output:
        for item in catalog["items"]:
            families.append(feed.family_row(item))
            variants = {v["id"]: feed.size_row(v) for v in item["variants"]}
            start = output.tell()
            raw = encode(variants)
            output.write(compressor.compress(raw))
            offsets[item["id"]] = [start, output.tell(), len(raw)]
    (build / "search.json").write_bytes(encode(families))
    (build / "sizes.json").write_bytes(encode(offsets))
