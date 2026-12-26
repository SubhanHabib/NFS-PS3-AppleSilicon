<h1 align="center">NFS PS3 for iPad and iPhone</h1>

<p align="center">
  <strong>Need for Speed PS3 games on your iPad and iPhone, running natively.</strong><br>
  Each game's PS3 code is recompiled ahead of time into native Apple Silicon code and drawn with Metal. Not an emulator.
</p>

<p align="center">
  <a href="https://github.com/sp00nznet/ps3recomp"><img src="https://img.shields.io/badge/uses-ps3recomp-e8a317" alt="Uses ps3recomp"></a>
</p>

<p align="center">
  <a href="#pictures">Pictures</a> ·
  <a href="#install">Install</a> ·
  <a href="#add-your-game">Add your game</a> ·
  <a href="#playing">Playing</a> ·
  <a href="#status">Status</a> ·
  <a href="#performance">Performance</a> ·
  <a href="#build-it-yourself">Build it yourself</a>
</p>

## What is this?

One app for several Need for Speed games from the PS3. Each game's code is recompiled ahead of time into native ARM code, so it runs as a normal app. No emulator, no JIT.

- **Works now:** Carbon, ProStreet and Undercover
- **Races, with problems:** Shift, Hot Pursuit (2010), Most Wanted (2012) and Rivals (see [Status](#status))
- **Main menu only:** The Run
- **Not tried:** Shift 2: Unleashed (no disc yet)
- **Planned:** Apple TV 4K (2022 model and newer). Not built yet
- **Game files are not included.** You choose your own copy of each game in the app. The app copies what it needs from it

## Pictures

| | iPhone | iPad |
| --- | --- | --- |
| Game list | <img src="docs/pictures/ps3-menu-iphone-sideways.jpg" alt="PS3 game list on iPhone" width="400"> | <img src="docs/pictures/ps3-menu-ipad-sideways.jpg" alt="PS3 game list on iPad" width="400"> |
| Menu during a game | <img src="docs/pictures/ps3-pause-iphone-sideways.jpg" alt="PS3 menu during a game on iPhone" width="400"> | <img src="docs/pictures/ps3-pause-ipad-sideways.jpg" alt="PS3 menu during a game on iPad" width="400"> |
| In a game, Racing touch controls | <img src="docs/pictures/racing-iphone-sideways.jpg" alt="Racing touch controls over a race track on iPhone" width="400"> | <img src="docs/pictures/racing-ipad-sideways.jpg" alt="Racing touch controls over a race track on iPad" width="400"> |

On an iPhone held upright the game sits at the top and the full controller below it:

<img src="docs/pictures/playstation-iphone-upright.jpg" alt="PlayStation touch controls on iPhone, upright" width="200">

The menus and touch controls are drawn on a Mac by the app's own code. The device frames are drawings. A photo stands in for the game and the game names are made up, so no game art is shown. Photo: "Curving asphalt race track" by Thomas De Giorgio on [Unsplash](https://unsplash.com/photos/5nEhKSKhnR0).

## Install

1. Download `NFS-PS3-Recomps.ipa` from the [Releases](https://github.com/username-promised-to-me-3000-years-ago/NFS-PS3-AppleSilicon/releases) page
2. Install it with [SideStore](https://sidestore.io), [AltStore](https://altstore.io) or [Sideloadly](https://sideloadly.io)
   - With a free Apple ID you must refresh the app every 7 days. The tool does this for you
3. Open **NFS PS3** and [add your game](#add-your-game)

You need iPadOS or iOS 16 or newer.

The app needs two memory permissions from Apple ("Extended Virtual Addressing" and "Increased Memory Limit"). It has only been tested with a paid Apple Developer account. With a free Apple ID these may not be granted, and then the app can't start. If that happens to you, please open an issue.

## Add your game

You need your own copy of the game. Only these discs work, because each one is checked against the disc it was made from:

| Game | Region | Title ID | Disc version |
| --- | --- | --- | --- |
| ProStreet | Europe | `BLES00175` | 01.00 |
| Carbon | USA | `BLUS30016` | 01.00 |
| Undercover | Europe | `BLES00449` | 01.00 |
| Shift | Europe | `BLES00682` | 01.00 |
| Hot Pursuit | Europe | `BLES00949` or `BLES00950` | 01.00 |
| Most Wanted (2012) | Europe | `BLES01660` | 01.00 |
| Rivals | Europe | `BLES01894` | 01.01 |
| The Run | Europe | `BLES01298` | 01.01 |

Your copy can be one of these:

- a disc image (`.iso`)
- a game folder (the one with `PS3_GAME` inside)

Then:

1. Put your copy on the device first, or on a USB drive. Use the Files app, or Finder → your device → Files
2. In the app, tap **Choose ISO or game folder** and pick your copy
3. Wait while it unpacks the game onto your device. It needs free space about the size of the game
4. The game shows in the list. Tap **Play**

Your own file isn't changed. After this the app doesn't need it, so you can delete it.

- **Encrypted disc image** (a 1:1 copy of the disc): it also needs the disc key (`.dkey`). Put the key next to the image with the same name and it's found by itself. If not, the app asks you for it
- **Wrong disc?** It's probably a different region or version. Only the discs in the table work for now

## Playing

- Connect a controller: MFi, Xbox, DualShock 4 and DualSense should all work
- Touch controls show up when no controller is connected. Pick the layout (PlayStation, Xbox or Racing) in the settings
- **In-game menu:** tap MENU on the touch controls. It pauses the game
- **Settings** are in the library and in the in-game menu:
  - **Game resolution:** Best for each game (default), 640 × 360 (lightest), 960 × 540 or 1280 × 720 (PS3 native)
  - **Output resolution:** Up to 1080p, or Full screen resolution
  - **Upscaling:** MetalFX Temporal, MetalFX Spatial or Off. The choices depend on your device
  - **Frame rate:** Unlocked (fastest), 30 fps steady (as on PS3) or 60 fps (may stutter)
  - **Performance stats:** shows the frame rate in the top-left corner
  - **Frame QoS** is automatic: in ProStreet and Undercover the app gives the thread that makes each frame top priority. There is no setting for it
- Your games, saves and settings are kept inside the app. Deleting the app deletes them

## Status

Checked on 26 December 2026, on iPad Pro M4. Every PS3 Need for Speed game, oldest first, with each region it came out in. Disc codes are as printed on the case, from Redump's disc list (libretro database copy, November 2026). "(ours)" marks the disc the port is built from. Each disc code needs its own build, so every other code is not tested yet.

| Year | Game | Region | Disc code | Status |
| --- | --- | --- | --- | --- |
| 2006 | Carbon | USA | `BLUS-30016` (ours) | Playable |
|  |  | Europe | `BLES-00020` | Not tested (no disc) |
|  |  | Japan | `BLJM-60014`, `BLJM-60044`, `BLJM-61025` | Not tested (no disc) |
|  |  | Asia | `BLAS-50003` | Not tested (no disc) |
| 2007 | ProStreet | Europe | `BLES-00175` (ours) | Playable |
|  |  | Europe | `BLES-00176` | Not tested (no disc) |
|  |  | USA | `BLUS-30066` | Not tested (no disc) |
|  |  | Russia | `BLES-00177` | Not tested (no disc) |
|  |  | Japan | `BLJM-60059` | Not tested (no disc) |
| 2008 | Undercover | Europe | `BLES-00449` (ours) | Playable |
|  |  | Europe | `BLES-00450` | Not tested (no disc) |
|  |  | USA and Asia | `BLUS-30248`, `BLAS-50080`, `BLKS-20096` | Not tested (no disc) |
|  |  | Japan | `BLJM-60115` | Not tested (no disc) |
|  |  | Asia | `BLAS-50081` | Not tested (no disc) |
| 2009 | Shift | Europe | `BLES-00682` (ours) | Races |
|  |  | USA and Asia | `BLUS-30391`, `BLAS-50136` | Not tested (no disc) |
|  |  | UK | `BLES-00681` | Not tested (no disc) |
|  |  | Japan | `BLJM-60167`, `BLJM-60262` | Not tested (no disc) |
| 2010 | Hot Pursuit | Europe and Australia | `BLES-00949` (ours) | Races |
|  |  | USA and Asia | `BLUS-30566`, `BLAS-50263` | Not tested (no disc) |
|  |  | Europe | `BLES-00950` | Not tested (no disc) |
|  |  | Japan | `BLJM-60421` | Not tested (no disc) |
|  |  | Asia | `BLAS-50265`, `BLAS-50266` | Not tested (no disc) |
| 2011 | Shift 2: Unleashed | USA | `BLUS-30580` | Not tested (no disc) |
|  |  | Europe | `BLES-01066` | Not tested (no disc) |
| 2011 | The Run | Europe | `BLES-01298` (ours) | Menus only |
|  |  | USA and Asia | `BLUS-30757`, `BLAS-50401` | Not tested (no disc) |
|  |  | Japan | `BLJM-60533` | Not tested (no disc) |
| 2012 | Most Wanted | UK | `BLES-01660` (ours) | Races |
|  |  | USA | `BLUS-31010` | Not tested (no disc) |
|  |  | Europe | `BLES-01659` | Not tested (no disc) |
|  |  | Japan | `BLJM-60519`, `BLJM-61099` | Not tested (no disc) |
|  |  | Asia | `BLAS-50482` | Not tested (no disc) |
| 2013 | Rivals | Europe and Australia | `BLES-01894` (ours) | Races, slow |
|  |  | USA | `BLUS-31201` | Not tested (no disc) |
|  |  | Japan | `BLJM-61070` | Not tested (no disc) |

Our discs:

- **Carbon** (`BLUS-30016`): playable. A full 2-lap race at 60 fps with no errors (22 Dec 2026)
- **ProStreet** (`BLES-00175`): playable. Races at 60 fps with no faults (22 Dec 2026)
- **Undercover** (`BLES-00449`): playable. Opening chase at 40 to 60 fps (22 Dec 2026)
- **Shift** (`BLES-00682`): races at 58 to 60 fps, and the save loads after a restart (22 Dec 2026). Finishing a race not checked yet
- **Hot Pursuit** (`BLES-00949`): races at 28 to 30 fps (30 is the game's own cap), with no crash. The see-through car is fixed (23 Dec 2026). The white car paint is fixed (25 Dec 2026), but not yet checked while driving, on other routes or at night
- **The Run** (`BLES-01298`): main menu at 32 fps (23 Dec 2026). A main menu freeze is fixed (26 Dec 2026), not in the app yet. Story mode still stops on its first loading screen, so no race yet
- **Most Wanted (2012)** (`BLES-01660`): 20 minutes of racing at 26 to 30 fps with no crash (25 Dec 2026). The see-through car and white squares in the sky are fixed. Black blocks behind the car are fixed on the Mac (26 Dec 2026), not in the app yet
- **Rivals** (`BLES-01894`): races now drive and checkpoints count (25 Dec 2026), but only at 4 to 18 fps, with grey patches on the road. The save loads (22 Dec 2026)
- **Missing discs:** Shift 2: Unleashed, in any region

Known issues:

- Rivals: races run at only 4 to 18 fps, with grey patches on the road
- The Run: story mode stops on its first loading screen. Challenge Series stays locked until story stage 1
- Most Wanted (2012): black blocks behind the car, until the Mac fix reaches the app
- Shift: finishing a race is not checked yet
- The device gets slower when it's hot

## Performance

| Game | Device | Game resolution | Upscaling | Frame rate | Average fps |
| --- | --- | --- | --- | --- | --- |
| ProStreet | iPad Pro M4 | 720p | Spatial | Unlocked | 59.1 |
| Carbon | iPad Pro M4 | 720p | Spatial | Unlocked | 61.7 |
| Undercover | iPad Pro M4 | 720p | Spatial | Unlocked | 40.9 |
| Undercover | iPad Pro M4 | 540p | Spatial | Unlocked | 46.0 |
| Shift | iPad Pro M4 | 720p | Spatial | Unlocked | 55 |
| ProStreet | iPhone 16 Pro | 360p | Spatial | Unlocked | 38.3 |
| ProStreet | iPhone 16 Pro | 540p | Spatial | Unlocked | 45.2 |
| ProStreet | iPhone 16 Pro | 720p | Spatial | Unlocked | 42.0 |
| Carbon | iPhone 16 Pro | 360p | Spatial | Unlocked | 57.8 |
| Carbon | iPhone 16 Pro | 540p | Spatial | Unlocked | 60.0 |
| Carbon | iPhone 16 Pro | 720p | Spatial | Unlocked | 59.6 |
| Undercover | iPhone 16 Pro | 360p | Spatial | Unlocked | 26.2 |
| Undercover | iPhone 16 Pro | 540p | Spatial | Unlocked | 28.8 |
| Undercover | iPhone 16 Pro | 720p | Spatial | Unlocked | 22.6 |

Measured on 2 December 2026 with build v86, in a race (ProStreet: a quarter-mile drag), over 40 to 110 seconds each. The device was cool.

The iPhone rows were measured on 2 and 3 December 2026 with builds 88 and 90, in a race. ProStreet and Undercover are held back by the phone's CPU and heat, not by the game resolution: the phone was hot in the Undercover runs, and a cooler Undercover run at 720p reached 35.5. Shift has not been measured on the iPhone yet.

## Build it yourself

See [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md).

## Legal

Our code is under the MIT licence: see [LICENSE](LICENSE).

This project has no connection to Electronic Arts or Sony. It contains no game data and no console firmware. You need your own copy of each game. Third-party licenses are in `THIRD_PARTY_NOTICES.txt` inside the app.
