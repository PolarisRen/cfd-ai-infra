'''Three-dimensional direction helpers for boundary-condition setup.

The routines are pure Python and independent of Fluent.  Rotations use the
Rodrigues formula so callers can supply any freestream vector and any axis.
'''
from __future__ import annotations  # keep annotations as postponed strings

from math import cos as _cos, radians as _radians, sin as _sin, sqrt as _sqrt
from typing import (
    Iterable,
    List,
)


def _normalised(values: Iterable[float]) -> List[float]:
    components = [float(item) for item in values]
    if len(components) != 3:
        raise ValueError('expected a 3-component vector')
    magnitude = _sqrt(
        components[0] * components[0]
        + components[1] * components[1]
        + components[2] * components[2]
    )
    if magnitude <= 0.0:
        raise ValueError('vector must be non-zero')
    return [item / magnitude for item in components]


def rotate_direction(
    base: Iterable[float],
    angle_deg: float,
    axis: Iterable[float] = (0.0, 0.0, 1.0),
) -> List[float]:
    """Rotate a direction vector about an arbitrary axis; return unit length."""
    vx, vy, vz = _normalised(base)
    kx, ky, kz = _normalised(axis)
    theta = _radians(float(angle_deg))
    c = _cos(theta)
    s = _sin(theta)
    t = 1.0 - c
    projection = kx * vx + ky * vy + kz * vz

    # k x v
    cross_x = ky * vz - kz * vy
    cross_y = kz * vx - kx * vz
    cross_z = kx * vy - ky * vx

    rx = vx * c + cross_x * s + kx * projection * t
    ry = vy * c + cross_y * s + ky * projection * t
    rz = vz * c + cross_z * s + kz * projection * t
    return _normalised((rx, ry, rz))
