"""航次作业图包领域测试：覆盖东滩更正发布、离线核验、撤回补发全链路。"""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import tempfile
import unittest

from app.chartpack.bundle import make_zip, verify_package
from app.chartpack.geometry import point_in_polygon, polygon_contains
from app.chartpack.hashing import sha256_text
from app.chartpack.models import COMPONENT_KINDS
from app.chartpack.seed import (
    BEIZHIKOU_AUTH,
    DONGTAN_AUTH,
    DONGTAN_V1_BOUNDARY,
    DONGTAN_V2_BOUNDARY,
    TIDAL_POOL,
    V1_META,
    V2_META,
    VOYAGE_ID,
    VOYAGE_NO,
    VOYAGE_TASKS,
    v1_components,
    v2_components,
)
from app.chartpack.service import ChartPackError, ChartPackService
from app.chartpack.store import ChartPackStore


class ChartPackTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="chartpack-test-"))
        self.store = ChartPackStore(self.tmp / "chartpack.sqlite3")
        self.service = ChartPackService(self.store)
        self.package_root = self.tmp / "packages"
        self.service.confirm_authorization(
            voyage_id=VOYAGE_ID, voyage_no=VOYAGE_NO, tasks=VOYAGE_TASKS)
        self.v1 = self.service.publish_chart(
            **V1_META,
            boundary_polygon=DONGTAN_V1_BOUNDARY,
            components=v1_components(),
        )
        self.v2 = self.service.publish_chart(
            **V2_META,
            boundary_polygon=DONGTAN_V2_BOUNDARY,
            components=v2_components(),
        )

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ---- 几何 ----
    def test_geometry_v2_adds_tidal_pool_but_stays_authorized(self) -> None:
        # 潮池内部点：在 v2 内、在 v1 外（潮池与 v1 共用 x=122.05 边线）。
        pool_inner = [(122.06, 31.51), (122.07, 31.52), (122.065, 31.525)]
        for x, y in pool_inner:
            self.assertTrue(point_in_polygon((x, y), DONGTAN_V2_BOUNDARY))
            self.assertFalse(point_in_polygon((x, y), DONGTAN_V1_BOUNDARY))
        # 潮池四个顶点落在 v2 范围线上。
        for x, y in TIDAL_POOL:
            self.assertTrue(point_in_polygon((x, y), DONGTAN_V2_BOUNDARY))
        self.assertTrue(polygon_contains(DONGTAN_AUTH, DONGTAN_V2_BOUNDARY))
        self.assertTrue(polygon_contains(DONGTAN_V2_BOUNDARY, DONGTAN_V1_BOUNDARY))

    # ---- 发布规则 ----
    def test_publish_requires_all_four_components(self) -> None:
        broken = v1_components()
        del broken["图例"]
        with self.assertRaises(ChartPackError) as ctx:
            self.service.publish_chart(
                sea_area="东滩", version="DT-broken",
                boundary_polygon=DONGTAN_V1_BOUNDARY,
                crs=V1_META["crs"], tidal_datum=V1_META["tidal_datum"],
                components=broken, published_by="制图员")
        self.assertIn("图例", str(ctx.exception))

    def test_duplicate_version_rejected(self) -> None:
        with self.assertRaises(ChartPackError):
            self.service.publish_chart(
                **V1_META,
                boundary_polygon=DONGTAN_V1_BOUNDARY,
                components=v1_components(),
            )

    def test_v2_records_supersedes_chain(self) -> None:
        self.assertEqual(self.v1.supersedes_version, None)
        self.assertEqual(self.v2.supersedes_version, self.v1.version)
        self.assertEqual(self.store.latest_published("东滩").id, self.v2.id)

    # ---- 打包：实际领用版次 ----
    def test_default_package_pins_latest_version_with_four_components(self) -> None:
        manifest, receipt, package_dir = self.service.build_package(
            voyage_id=VOYAGE_ID, requested_by="导航员 陈屿",
            output_root=self.package_root)

        self.assertEqual(len(manifest.included), 1)
        included = manifest.included[0]
        self.assertEqual(included.sea_area, "东滩")
        self.assertEqual(included.version, V2_META["version"])
        self.assertEqual(set(included.component_sha256), set(COMPONENT_KINDS))
        # 四类图件全部落盘且哈希可复算。
        for kind in COMPONENT_KINDS:
            file_path = package_dir / included.component_files[kind]
            self.assertTrue(file_path.exists())
            self.assertEqual(
                sha256_text(file_path.read_text(encoding="utf-8")),
                included.component_sha256[kind],
            )
        # 回执关联航次授权与实际下载版次，并能定位到包。
        self.assertEqual(receipt.package_id, manifest.package_id)
        self.assertEqual(receipt.voyage_id, VOYAGE_ID)
        self.assertEqual(receipt.area_versions, {"东滩": V2_META["version"]})
        self.assertEqual(
            self.store.find_receipt_by_package(manifest.package_id).receipt_id,
            receipt.receipt_id,
        )
        self.assertTrue((package_dir / "receipt.json").exists())
        self.assertTrue((package_dir / "authorization.json").exists())

    def test_can_pin_specific_old_version(self) -> None:
        manifest, _, _ = self.service.build_package(
            voyage_id=VOYAGE_ID, requested_by="导航员 陈屿",
            output_root=self.package_root,
            target_versions={"东滩": V1_META["version"]})
        self.assertEqual(manifest.included[0].version, V1_META["version"])
        self.assertEqual(manifest.included[0].publication_id, self.v1.id)

    def test_missing_area_records_reason(self) -> None:
        # 北支口无发布版次：必须给出原因而不是静默丢弃。
        manifest, _, _ = self.service.build_package(
            voyage_id=VOYAGE_ID, requested_by="导航员",
            output_root=self.package_root)
        self.assertEqual(len(manifest.missing_areas), 1)
        missing = manifest.missing_areas[0]
        self.assertEqual(missing.sea_area, "北支口")
        self.assertEqual(missing.reason_code, "NO_PUBLICATION")
        self.assertTrue(missing.reason)

    def test_out_of_scope_publication_is_excluded_with_reason(self) -> None:
        # 造一个超出授权边界的版次：范围线越过东滩授权东界 122.10。
        oversized = [
            [121.95, 31.50], [122.20, 31.50],
            [122.20, 31.58], [121.95, 31.58],
        ]
        self.service.publish_chart(
            sea_area="东滩", version="DT-oversized",
            boundary_polygon=oversized,
            crs=V1_META["crs"], tidal_datum=V1_META["tidal_datum"],
            components=v1_components(), published_by="制图员",
            change_note="越界版次")
        # 显式领用越界版次时，该海区被剔除并给出 OUT_OF_SCOPE 原因。
        with self.assertRaises(ChartPackError):
            self.service.build_package(
                voyage_id=VOYAGE_ID, requested_by="导航员",
                output_root=self.package_root,
                target_versions={"东滩": "DT-oversized"})
        # 默认取最新版也会跳过越界版次，回退到仍合规的 v2。
        manifest, _, _ = self.service.build_package(
            voyage_id=VOYAGE_ID, requested_by="导航员",
            output_root=self.package_root)
        self.assertEqual(manifest.included[0].version, V2_META["version"])

    def test_package_never_mixes_versions(self) -> None:
        manifest, _, _ = self.service.build_package(
            voyage_id=VOYAGE_ID, requested_by="导航员",
            output_root=self.package_root)
        included = manifest.included[0]
        # 清单里每个组件的哈希都来自同一版次对象本身。
        for kind in COMPONENT_KINDS:
            self.assertEqual(
                included.component_sha256[kind],
                self.v2.components[kind].sha256,
            )
            self.assertNotEqual(
                included.component_sha256[kind],
                self.v1.components[kind].sha256,
            )

    # ---- 离线核验 ----
    def test_offline_verify_passes_for_intact_package(self) -> None:
        manifest, _, package_dir = self.service.build_package(
            voyage_id=VOYAGE_ID, requested_by="导航员",
            output_root=self.package_root)
        result = verify_package(package_dir)
        self.assertTrue(result.ok)
        self.assertEqual(result.verdict, "通过")
        self.assertEqual(result.area_versions, {"东滩": V2_META["version"]})
        self.assertIn("东滩", result.allowed_scopes)
        self.assertEqual(result.restricted_areas[0]["sea_area"], "东滩")
        self.assertEqual(len(result.missing_areas), 1)

    def test_offline_verify_detects_tampered_legend(self) -> None:
        # 模拟「新边界配旧图例」：把 v2 包内图例换成 v1 内容。
        manifest, _, package_dir = self.service.build_package(
            voyage_id=VOYAGE_ID, requested_by="导航员",
            output_root=self.package_root)
        legend = package_dir / "charts" / "东滩" / "图例.txt"
        legend.write_text(v1_components()["图例"], encoding="utf-8")
        result = verify_package(package_dir)
        self.assertFalse(result.ok)
        codes = {issue.code for issue in result.issues}
        self.assertIn("COMPONENT_HASH_MISMATCH", codes)
        self.assertIn("PACKAGE_HASH_MISMATCH", codes)

    def test_offline_verify_detects_removed_component(self) -> None:
        manifest, _, package_dir = self.service.build_package(
            voyage_id=VOYAGE_ID, requested_by="导航员",
            output_root=self.package_root)
        (package_dir / "charts" / "东滩" / "坐标参考.txt").unlink()
        result = verify_package(package_dir)
        self.assertFalse(result.ok)
        self.assertIn("COMPONENT_FILE_MISSING",
                      {issue.code for issue in result.issues})

    def test_offline_verify_detects_receipt_tampering(self) -> None:
        manifest, _, package_dir = self.service.build_package(
            voyage_id=VOYAGE_ID, requested_by="导航员",
            output_root=self.package_root)
        receipt_path = package_dir / "receipt.json"
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        receipt["area_versions"]["东滩"] = V1_META["version"]
        receipt_path.write_text(json.dumps(receipt, ensure_ascii=False), encoding="utf-8")
        result = verify_package(package_dir)
        self.assertFalse(result.ok)
        self.assertIn("RECEIPT_VERSION_MISMATCH",
                      {issue.code for issue in result.issues})

    def test_verify_supports_zip_bundle(self) -> None:
        manifest, _, package_dir = self.service.build_package(
            voyage_id=VOYAGE_ID, requested_by="导航员",
            output_root=self.package_root)
        zip_path = make_zip(package_dir, self.tmp / f"{manifest.package_id}.zip")
        result = verify_package(zip_path)
        self.assertTrue(result.ok, [i.message for i in result.issues])
        self.assertEqual(result.package_id, manifest.package_id)

    # ---- 撤回与补发 ----
    def test_withdraw_marks_receipt_and_checklist_flags_reissue(self) -> None:
        manifest, receipt, _ = self.service.build_package(
            voyage_id=VOYAGE_ID, requested_by="导航员",
            output_root=self.package_root)
        publication, affected = self.service.withdraw_chart_and_mark(
            self.v2.id, "范围线更正后旧版停用")
        self.assertEqual(publication.status, "已撤回")
        self.assertEqual(len(affected), 1)
        self.assertEqual(affected[0].receipt_id, receipt.receipt_id)
        self.assertEqual(self.store.get_receipt(receipt.receipt_id).status, "已撤回")

        checklist = self.service.departure_checklist(VOYAGE_ID)
        dongtan = next(a for a in checklist["areas"] if a["sea_area"] == "东滩")
        self.assertEqual(dongtan["current_status"], "已撤回")
        self.assertEqual(dongtan["change_flag"], "已撤回-需补发")
        self.assertTrue(dongtan["restricted"])

    def test_reissue_replaces_old_receipt_and_new_package_verifies(self) -> None:
        _, first_receipt, first_dir = self.service.build_package(
            voyage_id=VOYAGE_ID, requested_by="导航员",
            output_root=self.package_root)
        # 制图员撤回 v2 后重新发布 v3（范围线再次微调，仍在授权内）。
        self.service.withdraw_chart(self.v2.id, "制图修订")
        v3 = self.service.publish_chart(
            sea_area="东滩", version="DT-2026-v3",
            boundary_polygon=DONGTAN_V2_BOUNDARY,
            crs=V2_META["crs"], tidal_datum=V2_META["tidal_datum"],
            components=v2_components(), published_by="制图员 周岚",
            change_note="补发版")
        new_manifest, new_receipt, new_dir = self.service.reissue_for_latest(
            voyage_id=VOYAGE_ID, requested_by="导航员",
            output_root=self.package_root)
        self.assertEqual(new_manifest.included[0].version, "DT-2026-v3")
        self.assertEqual(new_manifest.included[0].publication_id, v3.id)
        self.assertEqual(
            self.store.get_receipt(first_receipt.receipt_id).status, "已补发")
        self.assertEqual(
            self.store.get_receipt(first_receipt.receipt_id).superseded_by,
            new_receipt.receipt_id)
        self.assertEqual(new_receipt.status, "有效")

        result = verify_package(new_dir)
        self.assertTrue(result.ok, [i.message for i in result.issues])
        checklist = self.service.departure_checklist(VOYAGE_ID)
        dongtan = next(a for a in checklist["areas"] if a["sea_area"] == "东滩")
        self.assertEqual(dongtan["change_flag"], "与现行版次一致")
        receipt_ids = {r["receipt_id"] for r in checklist["receipts"]}
        self.assertIn(first_receipt.receipt_id, receipt_ids)
        self.assertIn(new_receipt.receipt_id, receipt_ids)

    def test_new_version_flagged_in_checklist_before_reissue(self) -> None:
        self.service.build_package(
            voyage_id=VOYAGE_ID, requested_by="导航员",
            output_root=self.package_root,
            target_versions={"东滩": V1_META["version"]})
        checklist = self.service.departure_checklist(VOYAGE_ID)
        dongtan = next(a for a in checklist["areas"] if a["sea_area"] == "东滩")
        self.assertEqual(dongtan["downloaded_version"], V1_META["version"])
        self.assertEqual(dongtan["change_flag"], "有新版-需补发")

    def test_authorization_required_before_package(self) -> None:
        fresh_store = ChartPackStore(self.tmp / "fresh.sqlite3")
        fresh_service = ChartPackService(fresh_store)
        with self.assertRaises(ChartPackError):
            fresh_service.build_package(
                voyage_id=999, requested_by="导航员",
                output_root=self.package_root)

    def test_authorization_rejects_duplicate_area(self) -> None:
        tasks = [
            {"sea_area": "东滩", "authorized_polygon": DONGTAN_AUTH},
            {"sea_area": "东滩", "authorized_polygon": BEIZHIKOU_AUTH},
        ]
        with self.assertRaises(ChartPackError):
            self.service.confirm_authorization(
                voyage_id=502, voyage_no="RESE-DUP", tasks=tasks)

    def test_distinct_packages_get_distinct_dirs(self) -> None:
        # 同航次先后领取不同版次，落盘目录必须各自独立、互不覆盖。
        first, _, first_dir = self.service.build_package(
            voyage_id=VOYAGE_ID, requested_by="导航员",
            output_root=self.package_root,
            target_versions={"东滩": V1_META["version"]})
        second, _, second_dir = self.service.build_package(
            voyage_id=VOYAGE_ID, requested_by="导航员",
            output_root=self.package_root,
            target_versions={"东滩": V2_META["version"]})
        self.assertNotEqual(first.package_id, second.package_id)
        self.assertNotEqual(first_dir, second_dir)
        self.assertTrue(first_dir.exists())
        self.assertTrue(second_dir.exists())
        # 旧包内容未被新包覆盖，仍对回 v1。
        first_result = verify_package(first_dir)
        self.assertTrue(first_result.ok)
        self.assertEqual(first_result.area_versions["东滩"], V1_META["version"])


if __name__ == "__main__":
    unittest.main()
