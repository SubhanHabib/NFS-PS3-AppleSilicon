#!/usr/bin/env python3
"""Build a private iOS arm64 object archive from a PS3 JB folder or decrypted PPU ELF."""

import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def run(build, label, *command):
    log = build / (label + ".log")
    with log.open("w") as stream:
        result = subprocess.run(command, cwd=build, stdout=stream, stderr=subprocess.STDOUT,
                                env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    if result.returncode:
        raise RuntimeError(f"{label} failed. See {log}")


def prepare_elf(source, rpcs3, build):
    if source.is_dir():
        game = source if source.name == "PS3_GAME" else source / "PS3_GAME"
        source = game / "USRDIR" / "EBOOT.BIN"
        if not source.exists():
            source = source.with_name("EBOOT.elf")
    with source.open("rb") as stream:
        magic = stream.read(4)
    if magic == b"\x7fELF":
        private_elf = build / "EBOOT.elf"
        shutil.copyfile(source, private_elf)
        return private_elf
    if magic != b"SCE\0" or not rpcs3:
        raise ValueError("Provide a decrypted ELF or supply --rpcs3 for a retail EBOOT.BIN.")
    private_copy = build / "EBOOT.BIN"
    shutil.copyfile(source, private_copy)
    run(build, "prepare-elf", rpcs3.resolve(strict=True), "--headless", "--decrypt", private_copy)
    elf = private_copy.with_suffix(".elf")
    with elf.open("rb") as stream:
        if stream.read(4) != b"\x7fELF":
            raise ValueError("RPCS3 did not produce a valid ELF.")
    return elf


def translation_gaps(sources, marker):
    counts = Counter()
    for source in sources:
        with source.open() as stream:
            for line in stream:
                if marker in line:
                    mnemonic = line.partition(marker)[2].split()[0]
                    counts[mnemonic] += 1
    return ", ".join(f"{name} ({count})" for name, count in counts.most_common()) or "none reported"


def build_objects(args, build):
    sdk = args.ps3recomp.resolve(strict=True)
    elf = prepare_elf(args.game.resolve(strict=True), args.rpcs3, build)

    def tool(label, script, *arguments):
        run(build, label, sys.executable, sdk / "tools" / (script + ".py"), *arguments)

    tool("find", "find_functions", elf, "--json", "-o", "functions.json")
    tool("imports", "gen_imports", elf, "-o", "imports.json")
    run(build, "ppu", sys.executable, Path(__file__).with_name("lift_ppu.py").resolve(), build, sdk, elf)
    try:
        tool("spu-images", "extract_spu_images", elf, "-o", "images")
    except RuntimeError:
        # This toolkit also exits with status 1 after a successful empty scan.
        if (build / "spu-images.log").read_text().splitlines()[-1:] != ["No SPU images found."]:
            raise
    images = sorted((build / "images").glob("*.elf"))
    sdk_path = subprocess.check_output(["xcrun", "--sdk", "iphoneos", "--show-sdk-path"],
                                       text=True).strip()
    target = ["-target", "arm64-apple-ios16.0", "-isysroot", sdk_path, "-O0"]
    objects = []
    ppu_sources = sorted((build / "ppu").glob("*.cpp"))
    for src in ppu_sources:
        obj = build / (src.stem + ".o")
        run(build, src.stem, "xcrun", "--sdk", "iphoneos", "clang++", *target,
            "-std=c++20", "-c", src, "-o", obj)
        objects.append(obj)
    if not objects:
        raise RuntimeError("The PPU lifter produced no source chunks.")
    for index, image in enumerate(images):
        name = f"spu_{index}"
        dest = build / "spu" / name
        dest.mkdir(parents=True)
        tool(name + "-lift", "spu_lifter", "--auto-functions", image, "-o", dest,
             "--symbol-prefix", name + "_")
        obj = build / (name + ".o")
        run(build, name, "xcrun", "--sdk", "iphoneos", "clang", *target,
            "-I", sdk / "runtime/spu", "-I", sdk / "include", "-I", sdk / "third_party/sse2neon",
            "-c", dest / "spu_recomp.c", "-o", obj)
        objects.append(obj)
    archive = build / "libGuest-ios-arm64.a"
    run(build, "archive", "xcrun", "libtool", "-static", "-o", archive, *objects)

    imports = json.loads((build / "imports.json").read_text())
    print(f"PPU function candidates: {len(json.loads((build / 'functions.json').read_text()))}")
    print(f"PS3 imports: {len(imports)} across {len({entry['lib'] for entry in imports})} libraries")
    if args.compare_elf:
        tool("compare-imports", "gen_imports", args.compare_elf.resolve(strict=True), "-o", "compare.json")
        def signatures(rows):
            return {(row["lib"], row["nid"]) for row in rows}
        other = json.loads((build / "compare.json").read_text())
        print(f"Shared imports with comparison ELF: {len(signatures(imports) & signatures(other))}")
    print(f"Compiled {len(objects) - len(images)} PPU chunks and {len(images)} embedded SPU images.")
    print("Generated PPU placeholders:", translation_gaps(ppu_sources, "/* TODO: "))
    print("Generated SPU placeholders:", translation_gaps((build / "spu").glob("*/spu_recomp.c"), "/* TODO spu: "))
    print(f"Decrypted input ELF SHA-256: {hashlib.sha256(elf.read_bytes()).hexdigest()}")
    print(f"Private game-derived archive: {archive}")
    print(f"Check {build / 'ppu.log'} and the SPU lift logs for untranslated instructions.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("game", type=Path)
    parser.add_argument("--ps3recomp", required=True, type=Path, help="Path to the ps3recomp toolkit")
    parser.add_argument("--rpcs3", type=Path,
                        help="Path to the RPCS3 executable, for a retail SELF")
    parser.add_argument("--compare-elf", type=Path, help="Compare firmware imports with another decrypted ELF")
    args = parser.parse_args()
    private = Path.home() / "Library/Application Support/NFS PS3 Recomps/PrivateBuilds"
    private.mkdir(parents=True, exist_ok=True)
    build = Path(tempfile.mkdtemp(prefix="ios-", dir=private))
    print(f"Private work directory: {build}", flush=True)
    try:
        build_objects(args, build)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
