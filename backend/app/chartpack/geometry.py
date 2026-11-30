"""几何工具：只依赖标准库的多边形包含判断，用于授权范围与图包边界比对。

坐标采用 [经度, 纬度] 二维点；不引入第三方 GIS 依赖，保证离线核验脚本
在断网环境下也能运行。
"""
from __future__ import annotations

from typing import Sequence

Point = tuple[float, float]
Ring = Sequence[Sequence[float]]


def _as_ring(polygon: Ring) -> list[Point]:
    ring = [(float(x), float(y)) for x, y in polygon]
    if len(ring) >= 2 and ring[0] == ring[-1]:
        ring = ring[:-1]
    if len(ring) < 3:
        raise ValueError("多边形至少需要三个不重复顶点")
    return ring


def point_in_polygon(point: Sequence[float], polygon: Ring) -> bool:
    """射线法判断点是否在多边形内（边界点算在内）。"""
    px, py = float(point[0]), float(point[1])
    ring = _as_ring(polygon)
    inside = False
    for i, (ax, ay) in enumerate(ring):
        bx, by = ring[(i + 1) % len(ring)]
        if (ax == px and ay == py) or (bx == px and by == py):
            return True
        # 点落在边线上
        cross = (bx - ax) * (py - ay) - (by - ay) * (px - ax)
        if cross == 0 and min(ax, bx) <= px <= max(ax, bx) and min(ay, by) <= py <= max(ay, by):
            return True
        if (ay > py) != (by > py):
            intersect_x = ax + (py - ay) * (bx - ax) / (by - ay)
            if intersect_x > px:
                inside = not inside
    return inside


def centroid(polygon: Ring) -> Point:
    ring = _as_ring(polygon)
    area = 0.0
    cx = cy = 0.0
    for i, (ax, ay) in enumerate(ring):
        bx, by = ring[(i + 1) % len(ring)]
        cross = ax * by - bx * ay
        area += cross
        cx += (ax + bx) * cross
        cy += (ay + by) * cross
    area *= 0.5
    if area == 0:
        xs = [p[0] for p in ring]
        ys = [p[1] for p in ring]
        return (sum(xs) / len(xs), sum(ys) / len(ys))
    return (cx / (6 * area), cy / (6 * area))


def polygon_contains(outer: Ring, inner: Ring) -> bool:
    """判断 inner 是否整体落在 outer 内：inner 所有顶点都在 outer 中。

    对作业范围校验而言，顶点级包含已能覆盖范围线更正（新增潮池等）场景，
    且结论可解释、可在船上离线复核。
    """
    inner_ring = _as_ring(inner)
    return all(point_in_polygon(pt, outer) for pt in inner_ring)
