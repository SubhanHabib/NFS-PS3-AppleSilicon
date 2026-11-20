"""Build the pinned ARM64 MPEG video decoder in the private Apple dependency directory."""
import argparse
import fcntl
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile

VERSION = "9.0.2"
DIGEST = "8c3850283eb25fa026482078a04051e0be17347b09ef81a0849bec15a96e002e"
TARGETS = {"iphoneos": "arm64-apple-ios16.0", "iphonesimulator": "arm64-apple-ios16.0-simulator",
           "macosx": "arm64-apple-macos13.0"}


def build(deps, sdk, jobs):
    archives = deps / "src"
    archives.mkdir(parents=True, exist_ok=True)
    name = "ffmpeg-" + VERSION
    archive = archives / (name + ".tar.xz")
    source = archives / name
    with (archives / ".nfs-video.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not archive.exists():
            with tempfile.NamedTemporaryFile(dir=archives) as temporary:
                subprocess.run(["curl", "-fLsS", "--retry", "2", "https://ffmpeg.org/releases/" + archive.name,
                                "-o", temporary.name], check=True)
                if hashlib.sha256(Path(temporary.name).read_bytes()).hexdigest() != DIGEST:
                    raise ValueError("Mismatched FFmpeg source archive")
                os.link(temporary.name, archive)
        if hashlib.sha256(archive.read_bytes()).hexdigest() != DIGEST:
            raise ValueError("Mismatched FFmpeg source archive")
        if not source.is_dir():
            with tempfile.TemporaryDirectory(dir=archives) as tmp:
                subprocess.run(["tar", "-xJf", archive, "-C", tmp], check=True)
                os.rename(Path(tmp) / name, source)
    prefix = deps / sdk / name
    mark = prefix / ".nfs-mpeg2-v1"
    build_dir = deps / ("build-nfs-video-" + sdk)
    build_dir.mkdir(exist_ok=True)
    with (build_dir / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        libs = [prefix / "lib" / f"lib{part}.a" for part in ("avcodec", "avutil", "swscale")]
        if mark.is_file() and all(lib.is_file() for lib in libs):
            return prefix
        sysroot = subprocess.check_output(["xcrun", "--sdk", sdk, "--show-sdk-path"], text=True).strip()
        target = "-target " + TARGETS[sdk]
        subprocess.run([source / "configure", f"--prefix={prefix}", "--arch=aarch64", "--target-os=darwin",
                        "--enable-cross-compile", "--cc=clang", f"--sysroot={sysroot}", "--enable-pic",
                        "--disable-everything", "--disable-autodetect", "--disable-network", "--disable-doc",
                        "--disable-programs", "--disable-avdevice", "--disable-avfilter", "--disable-avformat",
                        "--disable-swresample", "--disable-shared", "--disable-debug", "--enable-static",
                        "--enable-decoder=mpeg2video", "--enable-swscale",
                        "--extra-cflags=" + target, "--extra-ldflags=" + target], cwd=build_dir, check=True)
        subprocess.run(["make", "-j" + str(jobs), "install"], cwd=build_dir, check=True)
        mark.touch()
    return prefix


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("deps", type=Path)
    parser.add_argument("sdk", choices=TARGETS)
    parser.add_argument("--jobs", type=int, default=4)
    args = parser.parse_args()
    print(build(args.deps.resolve(), args.sdk, args.jobs))
