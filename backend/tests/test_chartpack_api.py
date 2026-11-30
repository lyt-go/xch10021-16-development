"""航次作业图包接口集成测试：线程内启动 uvicorn，用标准库 urllib 发请求。

不引入 httpx/requests 等新依赖，断网环境也能运行。
"""
from __future__ import annotations

import io
import json
from pathlib import Path
import shutil
import tempfile
import time
import unittest
import urllib.error
import urllib.request
import zipfile

from app.chartpack import verify_package
from app.chartpack.seed import (
    V1_META,
    V2_META,
    VOYAGE_ID,
    VOYAGE_NO,
)


class ApiClient:
    def __init__(self, base_url: str):
        self.base_url = base_url

    def request(self, method: str, path: str, body: dict | None = None):
        data = None
        headers = {"Accept": "application/json"}
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(
            f"{self.base_url}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=10) as response:
                raw = response.read()
                return response.status, (
                    json.loads(raw.decode("utf-8")) if raw else None)
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            return exc.code, json.loads(raw.decode("utf-8")) if raw else None

    def get(self, path: str):
        return self.request("GET", path)

    def post(self, path: str, body: dict | None = None):
        return self.request("POST", path, body or {})

    def download(self, path: str) -> tuple[int, bytes]:
        with urllib.request.urlopen(f"{self.base_url}{path}", timeout=10) as response:
            return response.status, response.read()


class ChartPackApiTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        import os

        cls.tmp = Path(tempfile.mkdtemp(prefix="chartpack-api-"))
        cls._old_env = {}
        # 必须在导入 app 之前设置环境变量：Store 在模块导入时即建库。
        for key in ("WORKBENCH_DB", "CHARTPACK_DB"):
            cls._old_env[key] = os.environ.get(key)
        os.environ["WORKBENCH_DB"] = str(cls.tmp / "workbench.sqlite3")
        os.environ["CHARTPACK_DB"] = str(cls.tmp / "chartpack.sqlite3")

        import uvicorn
        from app.main import app
        import app.routers.chartpack as chartpack_router

        cls._router_module = chartpack_router
        cls._old_root = chartpack_router._package_root
        cls.package_root = cls.tmp / "packages"
        chartpack_router._package_root = lambda: cls.package_root  # type: ignore[assignment]

        cls.config = uvicorn.Config(
            app, host="127.0.0.1", port=8765, log_level="warning")
        cls.server = uvicorn.Server(cls.config)
        import threading

        cls.thread = threading.Thread(target=cls.server.run, daemon=True)
        cls.thread.start()
        for _ in range(50):
            try:
                urllib.request.urlopen("http://127.0.0.1:8765/api/health", timeout=1)
                break
            except Exception:
                time.sleep(0.1)
        cls.client = ApiClient("http://127.0.0.1:8765")

    @classmethod
    def tearDownClass(cls) -> None:
        import os

        cls.server.should_exit = True
        cls.thread.join(timeout=5)
        for key, value in cls._old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        cls._router_module._package_root = cls._old_root  # type: ignore[assignment]
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_full_dongtan_workflow(self) -> None:
        client = self.client

        # 1) 铺好东滩演示数据（授权 + v1/v2）。
        status, body = client.post("/api/chart-pack/demo/seed")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["voyage_no"], VOYAGE_NO)

        status, publications = client.get("/api/chart-pack/publications")
        self.assertEqual(publications["total"], 2)
        versions = [p["version"] for p in publications["items"]]
        self.assertEqual(versions, [V1_META["version"], V2_META["version"]])
        # 每个版次都必须齐备四类组件。
        for item in publications["items"]:
            self.assertEqual(
                set(item["components"]),
                {"边界图层", "图例", "潮位基准", "坐标参考"},
            )

        # 2) 导航员申请下载东滩图包，默认锁定当前最新已发布版次 v2。
        status, payload = client.post("/api/chart-pack/packages", {
            "voyage_id": VOYAGE_ID,
            "requested_by": "导航员 陈屿",
        })
        self.assertEqual(status, 200, payload)
        manifest = payload["manifest"]
        receipt = payload["receipt"]
        self.assertEqual(manifest["included"][0]["version"], V2_META["version"])
        # 北支口缺配套图件，清单内给出原因。
        self.assertEqual(manifest["missing_areas"][0]["reason_code"], "NO_PUBLICATION")
        self.assertEqual(receipt["area_versions"]["东滩"], V2_META["version"])
        self.assertEqual(receipt["package_id"], manifest["package_id"])
        package_id = manifest["package_id"]

        # 3) 下载 zip，包内包含清单、回执、授权与四类图件。
        status, raw = client.download(
            f"/api/chart-pack/packages/{package_id}/download")
        self.assertEqual(status, 200)
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            names = zf.namelist()
            for expected in ("manifest.json", "receipt.json", "authorization.json"):
                self.assertTrue(any(n.endswith(expected) for n in names))
            for kind in ("边界图层", "图例", "潮位基准", "坐标参考"):
                self.assertTrue(
                    any(f"/{kind}.txt" in n for n in names),
                    f"包内缺少 {kind}",
                )

        # 4) 离线核验落盘图包：实际版次与允许作业范围均可对回同一版次。
        package_dir = self.package_root / f"voyage-{VOYAGE_ID}" / package_id
        result = verify_package(package_dir)
        self.assertTrue(result.ok, [i.message for i in result.issues])
        self.assertEqual(result.area_versions["东滩"], V2_META["version"])
        self.assertTrue(result.restricted_areas)

        # 5) 校验接口（服务端跑同一套离线核验逻辑）。
        status, body = client.post("/api/chart-pack/verify-local",
                                   {"package_id": package_id})
        self.assertEqual(status, 200)
        self.assertEqual(body["verdict"], "通过")

        # 6) 撤回 v2：回执被标记，出航清单提示需补发并列出受限地段。
        v2_id = manifest["included"][0]["publication_id"]
        status, body = client.post(
            f"/api/chart-pack/publications/{v2_id}/withdraw",
            {"reason": "范围线更正，旧版停用"})
        self.assertEqual(status, 200)
        self.assertTrue(body["affected_receipts"])

        status, checklist = client.get(
            f"/api/chart-pack/voyages/{VOYAGE_ID}/departure-checklist")
        dongtan = next(a for a in checklist["areas"] if a["sea_area"] == "东滩")
        self.assertEqual(dongtan["change_flag"], "已撤回-需补发")
        self.assertEqual(checklist["restricted_areas"][0]["sea_area"], "东滩")
        self.assertTrue(any(
            r["status"] == "已撤回" for r in checklist["receipts"]))

        # 7) 发布 v3 并补发：旧回执变「已补发」，新包核验通过。
        v2_publication = next(
            p for p in publications["items"] if p["id"] == v2_id)
        components = {
            kind: v2_publication["components"][kind]["content"]
            for kind in ("边界图层", "图例", "潮位基准", "坐标参考")
        }
        status, body = client.post("/api/chart-pack/publications", {
            "sea_area": "东滩",
            "version": "DT-2026-v3",
            "boundary_polygon": v2_publication["boundary_polygon"],
            "crs": v2_publication["crs"],
            "tidal_datum": v2_publication["tidal_datum"],
            "components": components,
            "published_by": "制图员 周岚",
            "change_note": "补发版",
        })
        self.assertEqual(status, 200, body)

        status, new_package = client.post("/api/chart-pack/packages/reissue", {
            "voyage_id": VOYAGE_ID,
            "requested_by": "导航员 陈屿",
        })
        self.assertEqual(status, 200, new_package)
        self.assertEqual(
            new_package["manifest"]["included"][0]["version"], "DT-2026-v3")
        self.assertNotEqual(
            new_package["manifest"]["package_id"], package_id)

        new_dir = (
            self.package_root / f"voyage-{VOYAGE_ID}"
            / new_package["manifest"]["package_id"])
        self.assertTrue(verify_package(new_dir).ok)

        status, checklist = client.get(
            f"/api/chart-pack/voyages/{VOYAGE_ID}/departure-checklist")
        dongtan = next(a for a in checklist["areas"] if a["sea_area"] == "东滩")
        self.assertEqual(dongtan["change_flag"], "与现行版次一致")
        statuses = {r["receipt_id"]: r["status"] for r in checklist["receipts"]}
        self.assertIn("已补发", statuses.values())
        self.assertIn("有效", statuses.values())

        # 8) 回执可定位到相应包。
        receipt_id = new_package["receipt"]["receipt_id"]
        status, body = client.get(f"/api/chart-pack/receipts/{receipt_id}")
        self.assertEqual(status, 200)
        self.assertEqual(body["package_id"],
                         new_package["manifest"]["package_id"])

    def test_publish_rejects_incomplete_bundle(self) -> None:
        client = self.client
        client.post("/api/chart-pack/demo/seed")
        status, body = client.post("/api/chart-pack/publications", {
            "sea_area": "东滩",
            "version": "DT-broken",
            "boundary_polygon": [[121.9, 31.5], [122.0, 31.5], [122.0, 31.6]],
            "crs": "EPSG:4547",
            "tidal_datum": "LAT",
            "components": {"边界图层": "x", "图例": "y"},
            "published_by": "制图员",
        })
        self.assertEqual(status, 409)
        self.assertIn("潮位基准", body["detail"])


if __name__ == "__main__":
    unittest.main()
