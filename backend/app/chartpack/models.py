"""航次作业图包领域模型。

图包围绕一条不变规则组织：同一个图包内的边界图层、图例、潮位基准、
坐标参考四类配套图件必须全部来自同一个已发布版次，禁止新旧版次混装。
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal

# 一个版次必须齐备的四类配套图件，缺任一类都不允许发布/打包。
COMPONENT_KINDS: tuple[str, ...] = ("边界图层", "图例", "潮位基准", "坐标参考")

# 海区缺少配套图件时的原因码与中文说明。
MISSING_REASONS: dict[str, str] = {
    "NO_PUBLICATION": "该海区尚无已发布版次",
    "OUT_OF_SCOPE": "已发布范围线超出本航次授权边界，不得纳入作业图包",
    "INCOMPLETE_PUBLICATION": "已发布版次缺少配套图件，未达到整版发布要求",
    "WITHDRAWN": "原发布版次已被撤回，补发版次尚未发布",
}

PublicationStatus = Literal["已发布", "已撤回"]
ReceiptStatus = Literal["有效", "已补发", "已撤回"]
CheckVerdict = Literal["通过", "不通过"]


@dataclass
class Component:
    """单个配套图件：文件内容（字符串承载）与发布时固化的哈希。"""
    kind: str
    filename: str
    content: str
    sha256: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Component":
        return cls(
            kind=data["kind"],
            filename=data["filename"],
            content=data["content"],
            sha256=data["sha256"],
        )


@dataclass
class ChartPublication:
    """同一海域的一版已发布图件，四类组件共享同一版次号。"""
    id: int
    sea_area: str
    version: str
    status: PublicationStatus
    published_at: str
    published_by: str
    supersedes_version: str | None
    change_note: str
    boundary_polygon: list[list[float]]
    crs: str
    tidal_datum: str
    components: dict[str, Component]
    withdrawn_at: str | None = None
    withdraw_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["components"] = {k: c.to_dict() for k, c in self.components.items()}
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ChartPublication":
        return cls(
            id=data["id"],
            sea_area=data["sea_area"],
            version=data["version"],
            status=data["status"],
            published_at=data["published_at"],
            published_by=data["published_by"],
            supersedes_version=data.get("supersedes_version"),
            change_note=data.get("change_note", ""),
            boundary_polygon=data["boundary_polygon"],
            crs=data["crs"],
            tidal_datum=data["tidal_datum"],
            components={
                k: Component.from_dict(v) for k, v in data["components"].items()
            },
            withdrawn_at=data.get("withdrawn_at"),
            withdraw_reason=data.get("withdraw_reason"),
        )


@dataclass
class VoyageTask:
    """航次任务海区：授权范围线 + 该地段的作业限制。"""
    sea_area: str
    authorized_polygon: list[list[float]]
    restriction: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "VoyageTask":
        return cls(
            sea_area=data["sea_area"],
            authorized_polygon=data["authorized_polygon"],
            restriction=data.get("restriction", ""),
        )


@dataclass
class VoyageAuthorization:
    """当趟航次的边界授权，随图包整体写入包内，供断网后离线核对。"""
    voyage_id: int
    voyage_no: str
    confirmed_at: str
    tasks: list[VoyageTask]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "VoyageAuthorization":
        return cls(
            voyage_id=data["voyage_id"],
            voyage_no=data["voyage_no"],
            confirmed_at=data["confirmed_at"],
            tasks=[VoyageTask.from_dict(t) for t in data["tasks"]],
        )


@dataclass
class IncludedChart:
    """图包内实际领用的一个海区版次。"""
    sea_area: str
    publication_id: int
    version: str
    boundary_polygon: list[list[float]]
    crs: str
    tidal_datum: str
    component_files: dict[str, str]
    component_sha256: dict[str, str]
    restricted: bool
    restriction: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "IncludedChart":
        return cls(**data)


@dataclass
class MissingArea:
    """航次任务海区中未能纳入图件的海区及原因。"""
    sea_area: str
    reason_code: str
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "MissingArea":
        return cls(**data)


@dataclass
class PackageManifest:
    """图包清单：声明包内每个海区的版次、组件哈希、授权与缺失原因。"""
    package_id: str
    voyage_id: int
    voyage_no: str
    built_at: str
    built_by: str
    schema_version: int
    included: list[IncludedChart]
    missing_areas: list[MissingArea]
    authorization: VoyageAuthorization
    package_sha256: str = ""
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PackageManifest":
        return cls(
            package_id=data["package_id"],
            voyage_id=data["voyage_id"],
            voyage_no=data["voyage_no"],
            built_at=data["built_at"],
            built_by=data.get("built_by", ""),
            schema_version=data.get("schema_version", 1),
            included=[IncludedChart.from_dict(i) for i in data["included"]],
            missing_areas=[MissingArea.from_dict(m) for m in data["missing_areas"]],
            authorization=VoyageAuthorization.from_dict(data["authorization"]),
            package_sha256=data.get("package_sha256", ""),
            notes=data.get("notes", ""),
        )


@dataclass
class PackageReceipt:
    """领用回执：关联当趟航次、边界授权与实际下载版次，可定位到具体包。"""
    receipt_id: str
    package_id: str
    voyage_id: int
    voyage_no: str
    requested_by: str
    downloaded_at: str
    area_versions: dict[str, str]
    status: ReceiptStatus
    superseded_by: str | None = None
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PackageReceipt":
        return cls(**data)


@dataclass
class CheckIssue:
    code: str
    message: str
    severity: str = "error"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class OfflineCheckResult:
    """离线核验结论：实际版次、允许作业范围、逐组件一致性与问题清单。"""
    ok: bool
    package_id: str
    voyage_no: str
    verdict: CheckVerdict
    checked_at: str
    issues: list[CheckIssue] = field(default_factory=list)
    area_versions: dict[str, str] = field(default_factory=dict)
    allowed_scopes: dict[str, list[list[float]]] = field(default_factory=dict)
    restricted_areas: list[dict[str, str]] = field(default_factory=list)
    missing_areas: list[dict[str, str]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
