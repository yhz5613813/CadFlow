"""Boundary-jet preserving variational fairing of polynomial Bézier patches."""
from __future__ import annotations

from dataclasses import dataclass
from math import comb, factorial, isfinite

import numpy as np


@dataclass(frozen=True)
class FairingResult:
    poles: np.ndarray
    energy_before: float
    energy_after: float
    displacement_bound: float
    locked_rows: int


def _basis(degree, derivative, sites):
    """Bernstein derivatives at Gauss nodes, columns indexed by original pole."""
    n = degree - derivative
    values = np.column_stack([comb(n, j) * sites**j * (1-sites)**(n-j) for j in range(n+1)])
    return (factorial(degree) / factorial(n)) * values @ np.diff(np.eye(degree+1), n=derivative, axis=0)


def fair_bezier_net(points, *, max_deviation: float, preserve: int = 2,
                    strength: float = 1.0) -> FairingResult:
    """Reduce squared third partials on the unit parameter square.

    Freeze the first and last preserve+1 pole rows in both directions. Each
    boundary retains its derivatives through the specified order. The convex
    hull property bounds deviation everywhere, not only at the audit samples.
    Polynomial tensor products only: not rational or trimmed patches.
    """
    net = np.asarray(points, dtype=float)
    if net.ndim != 3 or net.shape[2] != 3 or not np.isfinite(net).all():
        raise ValueError('expected a finite U by V by 3 control net')
    if type(preserve) is not int or not 0 <= preserve <= 3:
        raise ValueError('preserve must be an integer from 0 to 3')
    if not isfinite(max_deviation) or max_deviation < 0 or not isfinite(strength) or strength <= 0:
        raise ValueError('expected nonnegative max_deviation and positive strength')
    nu, nv = net.shape[:2]
    lock = preserve + 1
    if min(nu, nv) < max(4, 2*lock+1) or max(nu, nv) > 26:
        raise ValueError('need 4–26 poles per direction and a free interior after locking')

    def gram_matrices(n):
        # n-point Gauss integrates degree 2(n-1) exactly up to floating point.
        x, w = np.polynomial.legendre.leggauss(n)
        for d in range(4):
            b = _basis(n-1, d, (x+1)/2)
            yield (b.T * (w/2)) @ b

    u, v = list(gram_matrices(nu)), list(gram_matrices(nv))
    penalty = sum(comb(3,d)*np.kron(u[d], v[3-d]) for d in range(4))
    penalty /= np.max(np.diag(penalty))
    free = np.arange(nu*nv).reshape(nu,nv)[lock:-lock,lock:-lock].ravel()
    # Centering prevents large world translations contaminating the derivative energy.
    flat = net.reshape(-1,3)
    original = flat-flat.mean(axis=0)
    system = penalty[np.ix_(free, free)] + np.eye(len(free))/strength
    delta = np.linalg.solve(system, -(penalty[free] @ original))
    largest = float(np.max(np.linalg.norm(delta, axis=1)))
    if largest > max_deviation:
        delta *= max_deviation / largest
    updated = flat.copy()
    updated[free] += delta
    def energy(x):
        centered = x-x.mean(axis=0)
        return max(0.0, float(np.sum(centered * (penalty @ centered))))
    before, after = energy(flat), energy(updated)
    bound = float(np.max(np.linalg.norm(updated-flat, axis=1)))
    if not np.isfinite(updated).all() or not isfinite(after):
        raise ValueError('non-finite fairing result')
    if bound > max_deviation:
        # Enforce the bound after rounding to representable world coordinates.
        margin = np.spacing(max(1.0, float(np.abs(flat).max()))) * 4
        updated[free] = flat[free] + delta * (max(0.0, max_deviation-margin)/bound)
        bound = float(np.max(np.linalg.norm(updated-flat, axis=1)))
        after = energy(updated)
    if after > before or bound > max_deviation:
        updated, after, bound = flat.copy(), before, 0.0
    return FairingResult(updated.reshape(net.shape), before, after, bound, lock)
