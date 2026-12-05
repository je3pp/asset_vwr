"""Entry point for ``python -m asset_vwr`` and for the .pyz zipapp.

``python -m asset_vwr [viewer options]``      -> start the viewer
``python -m asset_vwr collect [options]``     -> run the collector once
"""
import sys


def main() -> None:
    if len(sys.argv) > 1 and sys.argv[1] == "collect":
        from .collector import main as collect_main

        sys.exit(collect_main(sys.argv[2:]))
    from .cli import main as view_main

    sys.exit(view_main(sys.argv[1:]))


if __name__ == "__main__":
    main()
