"""Service facade assembling the backend modules for callers and the WebUI."""
from __future__ import annotations  # keep annotations as postponed strings

from importlib import import_module as _import_module

# Keep this order: later modules intentionally shadow names from earlier ones.
_SERVICE_MODULES = (
    'common',
    'env',
    'solve',
    'artifacts',
    'mesh',
)


def _exported_names(module):
    declared = getattr(module, '__all__', None)
    if declared is not None:
        return list(declared)
    return [key for key in vars(module) if not key.startswith('_')]


def _assemble_facade():
    namespace = globals()
    for relative_name in _SERVICE_MODULES:
        module = _import_module(f'{__name__}.{relative_name}')
        for public_name in _exported_names(module):
            namespace[public_name] = getattr(module, public_name)
    solve_module = _import_module(f'{__name__}.solve')
    namespace['_extract_forces'] = solve_module._extract_forces


_assemble_facade()
del _assemble_facade
del _import_module, _exported_names, _SERVICE_MODULES
