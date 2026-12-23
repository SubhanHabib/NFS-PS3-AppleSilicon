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

## Build 7 on the M4 iPad Pro

These results count frames presented by Metal on a physical 11-inch iPad Pro, in the ProStreet Portland quarter-mile with the same R32 and controller sequence. Each figure covers seconds 3 to 10 of a 10-second window, with output up to 1080p. The iPad's thermal state stayed nominal in every run. Each run lasted about six minutes from launch, so longer sessions are unmeasured. No iPhone was measured for this build.

| Game resolution and upscaling | Runs | Displayed FPS | GPU busy |
| --- | ---: | ---: | ---: |
| 1280 × 720, MetalFX Spatial (default) | 2 | 55.1–56.0 | 43–53% |
| 1280 × 720, Off | 1 | 54.0 | 23–25% |
| 800 × 450, MetalFX Spatial | 1 | 51.7 | 18–19% |
| 960 × 540, MetalFX Temporal (Build 6 default) | 3 | 45.3–49.7 | 46–54% |
| 1280 × 720, MetalFX Temporal | 2 | 43.0–43.9 | 55–63% |

Every graphics setting can be changed during a race. In one race on the iPad the app stepped through all eight changes, three seconds apart; each applied on the following frames, and the longest frame was 183 ms. The audio device was never short of samples, but the game delivered between 57 and 358 sound blocks late per five seconds. The mixer concealed them. The app was using about seven CPU cores in every run.

When the app leaves the screen the game's frame clock stops, and it resumes on return; the simulator confirmed this twice. On the Mac, the app now declares a latency-critical activity while a game runs. Before this change macOS throttled the app when the display slept: ProStreet fell to 16 fps and produced 31–34 of its 187.5 sound blocks per second.

Not yet fixed: Carbon's street and buildings disappear for a stretch of the Main Street race, the iPad crash reported for Build 6 has not been reproduced, and Undercover's lighting and Carbon's stretched grid character have not been examined.

## Build 8 on the M4 iPad Pro

Build 8 paces frames evenly and fixes the late sound blocks. All figures come from the physical 11-inch iPad Pro (M4) in the ProStreet Portland quarter-mile, with the same R32 and controller sequence as Build 7, at 1280 × 720 with MetalFX Spatial up to 1080p. Frame figures cover seconds 3 to 10 of the 10-second drag window. Late sound blocks are counted in five-second windows from the drag start to the results screen. No iPhone was measured.

| Build and setting | Runs | Displayed FPS | Frame intervals off the 33.3 ms target | Late sound blocks per 5 s |
| --- | ---: | ---: | ---: | --- |
| Build 7, unlocked | 2 | 55.1–56.0 | 14–16% (at 55 fps the screen shows 2, 3 or 4 refreshes per frame) | 77–213 |
| 30 fps lock only | 2 | 30.0 | 0% | 0–126, mostly after the finish |
| 30 fps lock and 4-block audio lag | 2 | 30.0 | 0% | 0–78 |
| Build 8 final (30 fps lock, synced audio index) | 2 | 30.0 | 0% | 0 in every window |

In the Build 8 runs every one of the 209 frame intervals was 33.3 ms, four refreshes of the 120 Hz screen. The pacer logged no late frames. The iPad did not hold 60 fps at any setting, so 30 was the default from Build 8 to Build 19. Build 20 makes Unlocked the default, at the user's request; 30 and 60 stay in the menu.

The audio fault was not slow production. The game's sound thread sometimes came back 8–25 ms late and found several period events waiting. It then read a read index that had already moved on and skipped the slots it had missed, which were never written. A consumption lag alone did not help. Build 8 lets the game see the read index for each event it handles. One test-build run after about 45 minutes of back-to-back runs reached thermal state 2: the GPU took twice as long and the sound thread fell behind real time, with 40–268 late blocks. The final build was measured after a cool-down. Long sessions in a hot device remain unmeasured.

## Build 10

Build 10 aims at a steady 30 fps on the iPhone 16 Pro. Only one Build 10 test run reached the iPhone before it became unavailable for testing; the other results come from the Mac app and the 11-inch iPad Pro (M4). The iPad has more and faster CPU cores than the iPhone and more room to stay cool, so iPad and Mac figures show the direction of a change, not iPhone performance.

