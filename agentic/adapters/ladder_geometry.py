"""Metric algorithms from LADDER (MIT, INSAIT). See THIRD_PARTY_NOTICES."""

from typing import Dict, List, Tuple

import numpy as np

MIN_POINTS = 12
_EXTENT_PERCENTILE = 2.0
_BLOB_CELL_M = 0.012


def nearest_blob(points_m: np.ndarray, seed_xy: np.ndarray) -> np.ndarray:
    if points_m.shape[0] < MIN_POINTS:
        return points_m
    cells = np.floor(points_m[:, :2] / _BLOB_CELL_M).astype(np.int64)
    members: Dict[Tuple[int, int], List[int]] = {}
    for index, cell in enumerate(map(tuple, cells)):
        members.setdefault(cell, []).append(index)

    def _distance_to_seed(cell: Tuple[int, int]) -> float:
        centre = (np.array(cell) + 0.5) * _BLOB_CELL_M
        return float(np.hypot(centre[0] - seed_xy[0], centre[1] - seed_xy[1]))

    seed_cell = min(members, key=_distance_to_seed)
    seen = {seed_cell}
    frontier = [seed_cell]
    while frontier:
        cx, cy = frontier.pop()
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                neighbour = (cx + dx, cy + dy)
                if neighbour in members and neighbour not in seen:
                    seen.add(neighbour)
                    frontier.append(neighbour)
    return points_m[np.concatenate([members[c] for c in seen])]


def fit_box(points_m: np.ndarray, support_z: float) -> Tuple[np.ndarray, np.ndarray, float]:
    xy = points_m[:, :2]
    centred = xy - xy.mean(axis=0)
    _, _, axes = np.linalg.svd(centred, full_matrices=False)
    yaw = float(np.arctan2(axes[0, 1], axes[0, 0]))
    rotated = centred @ np.array([[np.cos(yaw), np.sin(yaw)], [-np.sin(yaw), np.cos(yaw)]]).T
    low_xy = np.percentile(rotated, _EXTENT_PERCENTILE, axis=0)
    high_xy = np.percentile(rotated, 100.0 - _EXTENT_PERCENTILE, axis=0)
    top = float(np.percentile(points_m[:, 2], 90))
    centre_xy = xy.mean(axis=0) + np.array(
        [
            np.cos(yaw) * (low_xy[0] + high_xy[0]) / 2 - np.sin(yaw) * (low_xy[1] + high_xy[1]) / 2,
            np.sin(yaw) * (low_xy[0] + high_xy[0]) / 2 + np.cos(yaw) * (low_xy[1] + high_xy[1]) / 2,
        ]
    )
    extent = np.array([high_xy[0] - low_xy[0], high_xy[1] - low_xy[1], max(top - support_z, 1e-3)])
    if extent[1] > extent[0]:
        extent = np.array([extent[1], extent[0], extent[2]])
        yaw += np.pi / 2
    yaw = float((yaw + np.pi / 2) % np.pi - np.pi / 2)
    return np.array([centre_xy[0], centre_xy[1], 0.5 * (top + support_z)]), extent, yaw


import dataclasses
import math
from typing import List, Tuple

import numpy as np

MIN_COLUMN_POINTS = 3


