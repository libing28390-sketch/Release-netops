"""One-shot Blender orchestrator for Phase 0 library + Phase 1 hero GLBs, LODs, thumbnails & .blend gate."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_lib
import build_rack
import build_switches
import build_c9407r
import validate_blend
import common as C


def main() -> None:
    print("=== [1/5] Phase 0 Shared Blender Library ===")
    build_lib.main()
    print("=== [2/5] Rack 42U 600x1000 ===")
    build_rack.build_rack(export=True)
    print("=== [3/5] C9300-24P + NM FRUs + H3C S6850 ===")
    build_switches.main()
    print("=== [4/5] C9407R Empty Chassis + 6 Modular FRUs ===")
    build_c9407r.main()
    print("=== [5/5] Source .blend Validation Gate ===")
    validate_blend.main()
    print("=== Phase 0 + Phase 1 Blender Build Complete ===")


if __name__ == "__main__":
    main()