**Game resolution.** The menu offers 640 × 360, 960 × 540 and 1280 × 720, and "Best for each game" (the default). In this build "Best for each game" is 1280 × 720 for all three games on iPhone and iPad (see "What the player does"). A saved 800 × 450 from an older build moves once to 640 × 360.

**Idle SPU job threads.** ProStreet's six SPU job threads and Undercover's five read the SPU decrementer in a loop while they wait for work, so each one keeps a CPU core busy. Carbon's job threads do not do this. On the iPhone 16 Pro at 1280 × 720 with the app defaults, ProStreet ran at 24.1 fps while the GPU was only 23% busy. Each job thread used 53% of a core, as much as the game's main thread got. Build 10 lets an idle job thread yield, then sleep for up to 200 µs, with one thread left polling; a thread that finds work wakes a sleeping one. A wait counts only when three decrementer reads come from the same instruction, each within 2 µs of the last. An earlier rule, any three reads in a row, also matched ProStreet's jobs timing their own work. Threads then slept in the middle of a job, and about 800 sound blocks in every five seconds came late. The settings are `NFS_SPU_IDLE` and `NFS_SPU_IDLE_SITE` under "Developer switches".

| Mac, 60-second race at 1280 × 720 | App CPU (100% = one core) | Late sound blocks per 5 s | Sound thread wake-ups per 5 s (938 = on time) | Longest wake-up gap |
| --- | ---: | ---: | ---: | ---: |
| ProStreet, job threads spin (as Build 9) | 671% | 1 | 937 | — |
| ProStreet, earlier sleep rule | 236% | 791 | 147 | — |
| ProStreet, Build 10 default | 249% | 0 | 938 | 6.2 ms |
| Undercover, job threads spin (as Build 9) | 576% | 0 | 938 | 41 ms |
| Undercover, Build 10 default | 374% | 0 | 938 | 6.0 ms |

On the M4 iPad at 1280 × 720, with the job threads still spinning, ProStreet held 30.0 fps for a three-minute race (99th-percentile frame 33.3 ms, no frame over 50 ms) and Undercover averaged 29.0 fps (45 frames over 50 ms, almost all in the first minute). The iPad stayed at a nominal thermal state, and its GPU was 18% busy in both. With the earlier sleep rule the app CPU fell from 682% to 143% (ProStreet) and from 586% to 317% (Undercover), but the sound broke up in the same way as on the Mac.

| M4 iPad, three-minute race at 1280 × 720 | FPS | Frames over 50 ms | App CPU | Late sound blocks | Sound thread gaps over 16 ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| ProStreet, job threads spin (as Build 9) | 30.0 | 0 | 682% | 408 | 0 |
| ProStreet, Build 10 default | 29.9 | 3 | 322% | 0 | 0 |
| Undercover, job threads spin (as Build 9) | 29.0 | 45 | 586% | 2175 | 170 |
| Undercover, Build 10 default | 29.3 | 8 | 367% | 656 | 0 |

With the Build 10 default, ProStreet ran at 29.4 to 30.0 fps in every ten seconds of the race, and Undercover at 30.0 fps in every ten seconds after the first 40. Undercover's opening pursuit has a few stalls of about 0.9 s in its first 40 seconds with either setting. The GPU stayed 18% busy and the iPad stayed at a nominal thermal state.

**Undercover lighting below 720p.** Earlier builds forced Undercover to 1280 × 720, because at 960 × 540 a bright band covered the right quarter of the picture. A depth buffer drawn at the smaller size was copied for a later pass at the wrong width: the copy size was scaled up before it was clamped to the render target, so the copy was 1280 pixels wide where only 960 columns had been drawn. The rest read stale depth. Build 10 clamps first, then scales, and takes a depth buffer's scale only from draws that write depth or stencil (`tools/patches/rsx-rscale-zfix.patch`). In the same opening-pursuit scene on the simulator the band is gone at 960 × 540 and 640 × 360, and the pictures match 1280 × 720. On the M4 iPad it is also gone at 640 × 360 (opening pursuit) and 960 × 540 (free roam).