@dataclasses.dataclass(frozen=True)
class Detection:
    name: str
    center_m: np.ndarray
    extent_m: np.ndarray
    yaw_rad: float
    top_m: float
    points_m: np.ndarray

    def grip_point_m(self, max_width_m: float, samples: int = 5) -> Tuple[np.ndarray, float]:
        along = np.array([math.cos(self.yaw_rad), math.sin(self.yaw_rad)])
        sections = self.cross_section_m(samples)
        step = float(self.extent_m[0]) / samples
        best, best_width = 0.0, -1.0
        for index, (width, _) in enumerate(sections):
            if width <= 0.0 or width > max_width_m:
                continue
            if width > best_width:
                best_width = width
                best = -0.5 * float(self.extent_m[0]) + (index + 0.5) * step
        if best_width <= 0.0:
            return self.center_m[:2], 0.0
        return self.center_m[:2] + best * along, best_width

    def cross_section_m(self, samples: int = 5) -> List[Tuple[float, float]]:
        along = np.array([math.cos(self.yaw_rad), math.sin(self.yaw_rad)])
        across = np.array([-along[1], along[0]])
        t = (self.points_m[:, :2] - self.center_m[:2]) @ along
        step = float(self.extent_m[0]) / samples
        out: List[Tuple[float, float]] = []
        for i in range(samples):
            low = -0.5 * float(self.extent_m[0]) + i * step
            slab = self.points_m[(t >= low) & (t < low + step)]
            if slab.shape[0] < MIN_COLUMN_POINTS:
                out.append((0.0, 0.0))
                continue
            sides = np.percentile((slab[:, :2] - self.center_m[:2]) @ across,[3,97])
            w = float(sides[1]-sides[0])
            out.append(
                (w, float(np.percentile(slab[:, 2], 90)) - self.center_m[2] + 0.5 * float(self.extent_m[2]))
            )
        return out

    def foot_near(self, point_xy: np.ndarray, radius_m: float) -> float:
        near = self._near(point_xy, radius_m)
        points = near if near.shape[0] >= MIN_COLUMN_POINTS else self.points_m
        return float(np.percentile(points[:, 2], 2))

    def top_near(self, point_xy: np.ndarray, radius_m: float) -> float:
        near = self._near(point_xy, radius_m)
        return float(np.percentile(near[:, 2], 90)) if near.shape[0] >= MIN_COLUMN_POINTS else self.top_m

    def _near(self, point_xy: np.ndarray, radius_m: float) -> np.ndarray:
        return self.points_m[np.linalg.norm(self.points_m[:, :2] - point_xy, axis=1) < radius_m]


from typing import Tuple

import numpy as np



COLUMN_FLOOR_M = 0.02
LIFT_M = 0.10
MIN_ABOVE_SUPPORT_M = 0.004
PLACE_CLEARANCE_M = 0.02

_GRASP_HEIGHT_FRACTION = 0.5
_MIN_REACH_PRECISION_M = 0.003
_REACH_FRACTION = 0.2
_GRASP_BAND_FRACTION = 0.2
_RELEASE_GRID = 5


def column_radius(width_m: float) -> float:
    return max(0.5 * width_m, COLUMN_FLOOR_M)


def grasp_height(detection: Detection, grasp_xy: np.ndarray, width_m: float, support_z: float) -> float:
    radius = column_radius(width_m)
    local_top = detection.top_near(grasp_xy, radius)
    near = detection._near(grasp_xy,radius)
    if len(near)>=24:
        across=np.array([-math.sin(detection.yaw_rad),math.cos(detection.yaw_rad)])
        offsets=(near[:,:2]-grasp_xy)@across
        faces=[near[offsets<=np.percentile(offsets,20),2],near[offsets>=np.percentile(offsets,80),2]]
        low=max(support_z+MIN_ABOVE_SUPPORT_M,*(np.percentile(face,10) for face in faces))
        high=min(np.percentile(face,90) for face in faces)
        if high-low>=MIN_ABOVE_SUPPORT_M:
            return float(.5*(low+high))
    return max(
        support_z + MIN_ABOVE_SUPPORT_M,
        support_z + _GRASP_HEIGHT_FRACTION * (local_top - support_z),
        min(detection.foot_near(grasp_xy, radius), local_top - MIN_ABOVE_SUPPORT_M),
    )


def reach_windows(width_m: float, local_top_m: float, support_z: float) -> Tuple[float, float]:
    return (
        max(_MIN_REACH_PRECISION_M, _REACH_FRACTION * width_m),
        max(_MIN_REACH_PRECISION_M, _GRASP_BAND_FRACTION * (local_top_m - support_z)),
    )


