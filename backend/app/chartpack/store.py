"""图包仓储：独立 SQLite 库，保存发布版次、航次授权、图包与回执。

与工作台主库分开，避免通用模块事务和图包整版校验互相干扰。
"""
from __future__ import annotations

from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3

from app.chartpack.models import (
    ChartPublication,
    PackageManifest,
    PackageReceipt,
    VoyageAuthorization,
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS chart_publications (
    id INTEGER PRIMARY KEY,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS voyage_authorizations (
    voyage_id INTEGER PRIMARY KEY,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS package_manifests (
    package_id TEXT PRIMARY KEY,
    voyage_id INTEGER NOT NULL,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS package_receipts (
    receipt_id TEXT PRIMARY KEY,
    package_id TEXT NOT NULL,
    voyage_id INTEGER NOT NULL,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sequences (
    name TEXT PRIMARY KEY,
    next_value INTEGER NOT NULL
);
"""


class ChartPackStore:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path or os.environ.get(
            "CHARTPACK_DB", "runtime/chartpack.sqlite3"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db, db:
            db.executescript(SCHEMA)

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10)
        return conn

    def _next_id(self, db: sqlite3.Connection, name: str) -> int:
        row = db.execute(
            "SELECT next_value FROM sequences WHERE name=?", (name,)
        ).fetchone()
        if row is None:
            db.execute("INSERT INTO sequences VALUES (?,?)", (name, 2))
            return 1
        db.execute("UPDATE sequences SET next_value=? WHERE name=?",
                   (row[0] + 1, name))
        return row[0]

    # ---- 发布版次 ----
    def next_publication_id(self) -> int:
        with closing(self.connect()) as db, db:
            return self._next_id(db, "chart_publication")

    def save_publication(self, publication: ChartPublication) -> None:
        with closing(self.connect()) as db, db:
            db.execute(
                "INSERT INTO chart_publications(id, payload) VALUES(?,?)",
                (publication.id, json.dumps(publication.to_dict(), ensure_ascii=False)),
            )

    def update_publication(self, publication: ChartPublication) -> None:
        with closing(self.connect()) as db, db:
            db.execute(
                "UPDATE chart_publications SET payload=? WHERE id=?",
                (json.dumps(publication.to_dict(), ensure_ascii=False), publication.id),
            )

    def get_publication(self, publication_id: int) -> ChartPublication | None:
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT payload FROM chart_publications WHERE id=?",
                (publication_id,),
            ).fetchone()
        return ChartPublication.from_dict(json.loads(row[0])) if row else None

    def list_publications(self, sea_area: str | None = None) -> list[ChartPublication]:
        with closing(self.connect()) as db:
            if sea_area:
                rows = db.execute(
                    "SELECT payload FROM chart_publications ORDER BY id",
                ).fetchall()
                result = [
                    ChartPublication.from_dict(json.loads(r[0]))
                    for r in rows
                    if json.loads(r[0])["sea_area"] == sea_area
                ]
            else:
                rows = db.execute(
                    "SELECT payload FROM chart_publications ORDER BY id",
                ).fetchall()
                result = [ChartPublication.from_dict(json.loads(r[0])) for r in rows]
        return result

    def latest_published(self, sea_area: str) -> ChartPublication | None:
        candidates = [
            p for p in self.list_publications(sea_area)
            if p.status == "已发布"
        ]
        return candidates[-1] if candidates else None

    def find_version(self, sea_area: str, version: str) -> ChartPublication | None:
        return next(
            (p for p in self.list_publications(sea_area) if p.version == version),
            None,
        )

    # ---- 航次授权 ----
    def save_authorization(self, auth: VoyageAuthorization) -> None:
        with closing(self.connect()) as db, db:
            db.execute(
                "INSERT OR REPLACE INTO voyage_authorizations(voyage_id, payload) VALUES(?,?)",
                (auth.voyage_id, json.dumps(auth.to_dict(), ensure_ascii=False)),
            )

    def get_authorization(self, voyage_id: int) -> VoyageAuthorization | None:
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT payload FROM voyage_authorizations WHERE voyage_id=?",
                (voyage_id,),
            ).fetchone()
        return VoyageAuthorization.from_dict(json.loads(row[0])) if row else None

    def list_authorizations(self) -> list[VoyageAuthorization]:
        with closing(self.connect()) as db:
            rows = db.execute(
                "SELECT payload FROM voyage_authorizations ORDER BY voyage_id"
            ).fetchall()
        return [VoyageAuthorization.from_dict(json.loads(r[0])) for r in rows]

    # ---- 图包 ----
    def save_manifest(self, manifest: PackageManifest) -> None:
        with closing(self.connect()) as db, db:
            db.execute(
                "INSERT INTO package_manifests(package_id, voyage_id, payload) VALUES(?,?,?)",
                (manifest.package_id, manifest.voyage_id,
                 json.dumps(manifest.to_dict(), ensure_ascii=False)),
            )

    def get_manifest(self, package_id: str) -> PackageManifest | None:
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT payload FROM package_manifests WHERE package_id=?",
                (package_id,),
            ).fetchone()
        return PackageManifest.from_dict(json.loads(row[0])) if row else None

    def list_manifests(self, voyage_id: int | None = None) -> list[PackageManifest]:
        # rowid 即插入顺序，保证「最新图包」按生成先后而不是包号字符串序判定。
        with closing(self.connect()) as db:
            if voyage_id is not None:
                rows = db.execute(
                    "SELECT payload FROM package_manifests WHERE voyage_id=? ORDER BY rowid",
                    (voyage_id,),
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT payload FROM package_manifests ORDER BY rowid"
                ).fetchall()
        return [PackageManifest.from_dict(json.loads(r[0])) for r in rows]

    # ---- 回执 ----
    def save_receipt(self, receipt: PackageReceipt) -> None:
        with closing(self.connect()) as db, db:
            db.execute(
                "INSERT INTO package_receipts(receipt_id, package_id, voyage_id, payload) VALUES(?,?,?,?)",
                (receipt.receipt_id, receipt.package_id, receipt.voyage_id,
                 json.dumps(receipt.to_dict(), ensure_ascii=False)),
            )

    def update_receipt(self, receipt: PackageReceipt) -> None:
        with closing(self.connect()) as db, db:
            db.execute(
                "UPDATE package_receipts SET payload=? WHERE receipt_id=?",
                (json.dumps(receipt.to_dict(), ensure_ascii=False), receipt.receipt_id),
            )

    def get_receipt(self, receipt_id: str) -> PackageReceipt | None:
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT payload FROM package_receipts WHERE receipt_id=?",
                (receipt_id,),
            ).fetchone()
        return PackageReceipt.from_dict(json.loads(row[0])) if row else None

    def list_receipts(self, voyage_id: int | None = None) -> list[PackageReceipt]:
        # 同样按插入顺序返回，保留完整的领取/撤回/补发时间链。
        with closing(self.connect()) as db:
            if voyage_id is not None:
                rows = db.execute(
                    "SELECT payload FROM package_receipts WHERE voyage_id=? ORDER BY rowid",
                    (voyage_id,),
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT payload FROM package_receipts ORDER BY rowid"
                ).fetchall()
        return [PackageReceipt.from_dict(json.loads(r[0])) for r in rows]

    def find_receipt_by_package(self, package_id: str) -> PackageReceipt | None:
        return next(
            (r for r in self.list_receipts() if r.package_id == package_id), None
        )