**Game resolution on the M4 iPad.** Each game ran a three-minute race at each game resolution, after ten minutes of rest, and the iPad stayed at a nominal thermal state. ProStreet and Undercover ran with their job threads spinning (as in Build 9), so that the CPU was the limit, as on the iPhone. The frame rate and the app CPU did not change with the game resolution; only the GPU load did. MetalFX Spatial enlarges at most two times in each direction, so 640 × 360 was shown at 1280 × 720, and the larger sizes at 1080p. After one run won Undercover's opening pursuit the game saved its progress, so the Undercover runs below start in free roam, where the test script held the car against a low wall for most of the drive. The script also left the track for part of the ProStreet races.

| M4 iPad, three-minute race | Game resolution | FPS | Frames over 50 ms | App CPU | GPU busy |
| --- | --- | ---: | ---: | ---: | ---: |
| Carbon (no change in Build 10) | 1280 × 720 | 30.0 | 1 | 92% | 13% |
| Carbon | 960 × 540 | 30.0 | 0 | 88% | 14% |
| Carbon | 640 × 360 | 30.0 | 0 | 88% | 8% |
| ProStreet, job threads spin | 1280 × 720 | 30.0 | 0 | 682% | 18% |
| ProStreet, job threads spin | 960 × 540 | 30.0 | 0 | 675% | 17% |
| ProStreet, job threads spin | 640 × 360 | 30.0 | 0 | 679% | 8% |
| Undercover free roam, job threads spin | 1280 × 720 | 29.9 | 9 | 599% | 21% |
| Undercover free roam, job threads spin | 960 × 540 | 30.0 | 0 | 600% | 16% |
| Undercover free roam, job threads spin | 640 × 360 | 29.8 | 2 | 621% | 16% |

All frames over 50 ms in the Undercover runs came in the first minute. At 640 × 360 the script reached free roam later and held the car at a different wall, so that run is near, not at, the same place.

Not measured for this build: any Build 10 run on the iPhone, and a warm iPhone.

## What the player does

Open the app, choose the ISO or the folder containing `PS3_GAME` in Files, then wait for import to finish. The importer identifies the disc, checks the executable, and installs the personal game files in the app's data container. Reopening the app lists installed games. Game files and the game cache use separate directories. A matching encrypted sector image needs its own disc key. Encrypted media have not been tested.

During play, rotate an iPhone to portrait for a game screen above the full touch controller. A partially open iPhone Duo uses the horizontal hinge as the divider. Landscape uses the translucent control overlay.

The same four graphics settings are in the iPhone and iPad library and in the in-game menu (the menu button on the touch controller). The app saves them, and a change made in the game takes effect on the next frame, with no restart.

