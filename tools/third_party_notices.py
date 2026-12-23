"""Collect notices from the same library source trees used for the Apple build."""
from pathlib import Path
from build_video_deps import VERSION as FFMPEG_VERSION

ROOT = Path(__file__).resolve().parents[1]


def write_notices(fork, deps, output):
    sdk = fork / "ps3recomp"
    files = [("PSTouch-iOS", ROOT.parent/"PSTouch-iOS/THIRD_PARTY_NOTICES.md"),
             ("ps3recomp", sdk/"LICENSE"), ("sse2neon", sdk/"third_party/sse2neon/LICENSE"),
             ("xxHash", sdk/"libs/video/xxhash_LICENSE.txt"),
             ("ATRAC3 decoder", sdk/"third_party/at3_standalone/COPYING.LGPLv2.1")]
    video = deps / "src" / ("ffmpeg-" + FFMPEG_VERSION)
    files.extend([("FFmpeg " + FFMPEG_VERSION, video / "LICENSE.md"),
                  ("FFmpeg LGPL 2.1", video / "COPYING.LGPLv2.1")])
    for pattern in ("SDL3-*/LICENSE.txt", "glslang-*/LICENSE.txt", "SPIRV-Tools-*/LICENSE",
                    "SPIRV-Cross-*/LICENSE", "SPIRV-Headers-*/LICENSE"):
        matches = list((deps/"src").glob(pattern))
        if len(matches) != 1:
            raise ValueError(f"Expected one copy of {pattern} under {deps / 'src'}.")
        files.append((matches[0].parent.name, matches[0]))
    text = "\n\n".join(name+"\n\n"+path.read_text(errors="replace") for name,path in files)
    output.parent.mkdir(parents=True,exist_ok=True)
    if not output.exists() or output.read_text() != text:
        output.write_text(text)
