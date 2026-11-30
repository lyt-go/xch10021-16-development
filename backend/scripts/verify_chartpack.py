#!/usr/bin/env python3
"""航次作业图包离线核验脚本（仅标准库，可在断网电脑上独立运行）。

用法::

    python3 verify_chartpack.py <图包目录或 .zip 路径>

输出核验结论：实际领用版次、允许作业范围、受限地段、缺图海区及全部
不一致问题。退出码 0 表示核验通过，1 表示不通过，2 表示参数或读取错误。
"""
from __future__ import annotations

import hashlib
import json
import sys
import zipfile
from pathlib import Path
from typing import Any

COMPONENT_KINDS = ("边界图层", "图例", "潮位基准", "坐标参考")
MANIFEST_NAME = "manifest.json"
RECEIPT_NAME = "receipt.json"
AUTHORIZATION_NAME = "authorization.json"
HASH_PLACEHOLDER = "<PACKAGE_SHA256>"


def canonical_json(data: Any) -> bytes:
    return json.dumps(
        data, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def point_in_polygon(point: list[float], polygon: list[list[float]]) -> bool:
    px, py = float(point[0]), float(point[1])
    ring = [(float(x), float(y)) for x, y in polygon]
    inside = False
    for i, (ax, ay) in enumerate(ring):
        bx, by = ring[(i + 1) % len(ring)]
        cross = (bx - ax) * (py - ay) - (by - ay) * (px - ax)
        if cross == 0 and min(ax, bx) <= px <= max(ax, bx) and min(ay, by) <= py <= max(ay, by):
            return True
        if (ay > py) != (by > py):
            intersect_x = ax + (py - ay) * (bx - ax) / (by - ay)
            if intersect_x > px:
                inside = not inside
    return inside


def polygon_contains(outer: list[list[float]], inner: list[list[float]]) -> bool:
    return all(point_in_polygon(pt, outer) for pt in inner)


class Reader:
    def __init__(self, source: Path):
        self.source = source
        self.is_zip = source.is_file() and source.suffix.lower() == ".zip"
        self._zip: zipfile.ZipFile | None = None
        self._prefix = ""

    def __enter__(self) -> "Reader":
        if self.is_zip:
            self._zip = zipfile.ZipFile(self.source)
            names = self._zip.namelist()
            if names:
                self._prefix = names[0].split("/")[0]
        elif not self.source.is_dir():
            raise FileNotFoundError(f"图包路径不存在：{self.source}")
        return self

    def __exit__(self, *exc: object) -> None:
        if self._zip is not None:
            self._zip.close()

    def _path(self, rel: str) -> str:
        return f"{self._prefix}/{rel}" if self.is_zip and self._prefix else rel

    def exists(self, rel: str) -> bool:
        if self.is_zip:
            assert self._zip is not None
            return self._path(rel) in self._zip.namelist()
        return (self.source / rel).exists()

    def read_text(self, rel: str) -> str:
        if self.is_zip:
            assert self._zip is not None
            return self._zip.read(self._path(rel)).decode("utf-8")
        return (self.source / rel).read_text(encoding="utf-8")

    def read_json(self, rel: str) -> dict[str, Any]:
        return json.loads(self.read_text(rel))

    def iter_files(self) -> list[str]:
        if self.is_zip:
            assert self._zip is not None
            names = self._zip.namelist()
            return [n[len(self._prefix) + 1:] for n in names
                    if not n.endswith("/") and n.startswith(self._prefix + "/")]
        return [p.relative_to(self.source).as_posix()
                for p in self.source.rglob("*") if p.is_file()]

    def package_hash(self) -> str:
        parts: list[str] = []
        for rel in sorted(self.iter_files()):
            if rel == MANIFEST_NAME:
                data = self.read_json(rel)
                data["package_sha256"] = HASH_PLACEHOLDER
                digest = sha256_bytes(canonical_json(data))
            else:
                digest = sha256_text(self.read_text(rel))
            parts.append(f"{rel}:{digest}")
        return sha256_text("\n".join(parts))


def verify(source: Path) -> tuple[bool, dict[str, Any]]:
    issues: list[dict[str, str]] = []
    with Reader(source) as reader:
        if not reader.exists(MANIFEST_NAME):
            return False, {"issues": [
                {"code": "MANIFEST_MISSING", "message": "缺少 manifest.json"}]}
        manifest = reader.read_json(MANIFEST_NAME)

        if manifest.get("package_sha256") and not reader.is_zip:
            if reader.package_hash() != manifest["package_sha256"]:
                issues.append({"code": "PACKAGE_HASH_MISMATCH",
                               "message": "整包哈希不一致，图包可能被改动"})

        area_versions: dict[str, str] = {}
        allowed_scopes: dict[str, Any] = {}
        restricted: list[dict[str, str]] = []

        for item in manifest.get("included", []):
            area = item["sea_area"]
            area_versions[area] = item["version"]
            allowed_scopes[area] = item["boundary_polygon"]
            for kind in COMPONENT_KINDS:
                rel = item.get("component_files", {}).get(kind)
                expected = item.get("component_sha256", {}).get(kind)
                if not rel or not expected:
                    issues.append({"code": "COMPONENT_NOT_DECLARED",
                                   "message": f"{area} 缺少 {kind} 的清单登记"})
                    continue
                if not reader.exists(rel):
                    issues.append({"code": "COMPONENT_FILE_MISSING",
                                   "message": f"{area} 的 {kind} 文件缺失"})
                    continue
                if sha256_text(reader.read_text(rel)) != expected:
                    issues.append({"code": "COMPONENT_HASH_MISMATCH",
                                   "message": f"{area} 的 {kind} 哈希与清单不一致"})
            if set(item.get("component_sha256", {})) != set(COMPONENT_KINDS):
                issues.append({"code": "INCOMPLETE_BUNDLE",
                               "message": f"{area} 未集齐四类配套图件"})

        auth = manifest.get("authorization", {})
        task_by_area = {t["sea_area"]: t for t in auth.get("tasks", [])}
        for item in manifest.get("included", []):
            area = item["sea_area"]
            task = task_by_area.get(area)
            if task is None:
                issues.append({"code": "AREA_NOT_AUTHORIZED",
                               "message": f"{area} 不在航次授权任务中"})
                continue
            if not polygon_contains(
                task["authorized_polygon"], item["boundary_polygon"]
            ):
                issues.append({"code": "OUT_OF_AUTH_SCOPE",
                               "message": f"{area} 范围线超出航次授权边界，禁止作业"})
            if item.get("restricted") and task.get("restriction"):
                restricted.append(
                    {"sea_area": area, "restriction": task["restriction"]})

        if not reader.exists(RECEIPT_NAME):
            issues.append({"code": "RECEIPT_MISSING",
                           "message": "缺少领用回执，无法定位领用记录"})
        else:
            receipt = reader.read_json(RECEIPT_NAME)
            if receipt.get("package_id") != manifest.get("package_id"):
                issues.append({"code": "RECEIPT_PACKAGE_MISMATCH",
                               "message": "回执指向的图包编号与清单不一致"})
            if receipt.get("voyage_id") != manifest.get("voyage_id"):
                issues.append({"code": "RECEIPT_VOYAGE_MISMATCH",
                               "message": "回执关联航次与图包航次不一致"})
            declared = {i["sea_area"]: i["version"]
                        for i in manifest.get("included", [])}
            for area, version in receipt.get("area_versions", {}).items():
                if declared.get(area) != version:
                    issues.append({"code": "RECEIPT_VERSION_MISMATCH",
                                   "message": f"回执登记的 {area} 版次与图包不一致"})

        if reader.exists(AUTHORIZATION_NAME):
            if canonical_json(reader.read_json(AUTHORIZATION_NAME)) != canonical_json(auth):
                issues.append({"code": "AUTH_COPY_MISMATCH",
                               "message": "授权副本与清单内授权不一致"})

    report = {
        "package_id": manifest.get("package_id"),
        "voyage_no": manifest.get("voyage_no"),
        "verdict": "通过" if not issues else "不通过",
        "area_versions": area_versions,
        "allowed_scopes": allowed_scopes,
        "restricted_areas": restricted,
        "missing_areas": manifest.get("missing_areas", []),
        "issues": issues,
    }
    return not issues, report


def main() -> int:
    if len(sys.argv) != 2:
        print("用法：python3 verify_chartpack.py <图包目录或 .zip 路径>", file=sys.stderr)
        return 2
    try:
        ok, report = verify(Path(sys.argv[1]))
    except (FileNotFoundError, KeyError, ValueError, json.JSONDecodeError) as exc:
        print(f"图包读取失败：{exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
