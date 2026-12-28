"""Rigid contact proxies derived from the current solid, in model millimetres."""
from __future__ import annotations

import math
from xml.etree import ElementTree as ET

import numpy as np


def _vector(values):
    return ' '.join(map(str, values))


def _convex_cells(triangles):
    """Join adjacent CCW triangles only when their union remains convex."""
    cells = {}
    edges = {}
    for index, triangle in enumerate(triangles):
        ring = list(map(tuple, triangle))
        while True:
            for i, a in enumerate(ring):
                b = ring[i-1]
                other = edges.get((a, b))
                if other is None:
                    continue
                old = cells[other]
                j = old.index(b)
                candidate = ring[i:] + ring[:i] + (old[j:] + old[:j])[1:-1]
                if len(candidate) > 32:
                    continue
                def turn(p, q, r):
                    return (q[0]-p[0])*(r[1]-q[1]) - (q[1]-p[1])*(r[0]-q[0])
                if any(turn(candidate[k-2], candidate[k-1], pt) < 0 for k, pt in enumerate(candidate)):
                    continue
                for k, pt in enumerate(old):
                    del edges[old[k-1], pt]
                del cells[other]
                ring = candidate
                break
            else:
                break
        cells[index] = ring
        for i, a in enumerate(ring):
            edges[ring[i-1], a] = index
    return list(cells.values())


def _prisms(shape, spans):
    """Recognize straight extrusions from paired rims and parallel side walls."""
    mesh = shape.mesh(min(0.02, min(spans) / 100))
    xyz = np.asarray(mesh['vertices'], dtype=float).reshape(-1, 3)
    faces = np.asarray(mesh['triangles']).reshape(-1, 3)
    for axis in (2, 0, 1):
        points = np.roll(xyz, 2-axis, axis=1)
        lo, hi = points[:, 2].min(), points[:, 2].max()
        bottom = np.abs(points[:, 2]-lo) < 1e-7
        top = np.abs(points[:, 2]-hi) < 1e-7
        if not (top | bottom).all() or hi-lo < 1e-6:
            continue
        caps = bottom[faces].all(axis=1)
        walls = faces[~(caps | top[faces].all(axis=1))]
        if not len(walls) or not caps.any():
            continue
        xy = np.round(points[:, :2], 9)
        # Every side triangle must have a pair of vertically aligned vertices.
        side = xy[walls]
        if not (side == np.roll(side, 1, axis=1)).all(axis=2).any(axis=1).all():
            continue
        triangles = xy[faces[caps]]
        a = triangles[:, 1] - triangles[:, 0]
        b = triangles[:, 2] - triangles[:, 0]
        cross = a[:, 0]*b[:, 1] - a[:, 1]*b[:, 0]
        triangles[cross < 0] = triangles[cross < 0, ::-1]
        if not math.isclose(abs(cross).sum() * (hi-lo)/2, shape.volume, rel_tol=0.01):
            continue
        pieces = []
        for cell in _convex_cells(triangles[abs(cross) > 1e-12]):
            vertices = np.array([(x, y, z) for z in (lo, hi) for x, y in cell])
            pieces.append(np.roll(vertices, axis-2, axis=1))
        if 0 < len(pieces) <= 512:
            return pieces
    return []


def append_proxies(root, body, world, parts, motion, drive):
    asset = ET.SubElement(root, 'asset')
    boxes, proxies = {}, {}
    for index, name in enumerate((motion.part, *motion.obstacles)):
        shape = parts[name]
        bounds = np.array(shape.bbox).reshape(2, 3)
        spans = bounds[1]-bounds[0]
        center = bounds.mean(axis=0)
        boxes[name] = {'size_mm': spans.tolist(), 'center_mm': center.tolist()}
        moving = name == motion.part
        parent = body if moving else world
        common = {'solref': '0.004 1'}
        if moving:
            common['mass'] = str(drive.mass)
        if shape.topology['faces'] == 3 and math.isclose(spans[0], spans[1], rel_tol=1e-7) and math.isclose(
                shape.volume, math.pi * spans[0]**2 * spans[2]/4, rel_tol=1e-6):
            ET.SubElement(parent, 'geom', type='cylinder', pos=_vector(center/1000),
                          size=_vector(spans[[0, 2]]/2000), **common)
            proxies[name] = {'type': 'cylinder'}
            continue
        box = math.isclose(shape.volume, float(np.prod(spans)), rel_tol=1e-6)
        cells = [] if box else _prisms(shape, spans)
        if not cells:
            if not box and drive.proxy == 'strict':
                raise ValueError(f'{name}: cannot construct a supported rigid proxy')
            ET.SubElement(parent, 'geom', type='box', pos=_vector(center/1000),
                          size=_vector(spans/2000), **common)
            proxies[name] = {'type': 'box' if box else 'aabb-fallback'}
            continue
        if moving:
            # MuJoCo integrates the convex volumes at uniform density. Rescale
            # the complete moving body to its declared mass, not each piece.
            common.pop('mass')
            common['density'] = '1000'
        for j, points in enumerate(cells):
            key = f'cell_{index}_{j}'
            ET.SubElement(asset, 'mesh', name=key, vertex=_vector(points.ravel()/1000))
            ET.SubElement(parent, 'geom', type='mesh', mesh=key, **common)
        proxies[name] = {'type': 'compound', 'pieces': len(cells)}
    return {'boxes': boxes, 'proxies': proxies,
            'proxy': 'AABB fallback' if any(p['type']=='aabb-fallback' for p in proxies.values()) else 'compound/primitive'}
