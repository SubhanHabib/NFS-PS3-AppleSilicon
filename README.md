<h1 align="center">NFS PS3 Recomps for iPad and iPhone</h1>

<p align="center">
  <strong>Need for Speed PS3 games on your iPad and iPhone, running natively.</strong><br>
  Each game's PS3 code is recompiled ahead of time into native Apple Silicon code and drawn with Metal. Not an emulator.
</p>

<p align="center">
  <a href="https://github.com/sp00nznet/ps3recomp"><img src="https://img.shields.io/badge/uses-ps3recomp-e8a317" alt="Uses ps3recomp"></a>
</p>

<p align="center">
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
- **Races, with problems:** Shift, Hot Pursuit (2010) and Most Wanted (2012) (see [Status](#status))
- **Free roam only:** Rivals
- **Main menu only:** The Run
- **Not tried:** Shift 2: Unleashed (no disc yet)
- **Game files are not included.** You choose your own copy of each game in the app. The app copies what it needs from it

## Install

1. Download `NFS-PS3-Recomps.ipa` from the [Releases](https://github.com/username-promised-to-me-3000-years-ago/NFS-PS3-AppleSilicon/releases) page
2. Install it with [SideStore](https://sidestore.io), [AltStore](https://altstore.io) or [Sideloadly](https://sideloadly.io)
   - With a free Apple ID you must refresh the app every 7 days. The tool does this for you
3. Open **NFS PS3 Recomps** and [add your game](#add-your-game)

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

Checked on 23 December 2026, on iPad Pro M4. Every PS3 Need for Speed game, oldest first. "Our disc" is the copy the port is made from. Other regions need their own build.

| Year | Game | Our disc | Status |
| --- | --- | --- | --- |
| 2006 | Carbon | USA, `BLUS30016` | Playable. A full 2-lap race at 60 fps with no errors (22 Dec 2026) |
| 2007 | ProStreet | Europe, `BLES00175` | Playable. Races at 60 fps with no faults (22 Dec 2026) |
| 2008 | Undercover | Europe, `BLES00449` | Playable. Opening chase at 40 to 60 fps (22 Dec 2026) |
| 2009 | Shift | Europe, `BLES00682` | Races at 58 to 60 fps, and the save loads after a restart (22 Dec 2026). Finishing a race not checked yet |
| 2010 | Hot Pursuit | Europe, `BLES00949` | Races at 30 fps, the game's own cap, with no crash. The see-through car is fixed (23 Dec 2026). A faint white glow around the car is left |
| 2011 | Shift 2: Unleashed | No disc yet | Not tried |
| 2011 | The Run | Europe, `BLES01298` | Main menu at 32 fps (23 Dec 2026). Story mode hangs on its first loading screen, so no race yet |
| 2012 | Most Wanted | Europe, `BLES01660` | Races at 26 to 28 fps (22 Dec 2026). Smears fixed. Black squares and a ghost outline on the car are left |
| 2013 | Rivals | Europe, `BLES01894` | Free roam only: about 18 fps, no crash in 15 minutes, the save loads (22 Dec 2026). In races your car won't move |

- **Europe discs:** ProStreet, Undercover, Shift, Hot Pursuit, The Run, Most Wanted (2012), Rivals
- **USA discs:** Carbon
- **Not tried yet:** Shift 2: Unleashed
- **Missing discs:** Shift 2: Unleashed

Known issues:

- Rivals: races start, but your car stays at 0 mph
- The Run: story mode hangs on its first loading screen. Challenge Series stays locked until story stage 1
- Most Wanted (2012): black squares and a ghost outline on the car
- Hot Pursuit: a faint white glow around the car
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

This project has no connection to Electronic Arts or Sony. It contains no game data and no console firmware. You need your own copy of each game. Third-party licenses are in `THIRD_PARTY_NOTICES.txt` inside the app.
