"""Build a private ARM64 app using the prepared disc revision."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import zipfile

from third_party_notices import write_notices
from build_video_deps import build as build_video_deps

ROOT = Path(__file__).resolve().parents[1]


def run(*args):
    subprocess.run(args, check=True)


def package_ios(bundle, work, adhoc=False):
    suffix = "sideload" if adhoc else "unsigned"
    out = work / f"NFS-PS3-Recomps-development-{suffix}.ipa"
    with tempfile.TemporaryDirectory(dir=work) as temporary:
        app = Path(temporary) / "Payload/NFSPS3.app"
        # The whole bundle, so resource folders such as the launcher's
        # PS3Dashboard come along. The old signature is not carried over.
        shutil.copytree(bundle, app, ignore=shutil.ignore_patterns("_CodeSignature", "embedded.mobileprovision"))
        for name in ("Info.plist", "NFSPS3", "PS3Dashboard/index.html"):
            if not (app / name).is_file():
                raise ValueError(f"The app bundle has no {name}.")
        run("strip", "-x", app / "NFSPS3")
        if subprocess.run(["codesign", "-d", app / "NFSPS3"], capture_output=True).returncode == 0:
            run("codesign", "--remove-signature", app / "NFSPS3")
        if adhoc:
            run("codesign", "--force", "--sign", "-", "--timestamp=none", "--entitlements",
                ROOT / "apple/NFSPS3.entitlements", app)
            run("codesign", "--verify", "--strict", app)
        elif subprocess.run(["codesign", "-d", app / "NFSPS3"], capture_output=True).returncode == 0:
            raise ValueError("Packaged executable is still signed.")
        archive = Path(temporary) / "release.ipa"
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            for file in sorted(app.rglob("*")):
                if file.is_file():
                    z.write(file, file.relative_to(temporary))
        os.replace(archive, out)
    print(out)


def build(args):
    work = args.private_build.resolve()
    if work.is_relative_to(ROOT) or ROOT.is_relative_to(work):
        raise ValueError("Choose a private build directory outside the source tree.")
    sdk = args.sdk
    prefix = args.deps.resolve() / sdk
    build_dir = work / ("app-" + sdk)
    video_prefix = build_video_deps(args.deps.resolve(), sdk, args.jobs)
    write_notices(args.fork.resolve(), args.deps.resolve(), build_dir/"THIRD_PARTY_NOTICES.txt")
    sysroot = subprocess.check_output(["xcrun", "--sdk", sdk, "--show-sdk-path"], text=True).strip()
    flags = ["-DCMAKE_SYSTEM_NAME=iOS", "-DCMAKE_OSX_DEPLOYMENT_TARGET=16.0"] if sdk != "macosx" else ["-DCMAKE_OSX_DEPLOYMENT_TARGET=13.0"]
    shader_flags = ["-DCMAKE_DISABLE_FIND_PACKAGE_PkgConfig=TRUE",
                    f"-DSPVC_LIB={prefix}/lib/libspirv-cross-c.a",
                    f"-DSPVC_INC_DIR={prefix}/include/spirv_cross"]
    for part in ("msl", "glsl", "hlsl", "cpp", "reflect", "util", "core"):
        shader_flags.append(f"-DSPVC_PART_{part}={prefix}/lib/libspirv-cross-{part}.a")
    extra = ";".join(str(path.resolve()) for path in args.also)
    run("cmake", "-S", ROOT, "-B", build_dir, "-G", "Ninja", *flags, *shader_flags,
        "-DCMAKE_BUILD_TYPE=Release", "-DCMAKE_OSX_ARCHITECTURES=arm64", f"-DCMAKE_OSX_SYSROOT={sysroot}",
        "-DCMAKE_FIND_ROOT_PATH_MODE_PACKAGE=BOTH", f"-DCMAKE_PREFIX_PATH={prefix}", "-DCMAKE_C_FLAGS_RELEASE=-O2 -DNDEBUG",
        "-DCMAKE_CXX_FLAGS_RELEASE=-O2 -DNDEBUG", f"-DINFAMOUS_FORK={args.fork.resolve()}", f"-DPRIVATE_BUILD={work}", f"-DOTHER_BUILDS={extra}", f"-DNFS_VIDEO_PREFIX={video_prefix}")
    run("cmake", "--build", build_dir, "--target", "MyGameRecomp", "--parallel", str(args.jobs))
    bundle = build_dir / "app/NFSPS3.app"
    if sdk == "iphoneos":
        package_ios(bundle, work)
        if args.sideload:
            package_ios(bundle, work, adhoc=True)
    else:
        run("codesign", "--force", "--sign", "-", bundle)
        print(bundle)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("private_build", type=Path)
    parser.add_argument("--sdk", choices=["iphoneos","iphonesimulator","macosx"], required=True)
    parser.add_argument("--fork", type=Path, required=True)
    parser.add_argument("--deps", type=Path, required=True)
    parser.add_argument("--also",type=Path,action="append",default=[])
    parser.add_argument("--sideload", action="store_true",
                        help="Also produce the inFAMOUS-style IPA with ad-hoc memory entitlements.")
    parser.add_argument("--jobs", type=int, default=6)
    build(parser.parse_args())
