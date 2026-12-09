from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent

DEFAULTS: dict[str, Any] = {
    "case": {"name": "", "court": "", "bank_name": "", "case_number": ""},
    "paths": {"input": "input", "output": "output", "work": "work", "logs": "logs", "stamp_image": ""},
    "merge": {
        "enabled": True,
        "natural_sort": True,
        "separator_blank_page": False,
        "create_bookmarks": True,
        "file_extensions": [".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp"],
    },
    "cover_page": {"enabled": False, "show_document_index": True, "show_page_numbers_in_index": True},
    "ocr": {
        "enabled": True,
        "language": "eng",
        "mode": "skip_text",
        "jobs": 0,
        "deskew": False,
        "oversample_dpi": 300,
        "timeout_minutes": 60,
    },
    "compress": {
        "enabled": True,
        "target_size_mb": 19.6,
        "size_unit": "MB",
        # G4 (bilevel CCITT) encoding for eligible pages. Default FALSE: filing
        # mode never bilevel-thresholds pages unless a court profile explicitly
        # enables it. Thresholds were calibrated on SYNTHETIC pages only; real
        # scans may behave differently. Real scans show mid-gray noise, hologram
        # pen strokes and slightly tinted paper that the synthetic calibration
        # set does not reproduce, so treat real-scan eligibility as UNVERIFIED.
        "allow_bilevel_g4": False,
    },
    "pagination": {"enabled": False, "format": "{page}", "start_number": 1},
    "stamp": {"enabled": False, "image": "", "pages": "all"},
    "split": {
        "enabled": True,
        "mode": "both",
        "max_pages_per_file": 42,
        "max_size_mb": 19.6,
        "size_unit": "MB",
        "keep_bookmark_boundaries": False,
        "name_template": "{case}_Part{index:02d}.pdf",
    },
    "output": {
        "final_name_template": "{case}_Final.pdf",
        "write_report": True,
        "keep_intermediate_files": False,
        "open_output_folder": False,
    },
    "runtime": {"verbose": True, "abort_on_error": True},
}


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def _is_inside(path: Path, root: Path) -> bool:
    try:
        return os.path.commonpath([str(path), str(root)]) == str(root)
    except ValueError:
        return False


class Config:
    def __init__(self, data: dict[str, Any] | None = None, source: Path | None = None,
                 extras: dict[str, Any] | None = None):
        self.data = _deep_merge(DEFAULTS, data or {})
        self.source = source
        self.extras = dict(extras or {})

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Config":
        return cls(data)

    @classmethod
    def load(cls, path: str | Path | None = None) -> "Config":
        path = Path(path) if path is not None else PROJECT_ROOT / "config.json"
        if not path.is_file():
            return cls({}, source=path)
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
        extras = {key: value for key, value in raw.items() if str(key).startswith("_")}
        body = {key: value for key, value in raw.items() if not str(key).startswith("_")}
        return cls(body, source=path, extras=extras)

    def save(self, path: str | Path | None = None) -> Path:
        target = Path(path) if path else self.source or PROJECT_ROOT / "config.json"
        payload = dict(self.extras)
        payload.update({key: value for key, value in self.data.items() if not str(key).startswith("_")})
        target.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        return target

    def get(self, dotted: str, default: Any = None) -> Any:
        node: Any = self.data
        for part in dotted.split("."):
            if isinstance(node, dict) and part in node:
                node = node[part]
            else:
                return default
        return node

    def set(self, dotted: str, value: Any) -> None:
        parts = dotted.split(".")
        node = self.data
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = value

    def __getitem__(self, key: str) -> Any:
        return self.get(key)

    def update(self, other: dict[str, Any]) -> None:
        self.data = _deep_merge(self.data, other)

    def resolve(self, dotted: str) -> Path:
        raw = str(self.get(dotted, "") or "").strip().replace("\\", "/")
        if not raw:
            return PROJECT_ROOT
        path = Path(raw)
        if path.is_absolute():
            if _is_inside(path, PROJECT_ROOT) or not (path / "court_ocr").is_dir():
                return path
            return PROJECT_ROOT / path.name
        return PROJECT_ROOT / path

    @property
    def case_name(self) -> str:
        return str(self.get("case.name", "") or "").strip()

    def case_field(self, template: str) -> str:
        return str(template).format(
            case=self.case_name or "Case",
            court=str(self.get("case.court", "") or "Court"),
            bank=str(self.get("case.bank_name", "") or "Bank"),
            number=str(self.get("case.case_number", "") or "Case"),
        )

    def as_dict(self) -> dict[str, Any]:
        return copy.deepcopy(self.data)
