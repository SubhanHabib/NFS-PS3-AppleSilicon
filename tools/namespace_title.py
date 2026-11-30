"""Namespace static translations so multiple PS3 address spaces can share one executable."""
import gzip
from pathlib import Path
import re
SYMBOL = re.compile(r"\b(func_[a-fA-F0-9]{8}|function_table|function_table_count)\b")
SUFFIXES = (".h", ".cpp", ".c")


def lifted_sources(sources):
    """Map each lifted file name to its path. A file may be kept gzipped (name.cpp.gz) to save disk."""
    found = {}
    for path in sources.iterdir():
        name = path.name[:-3] if path.name.endswith(".gz") else path.name
        if Path(name).suffix not in SUFFIXES:
            continue
        if name in found:
            raise ValueError(f"Both {name} and {name}.gz are in {sources}.")
        found[name] = path
    return found


def namespace(work, slug):
    target = work/"title-ppu"
    target.mkdir(exist_ok=True)
    sources = lifted_sources(work / "ppu")
    for existing in target.glob("ppu_recomp_*.cpp"):
        if existing.name not in sources:
            existing.unlink()
    for name, source in sources.items():
        path = target/name
        if path.exists() and path.stat().st_mtime_ns >= source.stat().st_mtime_ns:
            continue
        text = gzip.decompress(source.read_bytes()).decode() if source.suffix == ".gz" else source.read_text()
        code = SYMBOL.sub(lambda m:slug+"_"+m[1], text)
        # Ensure vector helpers see this title's generated header via the source TU.
        code = code.replace('#include "VectorOps.h"', '#include "ppu_recomp.h"\n#include "VectorOps.h"')
        path.write_text(code)
