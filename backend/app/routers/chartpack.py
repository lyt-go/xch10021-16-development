"""航次作业图包接口：发布、授权、打包下载、离线核验、撤回补发与出航清单。"""
from __future__ import annotations

from pathlib import Path
import tempfile
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from app.chartpack import ChartPackError, ChartPackService, verify_package
from app.chartpack.bundle import make_zip
from app.chartpack.seed import (
    DONGTAN_V1_BOUNDARY,
    DONGTAN_V2_BOUNDARY,
    V1_META,
    V2_META,
    VOYAGE_ID,
    VOYAGE_NO,
    VOYAGE_TASKS,
    v1_components,
    v2_components,
)
from app.chartpack.service import ChartPackStore

router = APIRouter(prefix="/api/chart-pack", tags=["航次作业图包"])


def get_service() -> ChartPackService:
    return ChartPackService()


class PublishPayload(BaseModel):
    sea_area: str
    version: str
    boundary_polygon: list[list[float]]
    crs: str
    tidal_datum: str
    components: dict[str, str]
    published_by: str = "制图员"
    change_note: str = ""


class AuthorizationTaskPayload(BaseModel):
    sea_area: str
    authorized_polygon: list[list[float]]
    restriction: str = ""


class AuthorizationPayload(BaseModel):
    voyage_id: int
    voyage_no: str
    tasks: list[AuthorizationTaskPayload]


class BuildPayload(BaseModel):
    voyage_id: int
    requested_by: str = "导航员"
    target_versions: dict[str, str] | None = None


class WithdrawPayload(BaseModel):
    reason: str = "范围线更正，旧版停止使用"


def _error(exc: ChartPackError) -> HTTPException:
    return HTTPException(status_code=409, detail=str(exc))


@router.get("/publications")
def list_publications(sea_area: str | None = None) -> dict[str, Any]:
    service = get_service()
    items = service.store.list_publications(sea_area)
    return {"items": [p.to_dict() for p in items], "total": len(items)}


@router.post("/publications")
def publish(payload: PublishPayload) -> dict[str, Any]:
    try:
        publication = get_service().publish_chart(
            sea_area=payload.sea_area,
            version=payload.version,
            boundary_polygon=payload.boundary_polygon,
            crs=payload.crs,
            tidal_datum=payload.tidal_datum,
            components=payload.components,
            published_by=payload.published_by,
            change_note=payload.change_note,
        )
    except ChartPackError as exc:
        raise _error(exc)
    return {"ok": True, "message": f"{payload.sea_area} {payload.version} 已发布",
            "entry": publication.to_dict()}


@router.post("/publications/{publication_id}/withdraw")
def withdraw(publication_id: int, payload: WithdrawPayload) -> dict[str, Any]:
    try:
        publication, affected = get_service().withdraw_chart_and_mark(
            publication_id, payload.reason)
    except ChartPackError as exc:
        raise _error(exc)
    return {
        "ok": True,
        "message": f"{publication.sea_area} {publication.version} 已撤回",
        "entry": publication.to_dict(),
        "affected_receipts": [r.to_dict() for r in affected],
    }


@router.post("/authorizations")
def confirm_authorization(payload: AuthorizationPayload) -> dict[str, Any]:
    try:
        auth = get_service().confirm_authorization(
            voyage_id=payload.voyage_id,
            voyage_no=payload.voyage_no,
            tasks=[t.model_dump() for t in payload.tasks],
        )
    except ChartPackError as exc:
        raise _error(exc)
    return {"ok": True, "message": f"航次 {payload.voyage_no} 边界授权已确认",
            "entry": auth.to_dict()}


@router.get("/authorizations/{voyage_id}")
def get_authorization(voyage_id: int) -> dict[str, Any]:
    auth = get_service().store.get_authorization(voyage_id)
    if auth is None:
        raise HTTPException(status_code=404, detail="该航次尚无边界授权")
    return auth.to_dict()


def _package_root() -> Path:
    root = Path(tempfile.gettempdir()) / "chartpack_packages"
    root.mkdir(parents=True, exist_ok=True)
    return root


@router.post("/packages")
def build_package(payload: BuildPayload) -> dict[str, Any]:
    try:
        manifest, receipt, package_dir = get_service().build_package(
            voyage_id=payload.voyage_id,
            requested_by=payload.requested_by,
            output_root=_package_root(),
            target_versions=payload.target_versions,
        )
    except ChartPackError as exc:
        raise _error(exc)
    return {
        "ok": True,
        "message": f"图包 {manifest.package_id} 已生成",
        "manifest": manifest.to_dict(),
        "receipt": receipt.to_dict(),
        "package_dir": str(package_dir),
        "download_url": f"/api/chart-pack/packages/{manifest.package_id}/download",
    }