- **Game resolution** is the size the 3D scene is drawn at: 640 × 360 (lightest), 960 × 540, or 1280 × 720 (the PS3's own size). The renderer cannot draw above 720p. The default, "Best for each game", picks a size per game and device (see below). A lower size draws fewer pixels; menus, the HUD and movies are drawn at the same size and then enlarged.
- **Output resolution** is the size of the picture sent to the screen: up to 1080p, or the full screen resolution.
- **Upscaling** is how the game picture is enlarged to the output: MetalFX Spatial, or Off (plain linear scaling). Build 11 removed MetalFX Temporal from the menu, and a saved Temporal choice moves to Spatial (see below).
- **Frame rate** is how often the game draws a new picture: Unlocked (the default since Build 20), 30 fps, steady (as on PS3), or 60 fps (may stutter). ProStreet's PS3 code acts on every second display refresh, so the console game runs at 30 fps. Unlocked shows each frame as soon as it is ready; on a 120 Hz screen frames can then stay up for 2, 3 or 4 refreshes in turn. With a set rate the game starts each frame exactly one period after the last, and Metal shows each frame for the same number of screen refreshes. A saved 30 fps from an older build moves to Unlocked once.

Both output settings keep the game's 16:9 shape.

The defaults are "Best for each game", up to 1080p, MetalFX Spatial and Unlocked (30 fps until Build 19). In Build 10 "Best for each game" is 1280 × 720 for all three games on iPhone and iPad. The games are limited by the CPU, not the GPU: at 1280 × 720 the GPU was 23% busy on an iPhone 16 Pro (ProStreet) and 13–21% busy on the M4 iPad (all three games). On the iPad a smaller game resolution lowered only the GPU load, not the CPU load or the frame rate (see "Game resolution on the M4 iPad"). The iPhone default has not been measured with Build 10. On the M4 iPad, 1280 × 720 with MetalFX Spatial was both the sharpest and the fastest combination measured in Build 7. MetalFX Temporal cost about 10 fps at the same game resolution, because it adds per-draw work on the CPU, which is already the limit. MetalFX enlarges at most two times in each direction, so the full screen setting adds detail beyond 1080p only with the 1280 × 720 game resolution.

An iPhone 16 Pro in portrait shows the game at 1206 × 678, which is smaller than 1280 × 720. There a 1280 × 720 picture is reduced with plain linear scaling and MetalFX is not used. MetalFX enlarges the picture in landscape, and at 960 × 540 and 640 × 360.

MetalFX Temporal uses the game's rendered color and depth. The renderer estimates motion between successive frames on the GPU and jitters the scene viewport. Movies and passes without a usable scene depth buffer use spatial scaling. Temporal mode requires a compatible GPU and iOS or iPadOS 17.4 or later. Because the games supply no motion vectors, the guessed motion and the sub-pixel jitter made the whole picture shimmer in an eight-frame cycle, which players saw as flicker on iPhone and iPad, and the result was softer than MetalFX Spatial. Build 11 therefore no longer offers Temporal in the menu; `NFS_UPSCALER=temporal` still selects it for one launch, for tests. Translated graphics shaders are cached in the app's private Caches directory as the player encounters them.

The **source repository** consists of launcher source, translation and packaging tools, revision fingerprints, and patches for the reference SDK. Keep each disc, key, generated translation and compiled app outside this repository.

The **private IPA** includes ARM64 game logic translated from each included disc and per-executable import material. Art, audio, levels and the original disc executables come from the player's import. The user does not compile anything when importing. Sideloading applies a signature to the executable already in the IPA. A build that omits the translated functions would need a different distribution workflow to run them on an ordinary iPhone. [Apple platform code signing](https://support.apple.com/guide/security/app-code-signing-process-sec7c917bf14/web)

## Building a personal copy

Use a Mac with Xcode, Python 3.10 or later, CMake 3.25 or later, Ninja and RPCS3. The build reads the ps3recomp SDK and disc import sources from the Apple Silicon inFAMOUS fork. The build is pinned to revision `31bd2d7e8771eff86d0a7420fb8dbf4f7067e7ad` on the private `apple-port` branch; `tools/prepare_runtime.py` applies the patches in `tools/patches` on top of it. The older public revision `fe69bea5ce556fff5d6ff834c74575a97e617856` differs from that pin in seven SDK files. Supply matching static SDL3, glslang, SPIRV-Tools and SPIRV-Cross libraries under the SDK-specific prefixes in the dependency directory. The notice generator reads the corresponding sources from its `src` folder. [Older public checkout](https://github.com/username-promised-to-me-3000-years-ago/inFAMOUSreborn-AppleSilicon/tree/fe69bea5ce556fff5d6ff834c74575a97e617856)

Place the shared `PSTouch-iOS` package beside this checkout. The iOS CMake target links its Objective-C library for touch input and portrait/Duo layout.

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

With `AUDIO_RATE=1`, two more lines explain late blocks. `[audio-recv]` shows how steadily the game's sound thread comes back for the next period event: the longest gap, gaps over 8 and 16 ms, and the most events left waiting. `[audio-lead]` counts, at each block played, how many blocks the game had already written ahead (0 is a hole), and whether a missed slot was ever written later.

ProStreet's sound thread writes a fixed distance ahead of the read index it reads. When it woke late and found several period events waiting, the live index had already moved on, so it wrote past the slots it had missed; those were never written and played as holes. Since Build 8 the read index the game sees steps once for each event it takes from the queue, and the mixer plays 4 blocks (21 ms) behind it, so a late write still lands in time.

Set `AUDIO_WAV` to a private writable file path to capture the 48 kHz stereo float samples submitted to SDL. For the pre-buffer mixer output, give `AUDIO_MIX_RAW` a separate path. File capture and playback diagnostics are optional.

## Developer switches

These launch environment variables are for testing. Players do not need them.

| Variable | What it does |
| --- | --- |
| `NFS_PLAY_TITLE` | Opens an installed title ID straight away, on iPhone, iPad and Mac. |
| `NFS_LIBRARY_ROOT` | Reads the game library from another folder. |
| `NFS_CPU_LOG_SECS=<n>` | Every n seconds, logs CPU use per thread and the split between performance and efficiency cores. 100 means one full core. |
| `NFS_PUMP_MS` | How often the iPhone and iPad poll controller input, 1–16 ms. The default is 4 ms. |
| `RSX_QOS` | `0` keeps the graphics command thread at normal priority. On iPhone and iPad it runs at the highest priority by default. |
| `BG_TRIM` | `0` keeps graphics memory when the app goes to the background. By default the app parks its frame clock and frees spare Metal memory, so iOS does not stop it for using the GPU in the background. |
| `RENDER_SCALE`, `NFS_UPSCALER`, `NFS_OUTPUT_WIDTH` | Override the saved game resolution (50, 75 or 100 percent of 720p), upscaling (`temporal`, `spatial`, `linear`) and output limit (pixels wide, `0` for the full screen) for one launch. |
| `RENDER_SCALE_LIVE` | `1` lets the game resolution change while the game runs. The iPhone and iPad app set it for every game. |
| `NFS_GFX_TEST_SECS=<n>` | Steps through every graphics setting, one every n seconds, the same way the in-game menu does. With `NFS_GFX_TEST_FILE=<path>`, the steps wait until that file exists. The settings end where they started. |
| `NFS_FRAME_RATE` | Frame rate for one launch: `30`, `60`, or `0` for unlocked. Unlocked is the default everywhere since Build 20 (iPhone and iPad were 30 before). |
| `NFS_PRESENT_LEAD_MS` | How far ahead, in milliseconds, a paced frame is scheduled for display. The default is 20. |
| `NFS_PACE_LOG` | Logs the frame pacer every five seconds: frames that waited for their slot, restarts after a late frame, and late presents. `NFS_FRAME_TIMING` also turns it on. |
| `AUDIO_SYNC_INDEX` | `0` turns off the synced audio read index described in "Checking audio dropouts". |
| `AUDIO_LAG_ON`, `AUDIO_LAG_BLOCKS` | The audio consumption lag. By default it is on with 4 blocks (21 ms) while the synced index is in use. `AUDIO_LAG_ON=0` turns it off, and `AUDIO_LAG_BLOCKS` sets 0–4 blocks. |
| `NFS_SPU_IDLE=<yield after>:<sleep after>:<sleep µs>[:<work reads>[:<pollers>]]` | Lets idle SPU job threads yield, then sleep, instead of spinning on the SPU decrementer. With a fifth field above 0, at most that many idle threads keep polling and the others wait for up to the sleep time; a thread that finds work wakes one of them. ProStreet and Undercover use `8:64:200:24:1` by default since Build 10; Carbon's job threads do not spin. `0` turns it off. |
| `NFS_SPU_IDLE_SITE=<ns>` | What counts as an idle wait: three decrementer reads from the same place in the SPU code, each within this many nanoseconds of the last. The default is 2000. `0` brings back the rule used before Build 10 (any three reads in a row). That rule also caught ProStreet's jobs timing their own work, so threads slept in the middle of a job and sound blocks came late. |
| `NFS_SPU_IDLE_LOG=<s>`, `NFS_SPU_IDLE_SKIP=<ids>` | Every s seconds, logs for each SPU thread group how often idle waits yielded and slept, and where the sleeps came from (offsets in the app binary, for `atos`). `NFS_SPU_IDLE_SKIP` lists hex group ids that only yield and never sleep. |
| `RSCALE_ZFIX`, `RSCALE_CLAMPFIX`, `RSCALE_DEBUG` | Undercover's lighting fix below 720p (Build 10). `RSCALE_ZFIX=0` brings back the old rule for a depth buffer's scale (any draw with it bound), and `RSCALE_CLAMPFIX=0` the old order (scale, then clamp to the target) for depth and colour copies. `RSCALE_DEBUG=1` logs scale changes and copies. |
| `NFS_FRAME_QOS` | `1` raises the PPU thread that makes each frame to the user-interactive class once the job workers run (six in ProStreet, five in Undercover). On by default for ProStreet since Build 10 and for Undercover since Build 18. `0` turns it off. |
| `NFS_HOT_TSD` | Since Build 18, the SPU threads keep the hot block (the pending jump and the irq frame count) in two pthread TSD slots instead of a thread-local, so lifted SPU code reads it without a thread-local call. Same values, only the storage moved. `0` keeps the thread-local. The log says which one is in use. |
| `NFS_SPU_POLL=any` | Since Build 12, only an SPU thread that has run a real job may take the polling role (see `NFS_SPU_IDLE`). Before, the role went to a thread that never gets a job, so it never woke the others. `any` brings back the old rule. |
| `NFS_LOOKUP_HINT`, `NFS_LOOKUP_CHECK` | Since Build 12, each SPU job lookup first tries the job that matched last time at that address, then the others in the old order. `NFS_LOOKUP_HINT=0` uses the old order only. `NFS_LOOKUP_CHECK=1` runs both ways and counts answers that differ (0 in our tests). |
| `NFS_LAUNCHER_KEEP` | Since Build 12, the iPhone and iPad app pause the library page's media and take the page out of the window while a game runs. `1` keeps the old way (page only hidden). |
| `NFS_ORIENTATION` | Test only: `portrait` or `landscape` holds the iPhone and iPad app in that orientation. |
| `NFS_JOB_LOG`, `NFS_JOB_QOS`, `NFS_JOB_LIMIT`, `NFS_JOB_LIMIT_US` | Test only. `NFS_JOB_LOG=1` logs, per SPU job, how often it ran and its wall and CPU time (with `NFS_SPU_IDLE_LOG`). `NFS_JOB_QOS="job,job=ui\|in\|df\|ut"` runs those jobs at that scheduling class. `NFS_JOB_LIMIT="job,job=N"` lets at most N of those jobs run at once; a worker waits up to `NFS_JOB_LIMIT_US` (default 5000) for a free slot. |
| `AUDIO_WAIT`, `AUDIO_RT` | Test only. `AUDIO_WAIT=1` logs every 5 s where the sound thread's time goes per block. `AUDIO_RT=1` makes the sound thread a real-time thread. |
| `NFS_SPU_QOS`, `NFS_SPU_QOS_GROUPS`, `NFS_PPU_QOS` | Test only. Scheduling class (`ut`, `df`, `in`, `ui`) of the SPU worker threads (only the hex group ids in `NFS_SPU_QOS_GROUPS`, if set), and of PPU threads by part of their name (`NFS_PPU_QOS="RenderThread=ui;Job Manager=ut"`). |
| `NFS_PPU_SPIN`, `NFS_PPU_SPIN_US`, `NFS_PPU_SPIN_LOG=<s>` | Since Build 12, the PS3 pause hint in PPU wait loops (blocks of 8 or more `or 31,31,31`, replaced at build time by `tools/spin_hints.py`) backs off: the first 8 polls of a wait stay hot, the next ones give the core away, then each poll sleeps `NFS_PPU_SPIN_US` microseconds (default 20). `NFS_PPU_SPIN=off` brings back the old busy wait. `NFS_PPU_SPIN_LOG` (or `NFS_SPU_IDLE_LOG`) logs waits, polls and sleeps every s seconds. ProStreet and Carbon have such loops; Undercover has none. |
| `NFS_YIELD_BACKOFF=<yields>:<sleep µs>` | Off by default. Some games wait for SPU work by calling `sys_ppu_thread_yield` in a loop; Shift's main thread spent 25–33% of its time this way on the iPad. With this set, the first `<yields>` calls of such a wait stay plain yields and each later call sleeps `<sleep µs>`, so the wait stops keeping a core busy. `1` means `64:20`. A call more than 1 ms after the thread's last one starts a new wait. `NFS_PPU_SPIN_LOG` also logs the yield counts. Not yet measured on a device. |
| `PS3RECOMP_ENGINE_TEXCS`, `PS3RECOMP_ENGINE_GEOCS` | Since Build 14, the iPhone and iPad app turn off the three checksum helper threads (`0`). They worked ahead on last frame's textures (TEXCS) and vertex data (GEOCS), but every new command batch from the game (about 28 a frame in ProStreet, 135 in Carbon) threw their work away: about 11 % of the texture work was used, and 4 % of the geometry work in Carbon. They took 20–30 % of an efficiency core on the iPad. The graphics thread now hashes what it uses itself, with the same results. `1` turns one back on. The Mac keeps both on. |

Release builds compile at `-O2`.
