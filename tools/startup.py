"""Opt-in hourly SolidParts Sync for the current macOS login."""

from io import BytesIO
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile
from xml.parsers.expat import ExpatError
import zipfile

LABEL = "io.solidparts.catalog"
MODULES = {"__main__.py", "startup.py", "sync.py", "feed.py", "catalog.py"}


def _paths():
    library = Path.home().resolve() / "Library"
    return (library / "Application Support/SolidParts/solidparts-sync.pyz",
            library / "LaunchAgents" / f"{LABEL}.plist")


def _existing(path):
    if path.resolve() != path or (path.exists() and
                                  (not path.is_file() or path.stat().st_uid != os.getuid())):
        raise ValueError(f"Unsafe SolidParts Sync destination: {path}")
    return path.read_bytes() if path.exists() else None


def _validate_archive(data):
    # Recognize our packaged client, including a previous version left by --disable.
    try:
        with zipfile.ZipFile(BytesIO(data)) as app:
            if sorted(app.namelist()) == sorted(MODULES) and not app.testzip():
                return
    except zipfile.BadZipFile:
        pass
    raise ValueError("Expected the packaged solidparts-sync.pyz")


def _job(python, client, folder):
    return {"Label": LABEL, "StartInterval": 3600, "RunAtLoad": True,
            "ProgramArguments": [python, str(client), "--folder", str(folder)]}


def _installed(agent, client):
    data = _existing(agent)
    if data is None:
        return None
    try:
        job = plistlib.loads(data)
        python, _, _, folder = job["ProgramArguments"]
        if (Path(python).is_absolute() and Path(folder).is_absolute()
                and job == _job(python, client, folder)):
            return data
    except (plistlib.InvalidFileException, ExpatError, KeyError, TypeError, ValueError):
        pass
    raise ValueError(f"Unrecognized LaunchAgent: {agent}")


def _write(path, data):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        staged = Path(tmp.name)
        try:
            tmp.write(data)
            tmp.close()
            staged.replace(path)
        finally:
            staged.unlink(missing_ok=True)


def _launchctl(action, agent):
    domain = f"gui/{os.getuid()}"
    args = [domain, str(agent)] if action == "bootstrap" else [f"{domain}/{LABEL}"]
    result = subprocess.run(["/bin/launchctl", action, *args], capture_output=True,
                            text=True, timeout=30)
    if action == "bootout" and result.returncode in (3, 113):  # Service already unloaded.
        return False
    if result.returncode:
        raise RuntimeError(f"launchctl {action} failed: {result.stderr.strip()}")
    return True


def enable(archive: Path, folder: Path):
    """Install only the local zipapp. Never run code from the catalog folder."""
    client, agent = _paths()
    folder = folder.expanduser().resolve()
    if any(path == folder or folder in path.parents for path in (client, agent)):
        raise ValueError("Select a catalog folder separate from SolidParts Sync")
    data = archive.read_bytes()
    _validate_archive(data)
    previous = _existing(client)
    if previous is not None:
        _validate_archive(previous)
    prior_job = _installed(agent, client)
    job = plistlib.dumps(_job(os.path.abspath(sys.executable), client, folder))
    loaded = prior_job is not None and _launchctl("bootout", agent)
    changed = []
    try:
        for path, old, new in ((client, previous, data), (agent, prior_job, job)):
            if old != new:
                _write(path, new)
                changed.append((path, old))
        _launchctl("bootstrap", agent)
    except (OSError, RuntimeError, subprocess.SubprocessError):
        for path, old in reversed(changed):
            if old is None:
                path.unlink(missing_ok=True)
            else:
                _write(path, old)
        if loaded:
            _launchctl("bootstrap", agent)
        raise


def disable():
    """Stop our job and remove its plist, retaining the client and all catalog data."""
    client, agent = _paths()
    if _installed(agent, client) is not None:
        _launchctl("bootout", agent)
        agent.unlink()
