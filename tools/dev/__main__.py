from pathlib import Path

from app import main
from tools.dev.terminal import DevVoxRelay, development_app

if __name__ == "__main__":
    main(development_app(Path(__file__).resolve().parents[2]), DevVoxRelay)