def grasp_sections(obj, support, jaw_span, scene_points, resolution=.005, samples=9):
    """Rank opposing contact bands on the observed surface under TCP position uncertainty."""
    from scipy.spatial import cKDTree
    points=obj.points_m
    along=np.array([np.cos(obj.yaw_rad),np.sin(obj.yaw_rad)])
    across=np.array([-along[1],along[0]])
    offsets=points[:,:2]-obj.center_m[:2]
    t,s=offsets@along,offsets@across
    # Voxelized surface centroid limits perspective sampling bias. It is a proxy for mass.
    surface=np.unique(np.round(points/resolution),axis=0)*resolution
    centroid=surface.mean(axis=0)
    tree=cKDTree(points)
    _,near=tree.query(points,k=min(12,len(points)))
    patch=points[near]-points[near].mean(axis=1,keepdims=True)
    _,vectors=np.linalg.eigh(patch.transpose(0,2,1)@patch)
    alignment=np.abs(vectors[:,:2,0]@across)
    span=obj.extent_m[0]
    band=max(span/samples,2*resolution)
    foreground=scene_points[scene_points[:,2]>support+resolution]
    choices=[]
    for index,fraction in enumerate((np.arange(samples)+.5)/samples-.5):
        centre=fraction*span
        slab=np.abs(t-centre)<=band/2
        if slab.sum()<12:continue
        left,right=np.percentile(s[slab],[3,97])
        width=float(right-left)
        if width<=0 or width+2*resolution>jaw_span:continue
        xy=obj.center_m[:2]+centre*along+(left+right)/2*across
        floor,top=np.percentile(points[slab,2],[8,92])
        height=max(0.,top-support)
        z=max(support+MIN_ABOVE_SUPPORT_M,min(grasp_height(obj,xy,width,support),top))
        if z>top or height<=MIN_ABOVE_SUPPORT_M:continue
        normals=[]
        for edge in (left,right):
            face=slab & (np.abs(s-edge)<=min(width*.30,resolution))
            normals.append(float(np.mean(alignment[face]>=np.cos(np.deg2rad(35)))) if face.any() else 0.)
        # GPD-style opposite extremal bands; single-view normals do not certify friction.
        opposed=min(normals)
        margins=[]
        for shift in (-resolution,0.,resolution):
            near_band=np.abs(t-centre-shift)<=band/2
            if near_band.sum()<6:
                margins.append(0.)
                continue
            lo,hi=np.percentile(s[near_band],[3,97])
            margins.append(max(0.,min(hi-lo,jaw_span-hi+lo,top-support,top-z+resolution)))
        robust=float(np.clip(min(margins)/(2*resolution),0,1))
        # Check outer finger approach corridors against visible surfaces. The final
        # closing interval may intersect the payload. Unseen voxels remain unknown.
        off=foreground[:,:2]-xy
        outer=np.abs(off@across)
        corridor=(np.abs(off@along)<band/2)&(outer>jaw_span/2)&(outer<jaw_span/2+resolution)&(foreground[:,2]>=z)
        if corridor.sum()>=3:continue
        lever=float(np.linalg.norm(centroid[:2]-xy))
        balance=1/(1+lever/max(width,resolution))
        thickness=min(1.,max(0.,top-floor)/(2*resolution))
        score=robust*(.40+.25*opposed+.15*thickness+.20*balance)
        choices.append(dict(section_index=index,axis_fraction=float(fraction),position_m=[*xy,z],
                            width_m=width,visible_thickness_m=float(top-floor),score=float(score),
                            opposing_normal_support=opposed,perturbation_margin_m=min(margins),
                            centroid_lever_m=lever,support_clearance_m=float(z-support)))
    return sorted(choices,key=lambda c:(-c['score'],c['section_index']))


def release_point(scene, destination: Detection, held_xy_m: np.ndarray) -> np.ndarray:
    radius = 0.5 * float(np.min(held_xy_m))
    reach = np.maximum(0.5 * destination.extent_m[:2] - radius, 0.0)
    steps = np.linspace(-1.0, 1.0, _RELEASE_GRID)
    offsets = np.stack(np.meshgrid(steps, steps, indexing="xy"), axis=-1).reshape(-1, 2)
    candidates = destination.center_m[:2] + offsets * reach
    measured = scene.column_top(candidates, max(radius, PLACE_CLEARANCE_M), float("nan"))
    tops = np.where(np.isnan(measured), destination.top_m, measured)
    # Rank by what is PILED above the destination's own median column, not by absolute height: an
    # unseen column has no right height, and filling to the destination top breaks every bin.
    level = float(np.nanmedian(measured)) if np.isfinite(measured).any() else destination.top_m
    piled = np.maximum(measured - level, 0.0)
    rung = np.round(np.where(np.isnan(piled), 0.0, piled) / PLACE_CLEARANCE_M)
    centred = np.linalg.norm(candidates - destination.center_m[:2], axis=1)
    best = int(np.lexsort((centred, rung))[0])
    return np.array([candidates[best][0], candidates[best][1], tops[best]])
