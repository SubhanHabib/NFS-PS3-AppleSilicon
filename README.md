# NFS PS3 Recomps

An experimental native Apple Silicon launcher for personal PS3 discs of Need for Speed. One app can include multiple disc revisions. Each game runs through its own ahead-of-time compiled PPU and SPU functions. The launcher, disc importer, PS3 services, Metal graphics backend, audio and controller integration are shared.

| Disc revision | Title ID | Version | Tested input |
| --- | --- | --- | --- |
| ProStreet, Europe | BLES00175 | 01.00 | JB folder and a decrypted ISO made from it |
| Carbon, USA | BLUS30016 | 01.00 | JB folder |
| Undercover, Europe | BLES00449 | 01.00 | JB folder |

| Game | Simulator race verification |
| --- | --- |
| ProStreet | The combined launcher completed all three Portland quarter-mile drag runs on the iPhone 18 Pro simulator and awarded 576 points. A repeat run with the updated graphics code finished a Portland heat in 26.76 seconds at 130 mph in the Volkswagen R32. |
| Carbon | In the combined launcher, the RX-8 finished both laps of the Main Street circuit on the iPhone 17e simulator in 14:06.26. The game recorded eighth place and the Vandal reward. |
| Undercover | The iPhone 17 simulator cleared the opening pursuit and saved career progress. With the road and traffic visible, the standard three-game launcher completed the Aubrey Street Sprint in 5:57.65, eighth of eight, with a top speed of 203 km/h. |

All three revisions registered 1280 × 720 display buffers in the simulator. The mobile Metal view scales this 16:9 picture to fit the screen. Individual effects can render at other resolutions.

In build 5, ProStreet averaged 60.23 visibly different road frames per second during a 60.007-second Portland Sector Shootout drive on iPhone 18 Pro Simulator. The simulated audio device received every requested frame. Carbon completed both Main Street laps in 3:07.64 on iPhone 17e Simulator. Its car and HUD remained visible throughout the measured race opening. Some sections of street and buildings still disappear during the longer race.

## Build 6 on the M4 iPad Pro

These results count frames presented by Metal on a physical 11-inch iPad Pro. Build 6 used a 1920 × 1080 temporal output, with a 960 × 540 scene for ProStreet and Carbon. Undercover uses its native 1280 × 720 scene to preserve the full-width lighting pass. The Build 5 ProStreet comparison used its original 1280 × 720 scene and 2560 × 1440 spatial output.

| Game and interval | Build 5 displayed FPS | Build 6 displayed FPS |
| --- | ---: | ---: |
| ProStreet Portland Sector Shootout, 60 seconds | 47.10 | 55.60 |
| ProStreet Portland quarter-mile acceleration, 10 seconds per run | 58.00 | 54.90 early run, 44.40 final package |
| Carbon Main Street race opening, 12 seconds | — | 62.50 |
| Undercover opening pursuit, 12 seconds | — | 27.75 |

In the Sector Shootout the count of frame intervals above 50 ms fell from 24 to zero. Both RX-8 runs included a collision, and the drivers took different lines. In the quarter-mile, the same R32 and controller sequence reached 41% of the strip at 85–86 mph in the first two runs. The longest interval was 54.17 ms on Build 5, 33.33 ms in the early Build 6 run, and 41.67 ms on the final package. The final package finished the heat in 38.27 seconds at 134 mph. The slower frame rate in that last sample came after extended device testing. Its cause remains unverified.

The Sector Shootout and Carbon samples preceded the final mobile launcher change that selects Undercover’s scene resolution. The renderer and recompilation modules were the same for those samples and the final package. During the Carbon opening the roadway, player car and HUD were visible. The character on the starting grid still has stretched face and clothing geometry.

Undercover’s opening pursuit responded to steering and throttle, registered traffic collisions and awarded near-miss points. Its 95th-percentile frame interval was 50.00 ms. At 540p an artificial lighting boundary cut across the right quarter of the street. The launcher selects 720p for this title, which restores the full-width road and sky.

## What the player does

Open the app, choose the ISO or the folder containing `PS3_GAME` in Files, then wait for import to finish. The importer identifies the disc, checks the executable, and installs the personal game files in the app's data container. Reopening the app lists installed games. Game files and the game cache use separate directories. A matching encrypted sector image needs its own disc key. Encrypted media have not been tested.

