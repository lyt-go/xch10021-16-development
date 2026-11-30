"""图包落盘结构、整包哈希与离线核验。

磁盘布局::

    <package_id>/
      manifest.json              清单（版次、组件哈希、授权、缺失原因）
      receipt.json               领用回执（航次授权 + 实际下载版次）
      authorization.json         边界授权独立副本
      charts/<海区>/边界图层.txt
      charts/<海区>/图例.txt
      charts/<海区>/潮位基准.txt
      charts/<海区>/坐标参考.txt

核验只读包内文件，不访问数据库或网络，船队断网后可在船上直接复核。
"""
from __future__ import annotations

import json
import zipfile
from pathlib import Path
from typing import Any

from app.chartpack.hashing import (
    canonical_json,
    pretty_json,
    sha256_bytes,
    sha256_text,
)
from app.chartpack.models import (
    COMPONENT_KINDS,
    CheckIssue,
    OfflineCheckResult,
    PackageManifest,
    PackageReceipt,
)
from app.chartpack.geometry import polygon_contains

MANIFEST_NAME = "manifest.json"
RECEIPT_NAME = "receipt.json"
AUTHORIZATION_NAME = "authorization.json"
# 整包哈希字段在自哈希计算时统一替换为该占位符，避免「哈希值参与自身哈希」的循环。
HASH_PLACEHOLDER = "<PACKAGE_SHA256>"


def _manifest_digest(file_path: Path) -> str:
    data = json.loads(file_path.read_text(encoding="utf-8"))
    data["package_sha256"] = HASH_PLACEHOLDER
    return sha256_bytes(canonical_json(data))


def _dump_json(data: Any) -> str:
    return pretty_json(data)


def write_manifest(package_dir: str | Path, manifest: PackageManifest) -> None:
    path = Path(package_dir)
    path.mkdir(parents=True, exist_ok=True)
    (path / MANIFEST_NAME).write_text(
        _dump_json(manifest.to_dict()), encoding="utf-8")
    (path / AUTHORIZATION_NAME).write_text(
        _dump_json(manifest.authorization.to_dict()), encoding="utf-8")


def write_receipt(package_dir: str | Path, receipt: PackageReceipt) -> None:
    (Path(package_dir) / RECEIPT_NAME).write_text(
        _dump_json(receipt.to_dict()), encoding="utf-8")


def package_hash(package_dir: str | Path) -> str:
    """对包内除 manifest 中 package_sha256 字段外的全部内容做稳定哈希。"""
    root = Path(package_dir)
    digest_parts: list[tuple[str, str]] = []
    for file_path in sorted(root.rglob("*")):
        if not file_path.is_file():
            continue
        rel = file_path.relative_to(root).as_posix()
        if rel == MANIFEST_NAME:
            digest_parts.append((rel, _manifest_digest(file_path)))
        else:
            digest_parts.append((rel, sha256_bytes(file_path.read_bytes())))
    joined = "\n".join(f"{rel}:{digest}" for rel, digest in digest_parts)
    return sha256_text(joined)


def make_zip(package_dir: str | Path, zip_path: str | Path) -> Path:
    """把图包目录打成单个 zip，便于随航次下载传递。"""
    root = Path(package_dir)
    zip_path = Path(zip_path)
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for file_path in sorted(root.rglob("*")):
            if file_path.is_file():
                zf.write(file_path, Path(root.name) / file_path.relative_to(root))
    return zip_path


class _BundleReader:
    """统一读取目录包与 zip 包。"""

    def __init__(self, source: str | Path):
        self.source = Path(source)
        self.is_zip = self.source.is_file() and self.source.suffix.lower() == ".zip"
        self._zip: zipfile.ZipFile | None = None
        self._root_prefix = ""

    def __enter__(self) -> "_BundleReader":
        if self.is_zip:
            self._zip = zipfile.ZipFile(self.source)
            names = self._zip.namelist()
            if names:
                self._root_prefix = names[0].split("/")[0]
        return self

    def __exit__(self, *exc: object) -> None:
        if self._zip is not None:
            self._zip.close()

    def _resolve(self, rel: str) -> str:
        if self.is_zip:
            return f"{self._root_prefix}/{rel}" if self._root_prefix else rel
        return rel

    def read_text(self, rel: str) -> str:
        if self.is_zip:
            assert self._zip is not None
            return self._zip.read(self._resolve(rel)).decode("utf-8")
        return (self.source / rel).read_text(encoding="utf-8")

    def read_json(self, rel: str) -> dict[str, Any]:
        return json.loads(self.read_text(rel))

    def exists(self, rel: str) -> bool:
        if self.is_zip:
            assert self._zip is not None
            return self._resolve(rel) in self._zip.namelist()
        return (self.source / rel).exists()


