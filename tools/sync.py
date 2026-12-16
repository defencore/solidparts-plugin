"""Update an approved SolidParts catalog once or every hour while this program runs."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
import zlib

import catalog
import feed


def default_plugins():
    if sys.platform == "darwin":
        root = Path.home() / "Library/Application Support/SolidCraft"
    elif sys.platform == "win32":
        root = Path(os.environ["LOCALAPPDATA"]) / "SolidCraft"
    else:
        root = Path(os.getenv("XDG_DATA_HOME") or Path.home() / ".local/share") / "solidcraft"
    return root / "plugins"


def approved_plugin(folder, plugins_dir, cli):
    """Return a runner bound to the exact package and grants the user approved."""
    mac = Path("/Applications/SolidCraft.app/Contents/MacOS/solidcraft-cli")
    cli = (cli or os.getenv("SOLIDCRAFT_CLI") or shutil.which("solidcraft-cli")
           or (mac if mac.is_file() else "solidcraft"))
    plugins = Path(plugins_dir or default_plugins()).expanduser().resolve()
    host = [cli, "--plugins-dir", str(plugins), "--keep-plugin-approvals", "exec"]
    # The PyPI launcher also reads SOLIDCRAFT_CLI. Never recurse or install a CLI.
    env = os.environ.copy()
    env.pop("SOLIDCRAFT_CLI", None)
    env["SOLIDCRAFT_NO_DOWNLOAD"] = "1"

    def execute(command, **params):
        result = subprocess.run([*host, command, json.dumps(params)], env=env,
                                capture_output=True, encoding="utf-8", timeout=180)
        if result.returncode:
            raise RuntimeError(result.stderr.strip() or f"SolidCraft failed to run {command}")
        return json.loads(result.stdout)

    grants = execute("plugin.grants")["grants"]
    grant = next((g for g in grants if g["id"] == "solidparts" and g["status"] == "current"), None)
    if not grant:
        raise RuntimeError("Install and approve SolidParts in SolidCraft before syncing.")
    approval = grant["package_hash"]
    tools = execute("plugin.tools", name="solidparts.refresh")["tools"]
    if not any(t["name"] == "solidparts.refresh" and t.get("approval") == approval for t in tools):
        raise RuntimeError("Enable or update SolidParts in SolidCraft to use catalog sync.")
    if folder is not None:
        allowed = next((f for f in grant["folders"] if f["name"] == "catalog" and f["read"]), None)
        if not allowed or Path(allowed["folder"]).resolve() != folder:
            raise RuntimeError(f"Choose the same folder in SolidCraft's catalog read grant and --folder: {folder}")

    def run(entry, **params):
        return execute("plugin.run", path=str(plugins / "solidparts"), entry=entry,
                       approval=approval, params=params)["result"]

    return run


def download_models(site, data, fingerprints, cache):
    paths = list(dict.fromkeys(v[key] for item in data["items"] for v in item["variants"]
                               for key in catalog.MODELS if key in v))
    if fingerprints:
        catalog.check(cache.resolve() == cache, "Model cache must stay in the approved folder")
        cache.mkdir(exist_ok=True)

    def fetch(path):
        # Never assume a stable URL implies unchanged geometry. Only reuse bytes
        # matching the fingerprint in this revision, even on a local cache hit.
        expected = fingerprints.get(path)
        raw = None
        if expected:
            try:
                cached = catalog.read(cache, expected + ".sc")
                if catalog.fingerprint(cached) == expected:
                    raw = cached
            except (OSError, ValueError):
                pass
        downloaded = raw is None
        if downloaded:
            raw = catalog.read(site, path)
            if expected:
                catalog.check(catalog.fingerprint(raw) == expected,
                              f"{path} does not match the published SolidParts preview")
        try:
            return raw, len(catalog.document(raw)), expected if downloaded else None
        except (ValueError, KeyError, TypeError, zipfile.BadZipFile, RuntimeError,
                EOFError, zlib.error) as exc:
            raise ValueError(f"{path}: invalid SolidCraft design ({exc})") from exc

    print(f"Checking {len(paths)} SolidParts model files.", flush=True)
    assets = {}
    total = expanded = 0
    with ThreadPoolExecutor(max_workers=8) as pool:
        # Limit pending downloads even on Python versions whose map eagerly queues all inputs.
        for start in range(0, len(paths), 16):
            batch = paths[start:start + 16]
            for path, (raw, size, save) in zip(batch, pool.map(fetch, batch)):
                total += len(raw)
                expanded += size
                catalog.check(total <= 256 * catalog.MIB and expanded <= 1024 * catalog.MIB,
                              "Catalog exceeds the sync size limit")
                if save:
                    with tempfile.TemporaryDirectory(dir=cache) as tmp:
                        archive = Path(tmp) / "model.sc"
                        archive.write_bytes(raw)
                        archive.replace(cache / (save + ".sc"))
                assets[path] = raw
    return assets


def sync(folder, *, site=None, plugins_dir=None, cli=None, disable=False):
    folder = Path(folder).expanduser().resolve()
    run = approved_plugin(None if disable else folder, plugins_dir, cli)
    if disable:
        revision = ""
    else:
        state = run("status")
        current = state["revision"]
        source = catalog.read(site, catalog.INDEX, 16 * catalog.MIB)
        revision = hashlib.sha256(source).hexdigest()
        if current == revision:
            return revision
        if revision == state.get("bundled"):
            # The user already has every model in this revision, including the photos.
            if current:
                run("refresh", revision="")
            return revision
        published = json.loads(source)
        data = catalog.select(published)
        store = folder / "v2"
        target = store / revision
        catalog.check(store.resolve() == store and target.resolve() == target,
                      "Catalog snapshots must stay in the approved folder")
        # Completed snapshots are immutable. Retry a failed activation without downloading again.
        if not target.is_dir():
            store.mkdir(parents=True, exist_ok=True)
            fingerprints = catalog.model_fingerprints(published, required=site is None)
            assets = download_models(site, data, fingerprints, folder / "solidparts-cache-v1")
            with tempfile.TemporaryDirectory(dir=store) as tmp:
                staged = Path(tmp) / "snapshot"
                staged.mkdir()
                feed.write_snapshot(staged, data, assets.__getitem__)
                catalog.check(catalog.read(site, catalog.INDEX, 16 * catalog.MIB) == source,
                              "The catalog changed during sync. Retry.")
                staged.rename(target)

    run("refresh", revision=revision)
    catalog.check(run("status")["revision"] == revision,
                  "SolidCraft did not activate the requested catalog revision")
    return revision


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, default=Path.home() / "SolidParts",
                        help="Folder approved for catalog reading in SolidCraft (default: ~/SolidParts)")
    parser.add_argument("--site", type=Path, help="Use a local copy of the published site")
    parser.add_argument("--plugins-dir", type=Path, help="Override SolidCraft's plugin directory")
    parser.add_argument("--cli", help="Path to the installed SolidCraft CLI")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--enable", action="store_true", help="macOS: enable hourly sync at login")
    mode.add_argument("--watch", action="store_true", help="Check now and hourly until stopped")
    mode.add_argument("--disable", action="store_true", help="Use bundled parts again, keeping downloaded files")
    args = parser.parse_args(argv)
    try:
        if args.enable:
            if sys.platform != "darwin" or not zipfile.is_zipfile(sys.argv[0]):
                parser.error("--enable needs the released solidparts-sync.pyz on macOS")
            if args.site or args.cli or args.plugins_dir:
                parser.error("--enable uses the standard SolidCraft installation and solidparts.io")
            import startup
            folder = args.folder.expanduser().resolve()
            approved_plugin(folder, None, None)
            startup.enable(Path(sys.argv[0]).resolve(), folder)
            print(f"Enabled hourly catalog sync for {folder}. The first check runs now in the background.")
            return 0
        if args.disable and sys.platform == "darwin" and not (args.site or args.plugins_dir or args.cli):
            import startup
            startup.disable()
        while True:
            try:
                revision = sync(args.folder, site=args.site, plugins_dir=args.plugins_dir,
                                cli=args.cli, disable=args.disable)
                print(f"Active SolidParts catalog: {revision or 'bundled'}", flush=True)
            except (OSError, ValueError, RuntimeError, KeyError, TypeError, AttributeError,
                    subprocess.SubprocessError) as exc:
                print(f"SolidParts sync failed: {exc}", file=sys.stderr)
                if not args.watch:
                    return 1
            if not args.watch:
                return 0
            time.sleep(3600)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"SolidParts startup failed: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
