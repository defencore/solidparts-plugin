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

    category = {"type": "string", "description": "Path from solidparts.categories, e.g. mechanisms or motion/bearings. Omit for all parts."}
    return [
        entry("categories", "Browse immediate subcategories and counts for the whole branch. Pass an item id as category to drill down or search.", {
            "category": category,
        }, []),
        entry("search", "Find part and mechanism families. Pass an item id to solidparts.sizes.", {
            "query": {"type": "string", "description": "Name, keyword, standard or size, e.g. Geneva drive, ISO 4762 M6x20 or 608-2RS."},
            "category": category,
            "assembly": {"type": "boolean", "description": "True for families classified as Assembly in the catalog, false to exclude them. For native assembly support check sizes.assembly_modes."},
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
    (build / "categories.json").write_bytes(encode({g["id"]: g["name"] for g in catalog["groups"]}))
    (build / "search.json").write_bytes(encode(families))
    (build / "sizes.json").write_bytes(encode(offsets))
