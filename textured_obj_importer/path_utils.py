"""Path helpers for resolving absolute/relative file paths against the
FreeCAD document file location.

All helpers avoid Path.resolve() where possible so that UNC network paths
(\\\\server\\share\\...) are not mangled by os.path.realpath() on Windows.
"""

import os
import sys
from pathlib import Path


def doc_dir(document):
    """Return the directory of the saved FCStd file, or None if unsaved."""
    fname = getattr(document, "FileName", "")
    if fname:
        return Path(fname).parent
    return None


def _win_resolve_drive(path_str):
    """On Windows, if *path_str* starts with a mapped drive letter (e.g. Y:\\),
    replace the drive with the underlying UNC share (e.g. \\\\server\\share).
    Returns the path unchanged if it is already UNC, relative, or the drive
    is not a network mapping."""
    try:
        import ctypes
        import ctypes.wintypes
        p = Path(path_str)
        drive = p.drive  # e.g. "Y:" or "\\\\server\\share" or ""
        if len(drive) == 2 and drive[1] == ":":
            buf = ctypes.create_unicode_buffer(1024)
            size = ctypes.wintypes.DWORD(1024)
            ret = ctypes.windll.mpr.WNetGetConnectionW(drive, buf, ctypes.byref(size))
            if ret == 0:
                # Replace drive letter with UNC share, preserve rest of path.
                return buf.value + str(p)[len(drive):]
    except Exception:
        pass
    return path_str


def to_relative(path, base_dir):
    """Convert *path* to a string relative to *base_dir* if possible.

    On Windows, mapped drive letters (Y:\\...) and UNC paths
    (\\\\server\\share\\...) that refer to the same network share are
    treated as equivalent by first resolving drive letters to their UNC
    target via WNetGetConnectionW, then comparing case-insensitively.
    Original casing of the relative portion is preserved in the result.

    Returns the original *path* unchanged if the two paths are on
    genuinely different volumes.
    """
    if not path or not base_dir:
        return path
    if sys.platform == "win32":
        try:
            # Resolve both sides to UNC and lowercase for comparison.
            norm_path = os.path.normcase(_win_resolve_drive(str(path)))
            norm_base = os.path.normcase(_win_resolve_drive(str(base_dir)))
            rel = os.path.relpath(norm_path, norm_base)
            if os.path.isabs(rel):
                return path  # genuinely different volume
            # rel has the correct structure (.. counts + component count) but
            # is lowercased.  Reconstruct using the original path's components.
            rel_parts = Path(rel).parts
            orig_parts = Path(path).parts
            n_up = sum(1 for p in rel_parts if p == "..")
            n_keep = len(rel_parts) - n_up
            result_parts = [".."] * n_up + list(orig_parts[-n_keep:]) if n_keep else [".."] * n_up
            return os.path.join(*result_parts) if result_parts else "."
        except (ValueError, OSError):
            pass
        return path
    else:
        try:
            return str(Path(path).relative_to(base_dir))
        except ValueError:
            return path


def safe_resolve(path):
    """Return an absolute path string without calling resolve() so that UNC
    network paths (\\\\server\\share\\...) are not mangled.  resolve() is
    used only when the path already exists on disk (guarantees correctness
    for symlinks too); otherwise we fall back to pure string normalisation."""
    p = Path(path).expanduser()
    try:
        if p.exists():
            return str(p.resolve())
    except (OSError, ValueError):
        pass
    # Fallback: collapse . / .. without filesystem access.
    if not p.is_absolute():
        p = Path.cwd() / p
    parts = []
    for part in p.parts:
        if part == "..":
            if parts and parts[-1] not in ("\\", "/"):
                parts.pop()
        elif part != ".":
            parts.append(part)
    return str(Path(*parts)) if parts else str(p)


def to_absolute(path, base_dir):
    """Resolve a possibly-relative *path* against *base_dir*.
    Already-absolute paths (including UNC paths) are returned unchanged."""
    if not path or not base_dir:
        return path
    p = Path(path)
    if p.is_absolute():
        return path
    # Join and normalise without calling resolve() so UNC base_dirs survive.
    joined = Path(base_dir) / p
    try:
        # Use resolve() only when the path actually exists on disk — that way
        # real symlinks are followed but UNC paths that exist work fine too.
        if joined.exists():
            return str(joined.resolve())
    except (OSError, ValueError):
        pass
    # Fallback: collapse . and .. manually without filesystem access.
    parts = []
    for part in joined.parts:
        if part == "..":
            if parts and parts[-1] not in ("\\", "/"):
                parts.pop()
        elif part != ".":
            parts.append(part)
    return str(Path(*parts)) if parts else str(joined)
