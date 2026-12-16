"""Illustrated category choices for the SolidCraft picture grid."""

from math import ceil, sqrt

from PIL import Image


IMAGE = "x-solidcraft-image"
# The installer caps the whole ZIP at 256 entries. Reserve plugin.json,
# solidparts.svg and solidparts.wasm before allocating any PNGs.
PICTURE_LIMIT = 256 - 3

# Keep the most recognisable shapes visible even when the site's sort order changes.
# Other categories use the first part in each branch of the catalog.
FEATURED = {
    "all": ("socket-head-cap", "spur-gear", "rotary-shaft-seal", "pivot-lever"),
    "fastening": ("socket-head-cap", "nylon-lock-nut", "flat-washer", "hex-standoff"),
    "motion": ("ball-bearing", "spur-gear", "v-belt-drive", "shaft-collar"),
    "robotics": ("machine-tending-arm", "scara-feed", "bearing-chuck", "agv-steer-pod"),
    "cnc": ("cnc-mill-3", "wire-edm", "printer-open-mini", "laser-diode-xy"),
    "sealing": ("rotary-shaft-seal", "copper-sealing-washer", "o-ring"),
    "mechanisms": ("pivot-lever", "pivot-bushing", "pivot-base", "pivot-arm"),
    "fastening/nuts": ("nylon-lock-nut",),
    "motion/gear-drives": ("planetary-gear-set",),
    "sealing/static": ("o-ring",),
}

SHORT = {
    "Fastening & joining": "Fasteners",
    "Power transmission": "Transmission",
    "Self-tapping screws": "Self-tapping",
    "Levers and cranks": "Levers & cranks",
    "Lever components": "Lever parts",
}


def picture_groups(catalog):
    """Keep a separate choice per part, sharing only artwork within the same category."""
    items = catalog["items"]
    by_group = {}
    for item in items:
        by_group.setdefault(item["group"], []).append(item)
    # Reserve one render per leaf before giving All parts and the parent
    # categories dedicated covers. Otherwise these can reuse a leaf image.
    if len(by_group) > PICTURE_LIMIT:
        raise ValueError("Too many categories to illustrate within the SolidCraft ZIP limit")
    parents = {g["parent"] for g in catalog["groups"] if g["parent"]}
    target = max(len(by_group), PICTURE_LIMIT - 1 - len(parents))
    count = len(items)
    if count > target:
        featured = {key for keys in FEATURED.values() for key in keys}
        for group in by_group.values():
            group.sort(key=lambda item: item["id"] not in featured)
            # Keep the most recognisable parts on individual tiles.
            while len(group) > 1 and group[0]["id"] in featured and target > len(by_group):
                yield [group.pop(0)]
                target -= 1
                count -= 1
    # Four renders per picture cannot cover over a thousand families. Pick
    # the smallest larger grid that still keeps every image in its own leaf.
    capacity = 4
    while sum(ceil(len(group) / capacity) for group in by_group.values()) > target:
        capacity += 1
    while count > target:
        group = max(by_group.values(), key=len)
        size = min(len(group), capacity, count - target + 1)
        yield group[-size:]
        del group[-size:]
        count -= size - 1
    for group in by_group.values():
        for item in group:
            yield [item]


def montage(package, name, images):
    """Center each product in a cell, preserving its aspect ratio and transparency."""
    canvas = Image.new("RGBA", (320, 320))
    columns = ceil(sqrt(len(images)))
    rows = ceil(len(images) / columns)
    cell = canvas.width // columns
    edge = round(0.9 * cell)
    for index, image in enumerate(images):
        with Image.open(image) as source:
            tile = source.convert("RGBA")
        tile = tile.crop(tile.getbbox())
        tile.thumbnail((edge, edge), Image.Resampling.LANCZOS)
        row, column = divmod(index, columns)
        width = min(columns, len(images) - row * columns)
        x = (canvas.width - width * cell) // 2 + column * cell + cell // 2
        y = (canvas.height - rows * cell) // 2 + row * cell + cell // 2
        canvas.alpha_composite(tile, (x - tile.width // 2, y - tile.height // 2))
    path = package / f"{name}.png"
    path.parent.mkdir(exist_ok=True)
    canvas.save(path)
    return path.relative_to(package).as_posix()


def choices(catalog, parts, package, originals=None):
    pictures = {part["const"]: part[IMAGE] for part in parts}
    remaining = PICTURE_LIMIT - len(set(pictures.values()))
    groups = catalog["groups"]
    parents = {g["parent"] for g in groups}
    result = []
    for group in [{"id": "all", "name": "All parts"}, *groups]:
        key = group["id"]
        members = {item["id"]: item["group"] for item in catalog["items"]
                   if key == "all" or item["group"] == key or item["group"].startswith(key + "/")}
        if not members:
            continue
        # Cover an assortment of branches before repeating a product type.
        branches = {}
        for part, path in members.items():
            branch = path.removeprefix(key + "/").split("/")[0]
            branches.setdefault(branch, part)
        order = [*FEATURED.get(key, ()), *branches.values(), *members]
        ids = list(dict.fromkeys(p for p in order if p in members))[:4]
        images = list(dict.fromkeys(pictures[p] for p in ids))
        # Reuse existing images for leaves and when the host's picture budget is full.
        image = images[0]
        if remaining > 0 and len(images) > 1 and (key == "all" or key in parents):
            # Compose category tiles from the original renders. A montage of
            # smaller montages would be unreadable in the native picture grid.
            sources = [originals[p] for p in ids] if originals else [package / path for path in images]
            image = montage(package, f"category/{len(result)}", sources)
            remaining -= 1
        label = SHORT.get(group["name"], group["name"])
        result.append({"const": key, "title": f"{label} · {len(members)}", IMAGE: image})
    return result
