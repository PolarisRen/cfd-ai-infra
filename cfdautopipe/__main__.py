"""Support running the package as ``python -m cfdautopipe``."""
from cfdautopipe import cli as _cli

main = _cli.main

if __name__ == '__main__':
    status = main()
    raise SystemExit(status)
