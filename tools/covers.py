"""Illustrated category choices for the SolidCraft picture grid."""

from PIL import Image


IMAGE = "x-solidcraft-image"
PICTURE_LIMIT = 256

# Keep the most recognisable shapes visible even when the site's sort order changes.
# Other categories use the first part in each branch of the catalog.
FEATURED = {
    "all": ("socket-head-cap", "spur-gear", "rotary-shaft-seal", "pivot-lever"),
    "fastening": ("socket-head-cap", "nylon-lock-nut", "flat-washer", "hex-standoff"),
    "motion": ("ball-bearing", "spur-gear", "v-belt-drive", "shaft-collar"),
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


def montage(package, name, images):
    """Center each product in a cell, preserving its aspect ratio and transparency."""
    canvas = Image.new("RGBA", (320, 320))
    for index, image in enumerate(images):
        with Image.open(package / image) as source:
            tile = source.convert("RGBA")
        tile = tile.crop(tile.getbbox())
        tile.thumbnail((144, 144), Image.Resampling.LANCZOS)
        x = 160 if len(images) == 3 and index == 2 else 80 + (index % 2) * 160
        y = 160 if len(images) == 2 else 80 + (index // 2) * 160
        canvas.alpha_composite(tile, (x - tile.width // 2, y - tile.height // 2))
    path = package / "covers" / f"{name}.png"
    path.parent.mkdir(exist_ok=True)
    canvas.save(path)
    return path.relative_to(package).as_posix()


def choices(catalog, parts, package):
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
        images = list(dict.fromkeys(pictures[p] for p in order if p in members))[:4]
        # Reuse existing images for leaves and when the host's picture budget is full.
        image = images[0]
        if remaining > 0 and len(images) > 1 and (key == "all" or key in parents):
            image = montage(package, len(result), images)
            remaining -= 1
        label = SHORT.get(group["name"], group["name"])
        result.append({"const": key, "title": f"{label} · {len(members)}", IMAGE: image})
    return result