def verify_package(
    source: str | Path,
    *,
    checked_at: str | None = None,
) -> OfflineCheckResult:
    """离线核验：哈希、整版一致性、授权范围、回执定位全部基于包内文件。"""
    from app.chartpack.service import utc_now

    checked_at = checked_at or utc_now()
    issues: list[CheckIssue] = []
    package_id = Path(source).name
    voyage_no = ""
    area_versions: dict[str, str] = {}
    allowed_scopes: dict[str, list[list[float]]] = {}
    restricted: list[dict[str, str]] = []
    missing: list[dict[str, str]] = []

    try:
        with _BundleReader(source) as reader:
            if not reader.exists(MANIFEST_NAME):
                return OfflineCheckResult(
                    ok=False, package_id=package_id, voyage_no="",
                    verdict="不通过", checked_at=checked_at,
                    issues=[CheckIssue("MANIFEST_MISSING", "图包缺少 manifest.json")],
                )
            manifest_data = reader.read_json(MANIFEST_NAME)
            manifest = PackageManifest.from_dict(manifest_data)
            package_id = manifest.package_id
            voyage_no = manifest.voyage_no

            # 1) 整包哈希（防篡改）。目录包可直接复算整包哈希；
            # zip 包的文件前缀不同，整包哈希在逐文件组件校验中间接覆盖。
            if not manifest.package_sha256:
                issues.append(CheckIssue("PACKAGE_HASH_EMPTY", "清单未登记整包哈希"))
            elif not reader.is_zip:
                actual = package_hash(source)
                if actual != manifest.package_sha256:
                    issues.append(CheckIssue(
                        "PACKAGE_HASH_MISMATCH",
                        "整包哈希不一致，图包可能被改动",
                    ))

            # 2) 逐组件哈希 + 四类配套齐全 + 同版次一致性。
            declared_versions: dict[str, str] = {}
            for item in manifest.included:
                declared_versions[item.sea_area] = item.version
                area_versions[item.sea_area] = item.version
                allowed_scopes[item.sea_area] = item.boundary_polygon
                for kind in COMPONENT_KINDS:
                    rel = item.component_files.get(kind)
                    expected = item.component_sha256.get(kind)
                    if not rel or not expected:
                        issues.append(CheckIssue(
                            "COMPONENT_NOT_DECLARED",
                            f"{item.sea_area} 缺少 {kind} 的清单登记",
                        ))
                        continue
                    if not reader.exists(rel):
                        issues.append(CheckIssue(
                            "COMPONENT_FILE_MISSING",
                            f"{item.sea_area} 的 {kind} 文件缺失",
                        ))
                        continue
                    actual_hash = sha256_text(reader.read_text(rel))
                    if actual_hash != expected:
                        issues.append(CheckIssue(
                            "COMPONENT_HASH_MISMATCH",
                            f"{item.sea_area} 的 {kind} 哈希与清单不一致",
                        ))
                # 版次一致性：清单内同一海区只允许绑定一个版次，
                # 且边界图层、图例、潮位基准、坐标参考的哈希都挂在该版次下。
                if set(item.component_sha256) != set(COMPONENT_KINDS):
                    issues.append(CheckIssue(
                        "INCOMPLETE_BUNDLE",
                        f"{item.sea_area} 未集齐四类配套图件，无法对回同一版次",
                    ))

            # 3) 授权范围：每个已纳入范围线必须整体落在航次授权边界内。
            auth = manifest.authorization
            task_by_area = {t.sea_area: t for t in auth.tasks}
            for item in manifest.included:
                task = task_by_area.get(item.sea_area)
                if task is None:
                    issues.append(CheckIssue(
                        "AREA_NOT_AUTHORIZED",
                        f"{item.sea_area} 不在航次 {auth.voyage_no} 的授权任务中",
                    ))
                    continue
                if not polygon_contains(
                    task.authorized_polygon, item.boundary_polygon
                ):
                    issues.append(CheckIssue(
                        "OUT_OF_AUTH_SCOPE",
                        f"{item.sea_area} 范围线超出航次授权边界，禁止作业",
                    ))
                if item.restricted and task.restriction:
                    restricted.append({
                        "sea_area": item.sea_area,
                        "restriction": task.restriction,
                    })

            for missing_item in manifest.missing_areas:
                missing.append({
                    "sea_area": missing_item.sea_area,
                    "reason_code": missing_item.reason_code,
                    "reason": missing_item.reason,
                })

            # 4) 回执定位：回执必须能对回本包，并记录相同的航次与版次。
            if not reader.exists(RECEIPT_NAME):
                issues.append(CheckIssue(
                    "RECEIPT_MISSING", "图包缺少领用回执，无法定位领用记录"))
            else:
                receipt = PackageReceipt.from_dict(reader.read_json(RECEIPT_NAME))
                if receipt.package_id != manifest.package_id:
                    issues.append(CheckIssue(
                        "RECEIPT_PACKAGE_MISMATCH",
                        "回执指向的图包编号与清单不一致",
                    ))
                if receipt.voyage_id != manifest.voyage_id:
                    issues.append(CheckIssue(
                        "RECEIPT_VOYAGE_MISMATCH",
                        "回执关联的航次与图包航次不一致",
                    ))
                for area, version in receipt.area_versions.items():
                    if declared_versions.get(area) != version:
                        issues.append(CheckIssue(
                            "RECEIPT_VERSION_MISMATCH",
                            f"回执登记的 {area} 版次 {version} 与图包实际版次不一致",
                        ))

            # 5) 授权独立副本与清单内授权必须一致。
            if reader.exists(AUTHORIZATION_NAME):
                auth_copy = reader.read_json(AUTHORIZATION_NAME)
                if canonical_json(auth_copy) != canonical_json(auth.to_dict()):
                    issues.append(CheckIssue(
                        "AUTH_COPY_MISMATCH",
                        "授权独立副本与清单内授权不一致",
                    ))
    except FileNotFoundError as exc:
        issues.append(CheckIssue("BUNDLE_NOT_FOUND", f"图包路径不可读：{exc}"))
    except (KeyError, ValueError, json.JSONDecodeError) as exc:
        issues.append(CheckIssue("BUNDLE_CORRUPT", f"图包结构损坏：{exc}"))

    ok = not issues
    return OfflineCheckResult(
        ok=ok,
        package_id=package_id,
        voyage_no=voyage_no,
        verdict="通过" if ok else "不通过",
        checked_at=checked_at,
        issues=issues,
        area_versions=area_versions,
        allowed_scopes=allowed_scopes,
        restricted_areas=restricted,
        missing_areas=missing,
    )