@router.post("/packages/reissue")
def reissue_package(payload: BuildPayload) -> dict[str, Any]:
    try:
        manifest, receipt, package_dir = get_service().reissue_for_latest(
            voyage_id=payload.voyage_id,
            requested_by=payload.requested_by,
            output_root=_package_root(),
        )
    except ChartPackError as exc:
        raise _error(exc)
    return {
        "ok": True,
        "message": f"补发图包 {manifest.package_id} 已生成，旧回执标记为已补发",
        "manifest": manifest.to_dict(),
        "receipt": receipt.to_dict(),
        "package_dir": str(package_dir),
        "download_url": f"/api/chart-pack/packages/{manifest.package_id}/download",
    }


@router.get("/packages")
def list_packages(voyage_id: int | None = None) -> dict[str, Any]:
    items = get_service().store.list_manifests(voyage_id)
    return {"items": [m.to_dict() for m in items], "total": len(items)}


@router.get("/packages/{package_id}")
def get_package(package_id: str) -> dict[str, Any]:
    manifest = get_service().store.get_manifest(package_id)
    if manifest is None:
        raise HTTPException(status_code=404, detail="图包不存在")
    receipt = get_service().store.find_receipt_by_package(package_id)
    return {
        "manifest": manifest.to_dict(),
        "receipt": receipt.to_dict() if receipt else None,
    }


@router.get("/packages/{package_id}/download")
def download_package(package_id: str) -> FileResponse:
    service = get_service()
    manifest = service.store.get_manifest(package_id)
    if manifest is None:
        raise HTTPException(status_code=404, detail="图包不存在")
    package_dir = _package_root() / f"voyage-{manifest.voyage_id}" / package_id
    if not package_dir.exists():
        raise HTTPException(status_code=410, detail="图包文件已被清理，请重新申请补发")
    zip_path = make_zip(package_dir, package_dir.parent / f"{package_id}.zip")
    return FileResponse(
        zip_path,
        media_type="application/zip",
        filename=f"{package_id}.zip",
    )


@router.get("/receipts")
def list_receipts(voyage_id: int | None = None) -> dict[str, Any]:
    items = get_service().store.list_receipts(voyage_id)
    return {"items": [r.to_dict() for r in items], "total": len(items)}


@router.get("/receipts/{receipt_id}")
def get_receipt(receipt_id: str) -> dict[str, Any]:
    receipt = get_service().store.get_receipt(receipt_id)
    if receipt is None:
        raise HTTPException(status_code=404, detail="回执不存在")
    return receipt.to_dict()


@router.get("/voyages/{voyage_id}/departure-checklist")
def departure_checklist(voyage_id: int) -> dict[str, Any]:
    try:
        return get_service().departure_checklist(voyage_id)
    except ChartPackError as exc:
        raise _error(exc)


@router.post("/verify-local")
def verify_local(payload: dict[str, Any]) -> dict[str, Any]:
    """对服务器上已生成的图包目录执行离线核验逻辑（演示/自测用）。"""
    package_id = payload.get("package_id")
    if not package_id:
        raise HTTPException(status_code=400, detail="缺少 package_id")
    service = get_service()
    manifest = service.store.get_manifest(package_id)
    if manifest is None:
        raise HTTPException(status_code=404, detail="图包不存在")
    package_dir = _package_root() / f"voyage-{manifest.voyage_id}" / package_id
    result = verify_package(package_dir)
    return result.to_dict()


@router.post("/demo/seed")
def seed_demo() -> dict[str, Any]:
    """一键铺好东滩场景：授权 + v1/v2 两版发布。重复调用保持幂等。"""
    service = get_service()
    if service.store.get_authorization(VOYAGE_ID) is None:
        service.confirm_authorization(
            voyage_id=VOYAGE_ID, voyage_no=VOYAGE_NO, tasks=VOYAGE_TASKS)
    created: list[str] = []
    if service.store.find_version("东滩", V1_META["version"]) is None:
        service.publish_chart(
            **V1_META,
            boundary_polygon=DONGTAN_V1_BOUNDARY,
            components=v1_components(),
        )
        created.append(V1_META["version"])
    if service.store.find_version("东滩", V2_META["version"]) is None:
        service.publish_chart(
            **V2_META,
            boundary_polygon=DONGTAN_V2_BOUNDARY,
            components=v2_components(),
        )
        created.append(V2_META["version"])
    return {
        "ok": True,
        "message": "东滩演示数据已就绪",
        "created_versions": created,
        "voyage_id": VOYAGE_ID,
        "voyage_no": VOYAGE_NO,
    }
