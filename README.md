# NFS PS3 Recomps

An experimental native Apple Silicon launcher for personal PS3 discs of Need for Speed. One app can include multiple disc revisions. Each game runs through its own ahead-of-time compiled PPU and SPU functions. The launcher, disc importer, PS3 services, Metal graphics backend, audio and controller integration are shared.

| Disc revision | Title ID | Version | Tested input |
| --- | --- | --- | --- |
| ProStreet, Europe | BLES00175 | 01.00 | JB folder and a decrypted ISO made from it |
| Carbon, USA | BLUS30016 | 01.00 | JB folder |
| Undercover, Europe | BLES00449 | 01.00 | JB folder |

| Game | Simulator race verification |
| --- | --- |
| ProStreet | The combined launcher completed all three Portland quarter-mile drag runs on the iPhone 18 Pro simulator. The Volkswagen R32 recorded 1:12.52, 46.47 and 34.62 seconds. It crossed at 115 mph on its best run and earned 576 points. |
| Carbon | In the combined launcher, the RX-8 finished both laps of the Main Street circuit on the iPhone 17e simulator in 14:06.26. The game recorded eighth place and the Vandal reward. |
| Undercover | On the iPhone 17 simulator, the combined diagnostic build cleared the opening pursuit, saved career progress and finished the Ashby Street Sprint in 5:02.62. The subsequent standard build displays the road, traffic, car and HUD together while driving the sprint. |

All three games registered 1280 × 720 display buffers in the simulator. The mobile app scales that 16:9 picture to fit the screen.

All three revisions registered 1280 × 720 display buffers in the simulator. The mobile Metal view scales this 16:9 picture to fit the screen. Individual effects can render at other resolutions.

## What the player does

Open the app, choose the ISO or the folder containing `PS3_GAME` in Files, then wait for import to finish. The importer identifies the disc, checks the executable, and installs the personal game files in the app's data container. Reopening the app lists installed games. Game files and the game cache use separate directories. A matching encrypted sector image needs its own disc key. Encrypted media have not been tested.

The **source repository** consists of launcher source, translation and packaging tools, revision fingerprints, and patches for the reference SDK. Keep each disc, key, generated translation and compiled app outside this repository.

The **private IPA** includes ARM64 game logic translated from each included disc and per-executable import material. Art, audio, levels and the original disc executables come from the player's import. The user does not compile anything when importing. Sideloading applies a signature to the executable already in the IPA. A build that omits the translated functions would need a different distribution workflow to run them on an ordinary iPhone. [Apple platform code signing](https://support.apple.com/guide/security/app-code-signing-process-sec7c917bf14/web)

## Building a personal copy

Use a Mac with Xcode, Python 3.10 or later, CMake 3.25 or later, Ninja and RPCS3. The build reads the ps3recomp SDK, Apple input and disc import sources from the Apple Silicon inFAMOUS fork. Public revision `fe69bea5ce556fff5d6ff834c74575a97e617856` has byte-identical copies of these dependencies to the local reference checkout used for the build. Supply matching static SDL3, glslang, SPIRV-Tools and SPIRV-Cross libraries under the SDK-specific prefixes in the dependency directory. The notice generator reads the corresponding sources from its `src` folder. [Pinned reference checkout](https://github.com/username-promised-to-me-3000-years-ago/inFAMOUSreborn-AppleSilicon/tree/fe69bea5ce556fff5d6ff834c74575a97e617856)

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

The result is `NFS-PS3-Recomps-development-unsigned.ipa` in the first work directory. Add `--sideload` to also package `NFS-PS3-Recomps-development-sideload.ipa` the way the inFAMOUS project does. It carries an ad-hoc signature declaring the two memory entitlements for a sideloader to preserve when it signs. Both archives contain the same set of games. The project includes an entitlement template for the guest memory reservation in `apple/NFSPS3.entitlements`. Device signing, entitlement availability and memory limits depend on the provisioning used by the sideloader. This build was tested on simulators only.

For the iPhone or iPad simulator, build the dependencies for `iphonesimulator` and pass `--sdk iphonesimulator`. For a macOS app, provide the matching ARM64 static dependencies under `$DEPS/macosx` and pass `--sdk macosx`. Both produce `app-<sdk>/app/NFSPS3.app` in the main work directory.

The app builder downloads the pinned FFmpeg 9.0.2 source archive from ffmpeg.org, verifies its SHA-256 and builds the MPEG-2 decoder and pixel converter as ARM64 static libraries under the dependency directory for the selected SDK. The first build needs network access, `curl`, `tar` and `make`. Later builds reuse the installed libraries. Guest movie packets come from the imported disc.

## Porting another revision

A new disc needs verified title/version and executable hashes, PPU function discovery, native SPU images and overlays, and tests against that revision's PS3 services and graphics use. The loader selects one title's function table, so addresses reused between games can coexist. Unregistered SPU instructions stop that execution path and report the missing address. Any simulator local-store snapshots collected using `NFS_SPU_DIAGNOSTICS` are private game-derived data.