During play, rotate an iPhone to portrait for a game screen above the full touch controller. A partially open iPhone Duo uses the horizontal hinge as the divider. Landscape uses the translucent control overlay.

In the iPhone and iPad library, **Graphics** controls the game resolution, output resolution and upscaling for the next launch. By default, ProStreet and Carbon render display-sized scene targets at 960 × 540. Undercover keeps the original 1280 × 720 scene in both settings. Selecting 720p uses the original size for all titles. The output can be limited to 1080p or use the display resolution. Both preserve the game's aspect ratio.

MetalFX Temporal uses the game's rendered color and depth. The renderer estimates motion between successive frames on the GPU and jitters the scene viewport. Movies and passes without a usable scene depth buffer use spatial scaling. Temporal mode requires a compatible GPU and iOS or iPadOS 17.4 or later. Spatial and linear modes are available in the same menu. Translated graphics shaders are cached in the app's private Caches directory as the player encounters them.

The **source repository** consists of launcher source, translation and packaging tools, revision fingerprints, and patches for the reference SDK. Keep each disc, key, generated translation and compiled app outside this repository.

The **private IPA** includes ARM64 game logic translated from each included disc and per-executable import material. Art, audio, levels and the original disc executables come from the player's import. The user does not compile anything when importing. Sideloading applies a signature to the executable already in the IPA. A build that omits the translated functions would need a different distribution workflow to run them on an ordinary iPhone. [Apple platform code signing](https://support.apple.com/guide/security/app-code-signing-process-sec7c917bf14/web)

## Building a personal copy

