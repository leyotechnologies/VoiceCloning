"""Per-user %LOCALAPPDATA%\\VOXORA path management isolated from installation binaries."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import stat
from typing import Dict, Optional, Union

ENV_DESKTOP_DATA_DIR = "VOXORA_DATA_DIR"


def _is_reparse_or_symlink(path: Path) -> bool:
    """Detect POSIX/Windows symlinks as well as Windows NTFS junctions and reparse points."""
    if path.is_symlink():
        return True
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    reparse_attr = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    if reparse_attr and (getattr(st, "st_file_attributes", 0) & reparse_attr):
        return True
    if getattr(st, "st_reparse_tag", 0) != 0:
        return True
    return False


def _assert_not_symlink_chain(path: Path) -> None:
    """Reject symlinks, NTFS junctions, and reparse points on target and ancestor components."""
    abs_path = Path(os.path.abspath(os.fspath(path)))
    for candidate in (abs_path, *abs_path.parents):
        if _is_reparse_or_symlink(candidate):
            raise RuntimeError(
                f"Symlink/reparse-point directories are not permitted in VOXORA desktop path chain: {candidate}"
            )


@dataclass(frozen=True)
class DesktopPaths:
    """Separated writable per-user directories under %LOCALAPPDATA%\\VOXORA."""

    base_dir: Path
    raw_base_dir: Path
    config_dir: Path
    logs_dir: Path
    outputs_dir: Path
    storage_dir: Path
    cache_dir: Path
    hf_cache_dir: Path
    models_dir: Path

    def ensure_dirs(self) -> "DesktopPaths":
        _assert_not_symlink_chain(self.raw_base_dir)
        for folder in (
            self.base_dir,
            self.config_dir,
            self.logs_dir,
            self.outputs_dir,
            self.storage_dir,
            self.cache_dir,
            self.hf_cache_dir,
            self.models_dir,
        ):
            _assert_not_symlink_chain(folder)
            folder.mkdir(parents=True, exist_ok=True)
            resolved = folder.resolve(strict=False)
            if folder != self.base_dir and resolved != self.base_dir and self.base_dir not in resolved.parents:
                raise RuntimeError(f"Desktop data directory escapes approved root: {folder}")
        return self

    def free_disk_gb(self) -> Optional[float]:
        try:
            target = self.base_dir if self.base_dir.exists() else self.base_dir.parent
            usage = shutil.disk_usage(target)
            return round(usage.free / (1024**3), 2)
        except OSError:
            return None

    def is_isolated_from(self, install_dir: Union[str, Path]) -> bool:
        resolved_install = Path(install_dir).resolve(strict=False)
        for folder in (
            self.base_dir,
            self.config_dir,
            self.logs_dir,
            self.outputs_dir,
            self.storage_dir,
            self.cache_dir,
            self.models_dir,
        ):
            resolved = folder.resolve(strict=False)
            if resolved == resolved_install or resolved_install in resolved.parents:
                return False
        return True

    def to_dict(self) -> Dict[str, str]:
        return {
            "base_dir": str(self.base_dir),
            "config_dir": str(self.config_dir),
            "logs_dir": str(self.logs_dir),
            "outputs_dir": str(self.outputs_dir),
            "storage_dir": str(self.storage_dir),
            "cache_dir": str(self.cache_dir),
            "hf_cache_dir": str(self.hf_cache_dir),
            "models_dir": str(self.models_dir),
        }


def resolve_desktop_paths(base_dir: Optional[Union[str, Path]] = None) -> DesktopPaths:
    """Resolve isolated per-user desktop application data directories."""
    if base_dir is not None:
        raw_root = Path(os.path.abspath(os.fspath(base_dir)))
    else:
        env_dir = os.getenv(ENV_DESKTOP_DATA_DIR, "").strip()
        if env_dir:
            raw_root = Path(os.path.abspath(env_dir))
        elif os.name == "nt":
            local_app = os.getenv("LOCALAPPDATA", "").strip()
            raw_root = (Path(local_app) if local_app else (Path.home() / "AppData" / "Local")) / "VOXORA"
        else:
            xdg = os.getenv("XDG_DATA_HOME", "").strip()
            raw_root = (Path(xdg) if xdg else (Path.home() / ".local" / "share")) / "voxora"

    _assert_not_symlink_chain(raw_root)
    resolved_root = raw_root.resolve(strict=False)
    cache_dir = resolved_root / "cache"
    return DesktopPaths(
        base_dir=resolved_root,
        raw_base_dir=raw_root,
        config_dir=resolved_root / "config",
        logs_dir=resolved_root / "logs",
        outputs_dir=resolved_root / "outputs",
        storage_dir=resolved_root / "storage",
        cache_dir=cache_dir,
        hf_cache_dir=cache_dir / "hf_cache",
        models_dir=resolved_root / "models",
    )
