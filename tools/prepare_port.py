"""Prepare private title inputs for the native multi-title app without editing the reference port."""
import argparse
import ctypes
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

from lower_vectors import lower
from titles import DISC_VERSIONS, TITLE_ALIASES, TITLES
from lift_spu_segments import lift
from namespace_title import namespace
from lift_overlays import lift_job_manager
from lift_job_binaries import lift_job_binaries

ROOT = Path(__file__).resolve().parents[1]
SELF_HASH = "07c98e0b0ebe6f0e28786f94804816a3687aab6afc86ef6f02c9e3632af477f8"
ELF_HASH = "43a4c91b8fd00c27062446553cd121478aebfc76d571ca3d60f8a1298fbb4575"


def prepare_spu(work, sdk, slug):
    # Generate in isolation. A failed lift must leave previously compiled images
    # intact, and re-running discovery should only recompile changed jobs.
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        stage = Path(tmp)
        (stage / "images").symlink_to(work / "images", target_is_directory=True)
        (stage / "EBOOT.elf").symlink_to(work / "EBOOT.elf")
        lift(stage, sdk, slug)
        # Resident image dispatch can select the SDK's register-cached twin.
        # Generate these before flat jobs, which supply their own overlay resolver.
        subprocess.run([sys.executable, sdk / "tools/spu_regcache.py", stage / "title-spu"], check=True)
        lift_job_manager(stage, sdk, slug)
        lift_job_binaries(stage, sdk, slug)
        source = stage / "title-spu"
        target = work / "title-spu"
        outputs = {path.relative_to(source) for path in source.rglob("*") if path.is_file()}
        for rel in sorted(outputs):
            src, dest = source / rel, target / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            if not dest.exists() or src.read_bytes() != dest.read_bytes():
                os.replace(src, dest)
        for dest in (*target.glob("*/spu_recomp.[ch]"), *target.glob("*/spu_recomp_rc.c")):
            if dest.relative_to(target) not in outputs:
                dest.unlink()


def prepare(work, fork, vault):
    if work.is_relative_to(ROOT) or ROOT.is_relative_to(work):
        raise ValueError("Private files must be kept outside the source repository.")
    self_hash = hashlib.sha256((work / "EBOOT.BIN").read_bytes()).hexdigest()
    slug = next((k for k,row in TITLES.items() if row[2] == self_hash), None)
    if not slug:
        raise ValueError("Unsupported EBOOT.BIN revision.")
    title, title_id, _, elf_hash = TITLES[slug]
    for filename, digest in [("EBOOT.BIN", self_hash), ("EBOOT.elf", elf_hash)]:
        if hashlib.sha256((work / filename).read_bytes()).hexdigest() != digest:
            raise ValueError(f"Unsupported {filename}. Wrong revision for {title_id}.")
    dest = work / "port-import"
    dest.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        source = Path(tmp)
        for name in ("disc_import.c", "disc_import.h"):
            shutil.copyfile(fork / "infamous-recomp/import" / name, source / name)
        subprocess.run(["patch", "-s", "-p0", "-i", ROOT / "tools/patches/prostreet-import.patch"], cwd=source, check=True)
        for name in ("disc_import.c", "disc_import.h"):
            p = source / name
            text = p.read_text().replace("BLES00175",title_id).replace("ProStreet",title)
            text = text.replace(SELF_HASH,self_hash).replace(ELF_HASH,elf_hash)
            text = text.replace("the European disc", "the US disc" if slug == "carbon" else "the European disc")
            version = DISC_VERSIONS.get(slug, "01.00")
            text = text.replace('"01.00"', f'"{version}"').replace("version 01.00", f"version {version}")
            alias = TITLE_ALIASES.get(slug)
            check = "strcmp(info->title_id, DI_TITLE_ID) != 0 ||"
            if alias and name == "disc_import.c":
                if check not in text:
                    raise RuntimeError("disc_import.c: title check not found for the alias.")
                text = text.replace(check, f'(strcmp(info->title_id, DI_TITLE_ID) != 0 && '
                                           f'strcmp(info->title_id, "{alias}") != 0) ||')
            p.write_text(text)
        lib = source / "import.dylib"
        subprocess.run(["xcrun", "--sdk", "macosx", "clang", "-dynamiclib", source / "disc_import.c",
                        "-framework", "CoreFoundation", "-lz", "-o", lib], check=True)
        # Derive the single-disc metadata needed by the on-device importer. Never write
        # the platform-wide key into the project, logs or app.
        c = ctypes.CDLL(str(lib))
        data = (work / "EBOOT.BIN").read_bytes()
        rev = int.from_bytes(data[8:10], "big")
        app_keys = vault.read_text().split("void KeyVault::LoadSelfAPPKeys()", 1)[1].split("\n}", 1)[0]
        candidates = re.findall(r'0x([\dA-Fa-f]+),\s*KEY_APP,\s*"([\dA-Fa-f]{64})",\s*"([\dA-Fa-f]{32})"', app_keys)
        error = ctypes.create_string_buffer(512)
        key, iv = (ctypes.create_string_buffer(16) for _ in range(2))
        for revision, erk, riv in candidates:
            if int(revision, 16) != rev:
                continue
            if c.di_self_meta_key(os.fsencode(work / "EBOOT.BIN"), bytes.fromhex(erk),
                                  bytes.fromhex(riv), key, iv, error, len(error)) == 0:
                break
        else:
            raise RuntimeError("Could not derive the metadata for this EBOOT.")
        check = source / "imported.elf"
        if c.di_self_to_elf(os.fsencode(work / "EBOOT.BIN"), os.fsencode(check), key, iv, error, len(error)):
            raise RuntimeError(error.value.decode())
        if hashlib.sha256(check.read_bytes()).hexdigest() != elf_hash:
            raise ValueError("On-device importer disagrees with the reference ELF.")
        with (source / "eboot_key.h").open("w") as output:
            for name, value in [("k_eboot_meta_key", key.raw), ("k_eboot_meta_iv", iv.raw)]:
                output.write(f"static const unsigned char {name}[16] = {{" + ",".join(map(str, value)) + "};\n")
        for name in ("eboot_key.h", "disc_import.c", "disc_import.h"):
            path = dest / name
            if not path.exists() or path.read_bytes() != (source / name).read_bytes():
                os.replace(source / name, path)
    namespace(work, slug)
    lower(work / "title-ppu")
    prepare_spu(work, fork / "ps3recomp", slug)
    (work / "title.txt").write_text(slug + "\n")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("private_build", type=Path)
    parser.add_argument("infamous_fork", type=Path)
    parser.add_argument("rpcs3_key_vault", type=Path, help="rpcs3/Crypto/key_vault.cpp from RPCS3")
    args = parser.parse_args()
    prepare(args.private_build.resolve(), args.infamous_fork.resolve(), args.rpcs3_key_vault.resolve())
