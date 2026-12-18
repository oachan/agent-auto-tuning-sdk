"""Fingerprint workspace files and directories for isolation checks."""

import stat

from .commands import sha256


def workspace_manifest(root):
    """Describe workspace contents without following links to shared state."""
    entries = {}
    for path in sorted(root.rglob("*")):
        mode = path.lstat().st_mode
        name = path.relative_to(root).as_posix()
        if stat.S_ISDIR(mode):
            entries[name] = {"mode": stat.S_IMODE(mode)}
        elif stat.S_ISREG(mode):
            entries[name] = {
                "mode": stat.S_IMODE(mode),
                "sha256": sha256(path),
            }
        else:
            raise ValueError(f"Workspace entry must be a regular file or directory: {path}")
    return entries
