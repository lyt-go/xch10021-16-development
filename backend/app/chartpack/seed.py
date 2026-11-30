"""东滩图包场景种子数据。

背景：导航员申请下载东滩图包时，制图员把同一海域的范围线更正（新版多
覆盖一个潮池）后发布。种子同时保留更正前 v1 与更正后 v2 两版，便于
演示「实际领用版次」核对、补发与撤回。
"""
from __future__ import annotations

# 航次 V-2026-DT01：任务覆盖东滩与北支口两个海区。
VOYAGE_ID = 501
VOYAGE_NO = "RESE-DT01"

# 东滩授权边界（矩形，足够容纳 v2 新增的潮池）。
DONGTAN_AUTH = [
    [121.90, 31.45],
    [122.10, 31.45],
    [122.10, 31.62],
    [121.90, 31.62],
]

# 东滩 v1 范围线：不含东南潮池。
DONGTAN_V1_BOUNDARY = [
    [121.95, 31.50],
    [122.05, 31.50],
    [122.05, 31.58],
    [121.95, 31.58],
]

# 东滩 v2 范围线：向东南扩展，纳入新增潮池（仍在授权边界内）。
TIDAL_POOL = [
    [122.05, 31.50],
    [122.08, 31.50],
    [122.08, 31.53],
    [122.05, 31.53],
]
DONGTAN_V2_BOUNDARY = [
    [121.95, 31.50],
    [122.05, 31.50],
    [122.08, 31.50],
    [122.08, 31.53],
    [122.05, 31.53],
    [122.05, 31.58],
    [121.95, 31.58],
]

# 北支口授权边界（该海区暂无发布版次，用于演示缺图原因）。
BEIZHIKOU_AUTH = [
    [121.70, 31.70],
    [121.85, 31.70],
    [121.85, 31.82],
    [121.70, 31.82],
]

VOYAGE_TASKS = [
    {
        "sea_area": "东滩",
        "authorized_polygon": DONGTAN_AUTH,
        "restriction": "潮间带禁锚，高潮位前两小时停止近岸作业",
    },
    {
        "sea_area": "北支口",
        "authorized_polygon": BEIZHIKOU_AUTH,
        "restriction": "",
    },
]


def v1_components() -> dict[str, str]:
    return {
        "边界图层": (
            "东滩栖息地边界图层 v1\n坐标系: CGCS2000 / 3-degree Gauss-Kruger zone 41\n"
            "范围: 121.95-122.05E, 31.50-31.58N\n备注: 不含东南潮池\n"
        ),
        "图例": (
            "东滩图例 v1\n[蓝] 浅海泥滩\n[绿] 芦苇盐沼\n[黄] 光滩\n"
        ),
        "潮位基准": (
            "东滩潮位基准 v1\n理论最低潮面(LAT)，吴淞零点换算偏差 +0.12m\n"
        ),
        "坐标参考": (
            "东滩坐标参考 v1\nEPSG:4547 CGCS2000 / 3-degree Gauss-Kruger CM 123E\n"
        ),
    }


def v2_components() -> dict[str, str]:
    return {
        "边界图层": (
            "东滩栖息地边界图层 v2\n坐标系: CGCS2000 / 3-degree Gauss-Kruger zone 41\n"
            "范围: 121.95-122.08E, 31.50-31.58N\n"
            "变更: 东南潮池(122.05-122.08E, 31.50-31.53N)纳入范围线\n"
        ),
        "图例": (
            "东滩图例 v2\n[蓝] 浅海泥滩\n[绿] 芦苇盐沼\n[黄] 光滩\n[青] 潮池\n"
        ),
        "潮位基准": (
            "东滩潮位基准 v2\n理论最低潮面(LAT)，吴淞零点换算偏差修正为 +0.08m\n"
        ),
        "坐标参考": (
            "东滩坐标参考 v2\nEPSG:4547 CGCS2000 / 3-degree Gauss-Kruger CM 123E\n"
        ),
    }


V1_META = {
    "sea_area": "东滩",
    "version": "DT-2026-v1",
    "crs": "EPSG:4547 CGCS2000 / 3-degree Gauss-Kruger CM 123E",
    "tidal_datum": "理论最低潮面 LAT（吴淞零点偏差 +0.12m）",
    "published_by": "制图员 周岚",
    "change_note": "初版发布",
}

V2_META = {
    "sea_area": "东滩",
    "version": "DT-2026-v2",
    "crs": "EPSG:4547 CGCS2000 / 3-degree Gauss-Kruger CM 123E",
    "tidal_datum": "理论最低潮面 LAT（吴淞零点偏差修正 +0.08m）",
    "published_by": "制图员 周岚",
    "change_note": "范围线更正：新增东南潮池，图例与潮位基准同步换版",
}
