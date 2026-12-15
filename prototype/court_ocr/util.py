from __future__ import annotations

import hashlib
import re
import unicodedata
from pathlib import Path
from typing import Iterable

DECIMAL_MB = 1_000_000
BINARY_MIB = 1024 * 1024
MB = DECIMAL_MB


def unit_bytes(size_unit: str = "MB") -> int:
    normalized = str(size_unit or "MB").strip()
    if normalized in ("MB", "MB_decimal"):
        return DECIMAL_MB
    if normalized == "MiB":
        return BINARY_MIB
    raise ValueError(f"Unsupported size_unit {size_unit!r}; use 'MB' (decimal) or 'MiB' (binary)")
_INVALID_WIN_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED_WIN_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def natural_key(text: str) -> list[tuple[int, int, str]]:
    parts = re.split(r"(\d+)", str(text))
    return [(1, int(part), "") if part.isdigit() else (0, 0, part.casefold()) for part in parts if part]


def sorted_naturally(items: Iterable[Path], use_natural: bool = True) -> list[Path]:
    key = (lambda path: natural_key(path.name)) if use_natural else (lambda path: path.name.casefold())
    return sorted(items, key=key)


def safe_filename(name: str, fallback: str = "output") -> str:
    name = unicodedata.normalize("NFKC", str(name or "")).strip()
    name = _INVALID_WIN_CHARS.sub("_", name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    if not name:
        return fallback
    if name.split(".")[0].upper() in _RESERVED_WIN_NAMES:
        name = "_" + name
    return name[:180]


def apply_template(template: str, **fields: object) -> str:
    class SafeFields(dict):
        def __missing__(self, key: str) -> str:
            return "{" + key + "}"

    return str(template).format_map(SafeFields(fields))


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()
