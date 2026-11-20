"""Namespace static translations so multiple PS3 address spaces can share one executable."""
from pathlib import Path
import re
SYMBOL = re.compile(r"\b(func_[a-fA-F0-9]{8}|function_table|function_table_count)\b")


def namespace(work, slug):
    target = work/"title-ppu"
    target.mkdir(exist_ok=True)
    sources = work / "ppu"
    for existing in target.glob("ppu_recomp_*.cpp"):
        if not (sources / existing.name).exists():
            existing.unlink()
    for source in sources.iterdir():
        if source.suffix not in (".h",".cpp",".c"):
            continue
        path = target/source.name
        if path.exists() and path.stat().st_mtime_ns >= source.stat().st_mtime_ns:
            continue
        code = SYMBOL.sub(lambda m:slug+"_"+m[1], source.read_text())
        # Ensure vector helpers see this title's generated header via the source TU.
        code = code.replace('#include "VectorOps.h"', '#include "ppu_recomp.h"\n#include "VectorOps.h"')
        path.write_text(code)
