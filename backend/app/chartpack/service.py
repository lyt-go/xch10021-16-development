"""航次作业图包领域服务。

关键不变量：
1. 一个发布版次必须同时齐备边界图层、图例、潮位基准、坐标参考四类组件；
2. 一个图包内每个海区只允许绑定一个已发布版次，组件哈希全部随清单固化，
   从结构上杜绝「新边界配旧图例」；
3. 图包海域范围线必须整体落在当趟航次的授权边界内；
4. 回执同时记录航次授权与实际下载版次，并可反查到具体图包。
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import shutil
from typing import Any

from app.chartpack.geometry import centroid, polygon_contains
from app.chartpack.hashing import sha256_text
from app.chartpack.models import (
    COMPONENT_KINDS,
    MISSING_REASONS,
    ChartPublication,
    Component,
    IncludedChart,
    MissingArea,
    PackageManifest,
    PackageReceipt,
    VoyageAuthorization,
    VoyageTask,
)
from app.chartpack.store import ChartPackStore


class ChartPackError(ValueError):
    """业务规则冲突，路由层转成可读的失败结果。"""


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def utc_compact() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")


class ChartPackService:
    def __init__(self, store: ChartPackStore | None = None):
        self.store = store or ChartPackStore()

    # ---------- 发布版次 ----------
    def publish_chart(
        self,
        *,
        sea_area: str,
        version: str,
        boundary_polygon: list[list[float]],
        crs: str,
        tidal_datum: str,
        components: dict[str, str],
        published_by: str,
        change_note: str = "",
    ) -> ChartPublication:
        """发布一版图件。组件入参为 {组件类型: 文件内容}，哈希在此固化。"""
        sea_area = sea_area.strip()
        version = version.strip()
        if not sea_area or not version or not crs or not tidal_datum:
            raise ChartPackError("海域、版次号、坐标参考与潮位基准均不能为空")
        if not boundary_polygon or len(boundary_polygon) < 3:
            raise ChartPackError("范围线至少需要三个顶点")
        missing_kinds = [k for k in COMPONENT_KINDS if not (components.get(k) or "").strip()]
        if missing_kinds:
            raise ChartPackError(
                f"整版发布缺少配套图件：{'、'.join(missing_kinds)}")
        if self.store.find_version(sea_area, version) is not None:
            raise ChartPackError(f"{sea_area} 版次 {version} 已存在，不能重复发布")

        previous = self.store.latest_published(sea_area)
        built_components: dict[str, Component] = {}
        for kind in COMPONENT_KINDS:
            content = components[kind]
            built_components[kind] = Component(
                kind=kind,
                filename=f"{kind}.txt",
                content=content,
                sha256=sha256_text(content),
            )

        publication = ChartPublication(
            id=self.store.next_publication_id(),
            sea_area=sea_area,
            version=version,
            status="已发布",
            published_at=utc_now(),
            published_by=published_by,
            supersedes_version=previous.version if previous else None,
            change_note=change_note,
            boundary_polygon=[[float(x), float(y)] for x, y in boundary_polygon],
            crs=crs,
            tidal_datum=tidal_datum,
            components=built_components,
        )
        self.store.save_publication(publication)
        return publication

    def withdraw_chart(
        self, publication_id: int, reason: str
    ) -> ChartPublication:
        """撤回已发布版次；已下载图包不会被改写，出航清单据此提示。"""
        publication = self.store.get_publication(publication_id)
        if publication is None:
            raise ChartPackError(f"版次 {publication_id} 不存在")
        if publication.status == "已撤回":
            raise ChartPackError("该版次已经是撤回状态")
        publication.status = "已撤回"
        publication.withdrawn_at = utc_now()
        publication.withdraw_reason = reason or "制图部门撤回"
        self.store.update_publication(publication)
        return publication

    # ---------- 航次授权 ----------
    def confirm_authorization(
        self,
        *,
        voyage_id: int,
        voyage_no: str,
        tasks: list[dict[str, Any]],
    ) -> VoyageAuthorization:
        if not tasks:
            raise ChartPackError("至少需要一个任务海区才能确认边界授权")
        built_tasks: list[VoyageTask] = []
        seen: set[str] = set()
        for task in tasks:
            area = (task.get("sea_area") or "").strip()
            polygon = task.get("authorized_polygon")
            if not area:
                raise ChartPackError("任务海区名称不能为空")
            if area in seen:
                raise ChartPackError(f"任务海区 {area} 重复登记")
            if not polygon or len(polygon) < 3:
                raise ChartPackError(f"海区 {area} 的授权范围线至少需要三个顶点")
            seen.add(area)
            built_tasks.append(VoyageTask(
                sea_area=area,
                authorized_polygon=[[float(x), float(y)] for x, y in polygon],
                restriction=(task.get("restriction") or "").strip(),
            ))
        auth = VoyageAuthorization(
            voyage_id=voyage_id,
            voyage_no=voyage_no,
            confirmed_at=utc_now(),
            tasks=built_tasks,
        )
        self.store.save_authorization(auth)
        return auth

    # ---------- 打包 ----------
    def build_package(
        self,
        *,
        voyage_id: int,
        requested_by: str,
        output_root: str | Path,
        target_versions: dict[str, str] | None = None,
    ) -> tuple[PackageManifest, PackageReceipt, Path]:
        """为航次生成单版次作业图包，返回清单、回执与落盘目录。"""
        auth = self.store.get_authorization(voyage_id)
        if auth is None:
            raise ChartPackError(
                f"航次 {voyage_id} 尚未确认边界授权，不能领取作业图包")

        target_versions = target_versions or {}
        included: list[IncludedChart] = []
        missing: list[MissingArea] = []

        for task in auth.tasks:
            publication: ChartPublication | None
            if task.sea_area in target_versions:
                wanted = target_versions[task.sea_area]
                publication = self.store.find_version(task.sea_area, wanted)
                if publication is None:
                    raise ChartPackError(
                        f"海区 {task.sea_area} 不存在版次 {wanted}")
            else:
                publication = self.store.latest_published(task.sea_area)

            if publication is None:
                missing.append(MissingArea(
                    sea_area=task.sea_area,
                    reason_code="NO_PUBLICATION",
                    reason=MISSING_REASONS["NO_PUBLICATION"],
                ))
                continue

            # 显式指定版次时严格按指定版次判定；未指定时从新到旧
            # 挑选第一个满足「已发布 + 四件套齐备 + 不越授权边界」的版次。
            candidates = (
                [publication]
                if task.sea_area in target_versions
                else [
                    p for p in reversed(self.store.list_publications(task.sea_area))
                    if p.status == "已发布"
                ]
            )
            chosen: ChartPublication | None = None
            rejection: MissingArea | None = None
            for candidate in candidates:
                verdict = self._evaluate_candidate(task, candidate)
                if verdict is None:
                    chosen = candidate
                    break
                rejection = verdict
            if chosen is None:
                assert rejection is not None
                missing.append(rejection)
                continue
            publication = chosen
            included.append(self._build_included_chart(task, publication))

        if not included:
            raise ChartPackError(
                "没有任何海区满足整版发布与授权范围要求，图包未生成")

        manifest = PackageManifest(
            package_id="",
            voyage_id=voyage_id,
            voyage_no=auth.voyage_no,
            built_at=utc_now(),
            built_by=requested_by,
            schema_version=1,
            included=included,
            missing_areas=missing,
            authorization=auth,
        )
        # 先落盘计算整包哈希，再回填 package_id 与 package_sha256。
        package_dir = self._write_package(manifest, output_root)
        return self._finalize_package(manifest, requested_by, package_dir)

    def _evaluate_candidate(
        self, task: VoyageTask, publication: ChartPublication
    ) -> MissingArea | None:
        """返回 None 表示版次可纳入；否则返回带原因的缺图记录。"""
        if publication.status != "已发布":
            return MissingArea(
                sea_area=task.sea_area,
                reason_code="WITHDRAWN",
                reason=MISSING_REASONS["WITHDRAWN"],
            )
        if not all(kind in publication.components for kind in COMPONENT_KINDS):
            return MissingArea(
                sea_area=task.sea_area,
                reason_code="INCOMPLETE_PUBLICATION",
                reason=MISSING_REASONS["INCOMPLETE_PUBLICATION"],
            )
        # 范围线不得超出已确认航次任务的授权边界。
        if not polygon_contains(
            task.authorized_polygon, publication.boundary_polygon
        ):
            return MissingArea(
                sea_area=task.sea_area,
                reason_code="OUT_OF_SCOPE",
                reason=MISSING_REASONS["OUT_OF_SCOPE"],
            )
        return None

    def _build_included_chart(
        self, task: VoyageTask, publication: ChartPublication
    ) -> IncludedChart:
        return IncludedChart(
            sea_area=task.sea_area,
            publication_id=publication.id,
            version=publication.version,
            boundary_polygon=publication.boundary_polygon,
            crs=publication.crs,
            tidal_datum=publication.tidal_datum,
            component_files={
                kind: f"charts/{task.sea_area}/{kind}.txt"
                for kind in COMPONENT_KINDS
            },
            component_sha256={
                kind: publication.components[kind].sha256
                for kind in COMPONENT_KINDS
            },
            restricted=bool(task.restriction),
            restriction=task.restriction,
        )

    def _write_package(
        self, manifest: PackageManifest, output_root: str | Path
    ) -> Path:
        """每次打包使用独立临时目录，避免遗留文件污染整包哈希。"""
        import tempfile

        root = Path(output_root) / f"voyage-{manifest.voyage_id}"
        root.mkdir(parents=True, exist_ok=True)
        package_dir = Path(tempfile.mkdtemp(prefix="_pending-", dir=root))
        charts_dir = package_dir / "charts"
        charts_dir.mkdir(parents=True, exist_ok=True)
        for item in manifest.included:
            publication = self.store.get_publication(item.publication_id)
            assert publication is not None
            area_dir = charts_dir / item.sea_area
            area_dir.mkdir(parents=True, exist_ok=True)
            for kind in COMPONENT_KINDS:
                (area_dir / f"{kind}.txt").write_text(
                    publication.components[kind].content, encoding="utf-8")
        return package_dir

    def _finalize_package(
        self,
        manifest: PackageManifest,
        requested_by: str,
        package_dir: Path,
    ) -> tuple[PackageManifest, PackageReceipt, Path]:
        from app.chartpack.bundle import (
            package_hash,
            write_manifest,
            write_receipt,
        )

        # 第一遍：确定包编号（不含回执的哈希前缀）。
        write_manifest(package_dir, manifest)
        first_digest = package_hash(package_dir)
        manifest.package_id = (
            f"PKG-V{manifest.voyage_id}-{first_digest[:12].upper()}")

        final_dir = package_dir.parent / manifest.package_id
        if final_dir.exists():
            # 相同内容重复下载：复用已存在包，但仍出具新的领用回执。
            shutil.rmtree(package_dir)
        else:
            package_dir.rename(final_dir)

        receipt_id = (
            f"RCP-{manifest.voyage_id}-{utc_compact()}-"
            f"{first_digest[:6].upper()}")
        suffix = 1
        while self.store.get_receipt(receipt_id) is not None:
            suffix += 1
            receipt_id = (
                f"RCP-{manifest.voyage_id}-{utc_compact()}-"
                f"{first_digest[:6].upper()}-{suffix}")
        receipt = PackageReceipt(
            receipt_id=receipt_id,
            package_id=manifest.package_id,
            voyage_id=manifest.voyage_id,
            voyage_no=manifest.voyage_no,
            requested_by=requested_by,
            downloaded_at=utc_now(),
            area_versions={item.sea_area: item.version for item in manifest.included},
            status="有效",
        )
        write_receipt(final_dir, receipt)

        # 第二遍：回执纳入整包哈希。先写占位符再计算，保证打包端与
        # 离线核验端对清单做哈希时的输入完全一致。
        from app.chartpack.bundle import HASH_PLACEHOLDER

        manifest.package_sha256 = HASH_PLACEHOLDER
        write_manifest(final_dir, manifest)
        digest = package_hash(final_dir)
        manifest.package_sha256 = digest
        write_manifest(final_dir, manifest)

        self.store.save_manifest(manifest)
        self.store.save_receipt(receipt)
        return manifest, receipt, final_dir

    def reissue_for_latest(
        self, *, voyage_id: int, requested_by: str, output_root: str | Path
    ) -> tuple[PackageManifest, PackageReceipt, Path]:
        """按当前最新已发布版次重新打包，旧回执标记为已补发。"""
        manifest, receipt, package_dir = self.build_package(
            voyage_id=voyage_id,
            requested_by=requested_by,
            output_root=output_root,
        )
        # 同航次此前的全部回执（含已撤回的）都由新回执替代，
        # 出航清单据此保留完整的补发/撤回影响链。
        for old in self.store.list_receipts(voyage_id):
            if old.receipt_id == receipt.receipt_id:
                continue
            old.status = "已补发"
            old.superseded_by = receipt.receipt_id
            old.note = f"新图包 {manifest.package_id} 已替代本回执对应图包"
            self.store.update_receipt(old)
        return manifest, receipt, package_dir

    def mark_withdrawn_receipts(self, publication: ChartPublication) -> list[PackageReceipt]:
        """版次撤回后，把仍引用该版次的有效回执标记为已撤回。"""
        affected: list[PackageReceipt] = []
        for receipt in self.store.list_receipts():
            if receipt.status != "有效":
                continue
            manifest = self.store.get_manifest(receipt.package_id)
            if manifest is None:
                continue
            if any(
                item.publication_id == publication.id
                for item in manifest.included
            ):
                receipt.status = "已撤回"
                receipt.note = (
                    f"含已撤回版次 {publication.sea_area} {publication.version}，"
                    "须等待补发图包")
                self.store.update_receipt(receipt)
                affected.append(receipt)
        return affected

    def withdraw_chart_and_mark(
        self, publication_id: int, reason: str
    ) -> tuple[ChartPublication, list[PackageReceipt]]:
        publication = self.withdraw_chart(publication_id, reason)
        return publication, self.mark_withdrawn_receipts(publication)

    # ---------- 出航清单 ----------
    def departure_checklist(self, voyage_id: int) -> dict[str, Any]:
        auth = self.store.get_authorization(voyage_id)
        if auth is None:
            raise ChartPackError(f"航次 {voyage_id} 尚无边界授权")
        manifests = self.store.list_manifests(voyage_id)
        receipts = self.store.list_receipts(voyage_id)
        latest_manifest = manifests[-1] if manifests else None

        area_lines: list[dict[str, Any]] = []
        for task in auth.tasks:
            line: dict[str, Any] = {
                "sea_area": task.sea_area,
                "restriction": task.restriction,
                "restricted": bool(task.restriction),
                "authorized_polygon": task.authorized_polygon,
                "downloaded_version": None,
                "publication_id": None,
                "current_status": "缺图",
                "receipt_status": None,
                "change_flag": "无变化",
                "missing_reason": None,
            }
            if latest_manifest is not None:
                included = next(
                    (i for i in latest_manifest.included
                     if i.sea_area == task.sea_area),
                    None,
                )
                missing = next(
                    (m for m in latest_manifest.missing_areas
                     if m.sea_area == task.sea_area),
                    None,
                )
                if included is not None:
                    line["downloaded_version"] = included.version
                    line["publication_id"] = included.publication_id
                    publication = self.store.get_publication(included.publication_id)
                    line["current_status"] = (
                        publication.status if publication else "版次缺失")
                    if publication is not None and publication.status == "已撤回":
                        # 包内版次已被撤回，即使已有补发新版也必须先提示撤回。
                        line["change_flag"] = "已撤回-需补发"
                    else:
                        latest = self.store.latest_published(task.sea_area)
                        if latest is not None and latest.id != included.publication_id:
                            line["change_flag"] = "有新版-需补发"
                        else:
                            line["change_flag"] = "与现行版次一致"
                elif missing is not None:
                    line["missing_reason"] = missing.reason
                    line["change_flag"] = "缺图-不得作业"

            # 该地段是否落在限制区域内（以授权范围中心判定，结论可离线复算）。
            if task.restriction:
                center = centroid(task.authorized_polygon)
                line["restriction_center"] = [round(center[0], 6), round(center[1], 6)]
            area_lines.append(line)

        receipt_lines = []
        for receipt in receipts:
            receipt_lines.append({
                "receipt_id": receipt.receipt_id,
                "package_id": receipt.package_id,
                "downloaded_at": receipt.downloaded_at,
                "status": receipt.status,
                "area_versions": receipt.area_versions,
                "superseded_by": receipt.superseded_by,
                "note": receipt.note,
            })

        return {
            "voyage_id": voyage_id,
            "voyage_no": auth.voyage_no,
            "confirmed_at": auth.confirmed_at,
            "areas": area_lines,
            "receipts": receipt_lines,
            "latest_package_id": latest_manifest.package_id if latest_manifest else None,
            "restricted_areas": [
                {"sea_area": t.sea_area, "restriction": t.restriction}
                for t in auth.tasks if t.restriction
            ],
        }
