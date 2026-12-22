"""Development/testing namespace for CFDAutoPipe.

Only explicit development features (fake solver/evaluator fixtures) live here.
Production modules must never import this package unless the fake backend was
explicitly selected (see :mod:`cfdautopipe.solver_backend`).
"""