Use a Mac with Xcode, Python 3.10 or later, CMake 3.25 or later, Ninja and RPCS3. The build reads the ps3recomp SDK and disc import sources from the Apple Silicon inFAMOUS fork. Public revision `fe69bea5ce556fff5d6ff834c74575a97e617856` has byte-identical copies of these dependencies to the local reference checkout used for the build. Supply matching static SDL3, glslang, SPIRV-Tools and SPIRV-Cross libraries under the SDK-specific prefixes in the dependency directory. The notice generator reads the corresponding sources from its `src` folder. [Pinned reference checkout](https://github.com/username-promised-to-me-3000-years-ago/inFAMOUSreborn-AppleSilicon/tree/fe69bea5ce556fff5d6ff834c74575a97e617856)

Place the shared `RecompGamepad` package beside this checkout. The iOS CMake target links its Objective-C library for touch input and portrait/Duo layout.

Set the paths to your local checkouts and private inputs in your shell, then build the dependencies for the target SDK. For iPhone and iPad, the reference checkout includes this command.

```sh
FORK="/path/to/Apple-Silicon-inFAMOUS-checkout"
DEPS="/path/to/private/deps"
RPCS3="/Applications/RPCS3.app/Contents/MacOS/rpcs3"
VAULT="/path/to/rpcs3/rpcs3/Crypto/key_vault.cpp"
DEPS_DIR="$DEPS" "$FORK/infamous-recomp/tools/ios_deps.sh" iphoneos
```

Repeat the following two commands for each disc. The first command prints a unique private work directory to use in the second command. For a retail app build, start with the original JB folder including `EBOOT.BIN`. A standalone decrypted ELF also works for the object compilation check.

```sh
python3 tools/build_ios_objects.py "/path/to/your/JB folder" \
  --ps3recomp "$FORK/ps3recomp" --rpcs3 "$RPCS3"
python3 tools/prepare_port.py "/printed/private/work/directory" "$FORK" "$VAULT"
```

Pass the first prepared directory as the main input and repeat `--also` for the others. The three directories below stand for the resulting private paths.

```sh
python3 tools/build_app.py "$PROSTREET_WORK" \
  --also "$CARBON_WORK" --also "$UNDERCOVER_WORK" \
  --sdk iphoneos --fork "$FORK" --deps "$DEPS"
```

The result is `NFS-PS3-Recomps-development-unsigned.ipa` in the first work directory. Add `--sideload` to also package `NFS-PS3-Recomps-development-sideload.ipa` the way the inFAMOUS project does. It carries an ad-hoc signature declaring the two memory entitlements for a sideloader to preserve when it signs. Both archives contain the same set of games. The project includes an entitlement template for the guest memory reservation in `apple/NFSPS3.entitlements`. Device signing, entitlement availability and memory limits depend on the provisioning used by the sideloader.

For the iPhone or iPad simulator, build the dependencies for `iphonesimulator` and pass `--sdk iphonesimulator`. For a macOS app, provide the matching ARM64 static dependencies under `$DEPS/macosx` and pass `--sdk macosx`. Both produce `app-<sdk>/app/NFSPS3.app` in the main work directory.

The app builder downloads the pinned FFmpeg 9.0.2 source archive from ffmpeg.org, verifies its SHA-256 and builds the MPEG-2 decoder and pixel converter as ARM64 static libraries under the dependency directory for the selected SDK. The first build needs network access, `curl`, `tar` and `make`. Later builds reuse the installed libraries. Guest movie packets come from the imported disc.

## Porting another revision

A new disc needs verified title/version and executable hashes, PPU function discovery, native SPU images and overlays, and tests against that revision's PS3 services and graphics use. The loader selects one title's function table, so addresses reused between games can coexist. Unregistered SPU instructions stop that execution path and report the missing address. Any simulator local-store snapshots collected using `NFS_SPU_DIAGNOSTICS` are private game-derived data.

## Measuring frame timing

Set the launch environment variable `NFS_FRAME_TIMING=1` to write a new `NFS-frame-times-*.csv` file in the app’s Documents directory. A developer can set this in the Xcode Run scheme with “Debug executable” disabled and retrieve the app container after the run. An absolute path to a new, writable file also works. The logger batches writes twice a second. A forced quit can lose the most recent half second.

On a development device, set `NFS_PLAY_TITLE` to an installed title ID to open it directly. With frame timing enabled, the Metal log reports the active scaler, input and output dimensions, history pairs and resets. The timing report pairs GPU start and end stamps for the command buffer that presented each frame. The GPU can also execute separately submitted draw work. Set `PS3RECOMP_METAL_GPU_STATS=1` to measure the combined GPU workload.

For a simulator run, set `SIMCTL_CHILD_NFS_FRAME_TIMING` before launching the app through `xcrun simctl launch`. To summarize the whole capture, run the following command.

```sh
python3 tools/frame_times.py /path/to/frames.csv
```

Add `--start-ns` and `--end-ns` to compare the same driving interval across builds. The interval includes the start and excludes the end. The default bounds use POSIX `CLOCK_MONOTONIC` on the system running the app. For a simulator, a Mac observer can call Python’s `time.clock_gettime_ns(time.CLOCK_MONOTONIC)`. A physical iPhone uses its own clock. Each CSV contains paired Metal media-clock and POSIX timestamps at startup, at each half-second flush, and on normal exit. The reader uses those anchors to translate between the two epochs. For an older CSV without anchors, summarize the whole file or supply `--clock media` with bounds measured using `CACurrentMediaTime()`.

The report counts guest flips executed by the renderer. A CSV row marked `fifo_tail` represents an ordered flip that reached the end of its guest command list when the ring had insufficient space to insert a marker. It also reports on-screen presentation times when iPhoneOS or macOS supplies them. The Simulator SDK exposes GPU completion times. When the simulated GPU omits a timestamp, the logger records the completion callback arrival in a separate column of the report. FPS with explicit bounds uses the events inside that interval divided by its wall time. The report excludes boot repaints and shows the 50th, 95th and 99th percentile frame intervals, the longest interval, and counts of intervals over 33.33 ms and 50 ms.

## Checking audio dropouts

Set `AUDIO_RATE=1` to log five-second intervals. The guest mixer reports missed port writes and the number of missing blocks covered by queued audio. The `[audio-device]` line reports how many input frames SDL requested and how many it lacked at playback. Both counts help locate a glitch because the mixer can produce continuous samples while the device still runs out.

Set `AUDIO_WAV` to a private writable file path to capture the 48 kHz stereo float samples submitted to SDL. For the pre-buffer mixer output, give `AUDIO_MIX_RAW` a separate path. File capture and playback diagnostics are optional.
