# NFS PS3 recompilation for Apple Silicon

The first development target is the European PS3 disc of Need for Speed ProStreet, `BLES00175` v1.00. The local build script runs ps3recomp on a developer's own copy and compiles the generated sources for a physical arm64 iPhone or iPad. Its output is a private static library for native port development. Boot, graphics and gameplay still need integration.

## Reproduce the compiler check

On a Mac with Xcode and Python 3.10 or later, use the ps3recomp toolkit from the Apple Silicon inFAMOUS fork. The check was developed against the toolkit in checkout `d691bc080755` of that fork. Supply the directory that contains `PS3_GAME`, the `PS3_GAME` directory itself, or a decrypted PPU ELF. A retail `EBOOT.BIN` requires the RPCS3 executable. RPCS3 operates on a private copy.

```sh
python3 tools/build_ios_objects.py "/path/to/your/ProStreet folder" \
  --ps3recomp "/path/to/inFAMOUSreborn/ps3recomp" \
  --rpcs3 "/path/to/RPCS3.app/Contents/MacOS/rpcs3"
```

Add `--compare-elf "/path/to/another/EBOOT.elf"` to count identical PlayStation system imports by library and numeric function ID. Each invocation creates a private directory under `~/Library/Application Support/NFS PS3 Recomps/PrivateBuilds`. It contains the generated code, compiler and translation logs, and `libGuest-ios-arm64.a`. These are local build products and contain material derived from the player's game. The public source tree contains the build recipe.

The archive is compiled without optimization to check that each translation unit builds. A successful archive can still contain untranslated instructions or unresolved runtime calls. The scan covers SPU programs embedded in the input executable. Additional programs can be loaded from other game files at runtime.

## ProStreet baseline

For the supplied European disc, the lifter emitted 11 PPU C++ files and found 3 embedded SPU programs. All 14 translation units compiled for the iOS device target. The output contains 20 explicitly untranslated PPU vector operations across four opcode labels. It also contains 11,922 PPU and 11 SPU raw-word placeholders. Some raw words in an executable segment can be data. Their reachability needs testing before estimating how much guest code they affect.

Of ProStreet's 198 firmware imports across 15 libraries, 88 also appear in the European inFAMOUS main executable. The overlapping imports include all 14 ProStreet filesystem imports, 11 of its 19 graphics imports and 7 of its 9 audio imports. This measures shared interfaces. Runtime behavior and performance need verification in a race on a physical iPhone.

## End-user packaging

A shared library screen and ISO or JB-folder importer can serve multiple verified disc revisions. An ordinary iPhone or iPad app can execute pre-signed native game functions, or it can interpret instructions imported as data. For the ps3recomp native path, the personal app build has to include and sign each selected game's translated functions before installation. A generic, game-code-free IPA with phone-only import would need a different execution backend. The current developer tool takes a JB folder or ELF and targets the first path.
