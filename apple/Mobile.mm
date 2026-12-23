#import <UIKit/UIKit.h>
#import <QuartzCore/CAMetalLayer.h>
#import <UniformTypeIdentifiers/UniformTypeIdentifiers.h>
#import <GameController/GameController.h>
#if __has_include(<MetalFX/MetalFX.h>)
#import <MetalFX/MetalFX.h>
#endif
#import "GameHost.h"
#include <string.h>
#include <unistd.h>
#include <malloc/malloc.h>
#include <SDL3/SDL.h>
#define SDL_MAIN_HANDLED
#include <SDL3/SDL_main.h>
#include "rsx_metal_backend.h"

#import "PSTouchCore.h"
#import "PSTouchLauncher.h"
#import "PSTouchSaves-Swift.h"  // "Sync saves" (after UIKit: the header names UIKit types)
#import <WebKit/WebKit.h>
// Build 12: the library page loops a background video. A hidden view stays in the window, so WebKit
// kept decoding and drawing it all through play: on the iPhone its GPU and page processes used about
// 40 % of a core in a race (ph-ps100am, Instruments Activity Monitor). While a game runs, the page's
// media is suspended and the library view leaves the window; both come back if the game stops.
// NFS_LAUNCHER_KEEP=1 (test only) keeps the old way (view only hidden).
static void launcherMediaSuspended(UIView *v, BOOL suspended) {
    if ([v isKindOfClass:WKWebView.class]) [(WKWebView *)v setAllMediaPlaybackSuspended:suspended completionHandler:nil];
    for (UIView *s in v.subviews) launcherMediaSuspended(s, suspended);
}
static BOOL launcherKeep(void) {
    return [NSProcessInfo.processInfo.environment[@"NFS_LAUNCHER_KEEP"] isEqual:@"1"];
}
extern "C" void nfs_frame_clock_set_paused(int paused);
extern "C" int nfs_frame_clock_parked(void);
extern "C" void cellPad_set_touch_state(int on, unsigned buttons, unsigned lx, unsigned ly, unsigned rx, unsigned ry);
extern "C" void ps3recomp_pad_set_touch_triggers(unsigned l2, unsigned r2);   // analog racing pedals
// Graphics settings while the game runs (tools/patches/rsx-live-render-scale.patch,
// tools/patches/metal-live-upscaler.patch). Both are taken at the next frame.
extern "C" void rsx_engine_set_render_scale(double percent);
extern "C" void nfs_metal_set_upscaler(int mode);
static NSString *const sceneKey = @"NFSSceneResolution";
static NSString *const outputKey = @"NFSOutputResolution";
static NSString *const scalerKey = @"NFSUpscaler";
// Frame pacing (apple/FramePace.m): "unlocked" (default since Build 20), "30"
// (as on PS3) or "60".
static NSString *const rateKey = @"NFSFrameRate";
#include "FramePace.h"
// Touch controls layout (PSTouch-iOS): the library row sets the default for
// every game; the in-game row sets this game's own choice.
static NSString *const touchKey = @"touchLayout";
// Performance stats in the top-left corner (RGPStatsView): "off" (default) or "on".
// Saved as the shared package's Bool, so every app using PSTouch-iOS agrees.
#define statsKey RGPPerformanceStatsKey
#define SETTING_KEYS @[sceneKey,outputKey,scalerKey,rateKey,statsKey]

static NSString *graphicsValue(NSString *key) {
    if ([key isEqual:statsKey]) return [NSUserDefaults.standardUserDefaults boolForKey:statsKey] ? @"on" : @"off";
    NSString *value = [NSUserDefaults.standardUserDefaults stringForKey:key];
    if (value) return value;
    if ([key isEqual:sceneKey]) return @"auto";
    if ([key isEqual:outputKey]) return @"1920";
    if ([key isEqual:rateKey]) return @"unlocked";
    return @"spatial";
}

// Game resolution is a percentage of 720p: 50 (640 x 360), 75 (960 x 540) or
// 100 (1280 x 720). "auto" (the default) uses each game's own best value.
// Build 10: 1280 x 720 for all three games on iPhone and iPad. The games are
// limited by the CPU, not the GPU: at 720p the GPU was 23 % busy on the iPhone
// 16 Pro (ProStreet) and 9-25 % on the M4 iPad (all three), so a smaller scene
// does not raise the frame rate. Undercover's lighting band below 100 % is
// fixed, so every size works for it. Keep the per-game hook for later.
static NSString *bestScene(const Game *game) {
    (void)game;
    return @"100";
}
// The value the game draws at: the saved choice, or the game's best.
static NSString *sceneValue(const Game *game) {
    NSString *value = graphicsValue(sceneKey);
    return [value isEqual:@"auto"] ? bestScene(game) : value;
}
// Builds before 10 offered 62.5 (800 x 450). A saved 62.5 moves once to the
// nearest choice: 50 and 75 are equally far in scale, and 640 x 360 is nearer
// in pixels (230,400 and 518,400 against 360,000).
static void migrateSceneSetting(void) {
    NSUserDefaults *defaults = NSUserDefaults.standardUserDefaults;
    NSString *saved = [defaults stringForKey:sceneKey];
    if (!saved || [@[@"auto", @"50", @"75", @"100"] containsObject:saved]) return;
    NSString *next = saved.doubleValue >= 87.5 ? @"100" : saved.doubleValue > 62.5 ? @"75" : @"50";
    [defaults setObject:next forKey:sceneKey];
    fprintf(stderr, "[nfs] saved game resolution %s%% moved to %s%%\n", saved.UTF8String, next.UTF8String);
}
// Build 11: MetalFX Temporal is no longer offered. The games give no motion
// vectors, so the scaler works from guessed motion and a sub-pixel jitter. That
// made the whole picture shimmer in an 8-frame cycle (seen as flicker on iPhone
// and iPad), and it was softer than Spatial. A saved "temporal" moves to
// "spatial". NFS_UPSCALER=temporal still selects it for one launch (tests).
static void migrateScalerSetting(void) {
    NSUserDefaults *defaults = NSUserDefaults.standardUserDefaults;
    if (![[defaults stringForKey:scalerKey] isEqual:@"temporal"]) return;
    [defaults setObject:@"spatial" forKey:scalerKey];
    fprintf(stderr, "[nfs] saved upscaling temporal moved to spatial\n");
}
// Build 20: the frame rate is unlocked by default (the user asked for it). A
// saved "30" from an older build moves to "unlocked" once; a later choice of
// 30 or 60 in the menu is kept.
static void migrateRateSetting(void) {
    NSUserDefaults *defaults = NSUserDefaults.standardUserDefaults;
    if ([defaults boolForKey:@"NFSFrameRateUnlockedB20"]) return;
    [defaults setBool:YES forKey:@"NFSFrameRateUnlockedB20"];
    if (![[defaults stringForKey:rateKey] isEqual:@"30"]) return;
    [defaults setObject:@"unlocked" forKey:rateKey];
    fprintf(stderr, "[nfs] saved frame rate 30 moved to unlocked\n");
}

@interface MetalSurface : UIView
@property(nonatomic) CGFloat outputWidthLimit;
@end
@implementation MetalSurface
+ (Class)layerClass { return CAMetalLayer.class; }
// The drawable is sized in the screen's pixels. The in-game menu covers the
// game and takes this view out of the window while it is open. A setting
// changed there used to size the drawable with no screen, so at 1x: the
// screen's size in points (874 x 402 on an iPhone 16 Pro), a third of its
// pixels each way, stretched to fill it. Every game resolution then looked
// the same. Off the window, wait until the view is back (didMoveToWindow).
- (void)layoutSubviews {
    [super layoutSubviews];
    CAMetalLayer *layer = (CAMetalLayer *)self.layer;
    UIScreen *screen = self.window.windowScene.screen;
    if (!screen) return;
    CGFloat scale = screen.scale;
    CGSize size = CGSizeMake(self.bounds.size.width * scale, self.bounds.size.height * scale);
    if (size.width <= 0 || size.height <= 0) return;
    CGFloat gameWidth = MIN(size.width, size.height * 16.0 / 9.0);
    CGFloat ratio = self.outputWidthLimit > 0 ? MIN(1, self.outputWidthLimit / gameWidth) : 1;
    CGSize pixels = CGSizeMake(round(size.width * ratio), round(size.height * ratio));
    if (!CGSizeEqualToSize(layer.drawableSize, pixels)) layer.drawableSize = pixels;
}
- (void)didMoveToWindow {
    [super didMoveToWindow];
    if (self.window) [self setNeedsLayout];
}
@end

@interface Library : UIViewController <UIDocumentPickerDelegate>
@property(nonatomic,strong) UIViewController *launcher;
@property(nonatomic,copy) NSArray *entries;
@property(nonatomic,copy) NSString *message;
@property(nonatomic,strong) NSNumber *fraction;
@property(nonatomic,strong) NSURL *pendingDisc;
@property(nonatomic,strong) NSTimer *pumpTimer;
@property(nonatomic) BOOL running, choosingKey, backgrounded;
@property(nonatomic) const Game *selected;
@property(nonatomic,strong) MetalSurface *surface;
@property(nonatomic,strong) RGPControllerView *pad;
@property(nonatomic,strong) RGPStatsView *stats;
@property(nonatomic) BOOL menuOpen, hasGamepad, quitArmed;
@property(nonatomic,copy) NSString *touchOverride;
@end
@implementation Library
// NFS_ORIENTATION=landscape (test only): hold the app in landscape, as a player does.
// NFS_ORIENTATION=portrait (test only, Build 12): hold it in portrait, so timed runs on a phone that
// lies sideways show the same picture as the portrait runs before (ph-ps100am turned at launch).
- (UIInterfaceOrientationMask)supportedInterfaceOrientations {
    NSString *o = NSProcessInfo.processInfo.environment[@"NFS_ORIENTATION"];
    if ([o isEqual:@"landscape"])
        return UIInterfaceOrientationMaskLandscape;
    if ([o isEqual:@"portrait"])
        return UIInterfaceOrientationMaskPortrait;
    return [super supportedInterfaceOrientations];
}
- (NSArray *)optionsFor:(NSString *)key {
    if ([key isEqual:sceneKey]) return @[@"auto", @"50", @"75", @"100"];
    if ([key isEqual:outputKey]) return @[@"1920", @"0"];
    if ([key isEqual:rateKey]) return @[@"unlocked", @"30", @"60"];
    if ([key isEqual:statsKey]) return @[@"off", @"on"];
#if __has_include(<MetalFX/MetalFX.h>)
    // No "temporal" (Build 11): see migrateScalerSetting.
    return @[@"spatial", @"linear"];
#else
    return @[@"linear"];
#endif
}
- (void)reloadEntries {
    NSMutableArray *rows = [NSMutableArray array];
    for (unsigned i=0; i<gameCount; i++) {
        NSString *key = @(games[i].id);
        if (installedGame(key)) [rows addObject:@{@"id":key, @"title":[@"Play " stringByAppendingString:@(games[i].title)], @"play":@"1"}];
    }
    [rows addObject:@{@"id":@"import", @"title":@"Choose ISO or game folder", @"icon":@"folder.badge.plus"}];
    [rows addObjectsFromArray:[self settingRows:nil]];
    // Manage games: every game folder with its size and a Delete row (saves are kept).
    [rows addObjectsFromArray:RGPStorageRows(storedGames(), gameLibrary().path)];
    self.entries = rows;
}
// The graphics rows, shown in the library and in the in-game menu. game is the
// running title (nil in the library).
- (NSArray *)settingRows:(const Game *)game {
    NSDictionary *labels = @{sceneKey:@"Game resolution", outputKey:@"Output resolution", scalerKey:@"Upscaling", rateKey:@"Frame rate", statsKey:@"Performance stats"};
    NSDictionary *values = @{@"auto":@"Best for each game", @"50":@"640 × 360 (lightest)", @"75":@"960 × 540", @"100":@"1280 × 720 (PS3 native)",
                             @"1920":@"Up to 1080p", @"0":@"Full screen resolution",
                             @"temporal":@"MetalFX Temporal", @"spatial":@"MetalFX Spatial", @"linear":@"Off",
                             @"30":@"30 fps, steady (as on PS3)", @"60":@"60 fps (may stutter)", @"unlocked":@"Unlocked (fastest)",
                             @"off":@"Off", @"on":@"On (top-left corner)"};
    NSMutableArray *rows = [NSMutableArray array];
    for (NSString *key in SETTING_KEYS) {
        NSArray *options = [self optionsFor:key];
        NSString *value = graphicsValue(key);
        if (![options containsObject:value]) value = options.firstObject;
        NSString *detail = values[value];
        // In a game, "Best for each game" also says which size that is.
        if ([key isEqual:sceneKey] && game && [value isEqual:@"auto"])
            detail = [NSString stringWithFormat:@"Best: %@", [values[bestScene(game)] componentsSeparatedByString:@" ("].firstObject];
        [rows addObject:@{@"id":key, @"title":labels[key], @"group":game ? @"Graphics" : @"Settings", @"detail":detail, @"icon":@"slider.horizontal.3"}];
    }
    [rows addObject:@{@"id":touchKey, @"title":RGPTouchLayoutMenuTitle, @"group":game ? @"Controls" : @"Settings",
                      @"detail":RGPTouchLayoutDetail(game ? @(game->id) : nil), @"icon":RGPTouchLayoutMenuIcon}];
    // Saves on other devices: a folder in iCloud Drive (or Google Drive, Dropbox), the same row as PS1 and PS2.
    if (!game && PSTouchSaveSync.shared.canChooseFolder)
        [rows addObject:@{@"id":@"sync-saves", @"title":@"Sync saves", @"group":@"Settings",
                          @"detail":PSTouchSaveSync.shared.settingDetail, @"icon":@"arrow.triangle.2.circlepath"}];
    return rows;
}
// Next value of a setting, saved. Returns the new value.
- (NSString *)cycleSetting:(NSString *)key {
    NSArray *options = [self optionsFor:key];
    NSUInteger i = [options indexOfObject:graphicsValue(key)];
    NSString *next = options[(i == NSNotFound ? 0 : i + 1) % options.count];
    if ([key isEqual:statsKey]) [NSUserDefaults.standardUserDefaults setBool:[next isEqual:@"on"] forKey:key];
    else [NSUserDefaults.standardUserDefaults setObject:next forKey:key];
    return next;
}
static int upscalerMode(NSString *value) {
    return [value isEqual:@"temporal"] ? 2 : [value isEqual:@"spatial"] ? 1 : 0;
}
- (void)refreshLauncher {
    NSDictionary *model = @{@"items": self.entries, @"message":self.message ?: @"", @"busy":@(self.fraction != nil || self.running),
                            @"progress":self.fraction ?: NSNull.null};
    __weak Library *host = self;
    void (^action)(NSString *) = ^(NSString *key) {
        Library *owner = host;
        if (!owner || owner.running || owner.fraction || owner.presentedViewController) return;
        if ([key isEqual:@"import"]) { [owner selectOrPlay]; return; }
        if ([key isEqual:touchKey]) { RGPTouchLayoutMenuSelect(nil); [owner reloadEntries]; [owner refreshLauncher]; return; }
        if ([key isEqual:@"sync-saves"]) {
            [PSTouchSaveSync.shared chooseFolderWithCompletion:^(BOOL changed) {
                Library *later = host;
                if (changed && later) { [later reloadEntries]; [later refreshLauncher]; }
            }];
            return;
        }
        if ([SETTING_KEYS containsObject:key]) {
            [owner cycleSetting:key];
            [owner reloadEntries]; [owner refreshLauncher]; return;
        }
        if (RGPStorageHandle(key)) return;
        owner.selected = installedGame(key);
        if (owner.selected) [owner launch];
    };
    if (self.launcher) { RGPUpdateLauncher((__bridge void *)self.launcher, model, action); return; }
    self.launcher = (__bridge_transfer UIViewController *)RGPCreateLauncher(model, action);
    [self addChildViewController:self.launcher];
    self.launcher.view.frame = self.view.bounds;
    self.launcher.view.autoresizingMask = UIViewAutoresizingFlexibleWidth | UIViewAutoresizingFlexibleHeight;
    [self.view addSubview:self.launcher.view];
    [self.launcher didMoveToParentViewController:self];
}
- (void)viewDidLoad {
    [super viewDidLoad]; migrateSceneSetting(); migrateScalerSetting(); migrateRateSetting(); [self reloadEntries]; [self refreshLauncher];
    __weak Library *weakSelf = self;
    RGPStorageSetObserver(^{ Library *owner = weakSelf; if (owner && !owner.running) { [owner reloadEntries]; [owner refreshLauncher]; } });
}
- (void)viewDidAppear:(BOOL)animated {
    [super viewDidAppear:animated];
    NSString *title = NSProcessInfo.processInfo.environment[@"NFS_PLAY_TITLE"];
    if (title.length && !self.running) {
        self.selected = installedGame(title);
        if (self.selected) { [self launch]; return; }
        self.message = [NSString stringWithFormat:@"No installed game matches %@.", title]; [self refreshLauncher];
    }
#if TARGET_OS_SIMULATOR
    static BOOL attempted = NO;
    NSString *fixture = NSProcessInfo.processInfo.environment[@"NFS_IMPORT_PATH"];
    if (fixture && !attempted && !self.running) {
        attempted = YES;
        [self performImport:[NSURL fileURLWithPath:fixture] key:nil];
    }
#endif
}
- (void)selectOrPlay {
    _choosingKey = NO;
    UIDocumentPickerViewController *picker = [[UIDocumentPickerViewController alloc] initForOpeningContentTypes:@[[UTType typeWithFilenameExtension:@"iso"],UTTypeFolder] asCopy:NO];
    picker.delegate = self;
    [self presentViewController:picker animated:YES completion:nil];
}
- (void)documentPickerWasCancelled:(UIDocumentPickerViewController *)picker {
    _choosingKey = NO; _pendingDisc = nil; self.fraction = nil; [self refreshLauncher];
}
- (void)documentPicker:(UIDocumentPickerViewController *)picker didPickDocumentsAtURLs:(NSArray<NSURL *> *)urls {
    NSURL *picked = urls.firstObject; if (!picked) return;
    if (_choosingKey) { _choosingKey = NO; [self performImport:_pendingDisc key:picked]; }
    else [self performImport:picked key:nil];
}
- (void)performImport:(NSURL *)disc key:(NSURL *)key {
    _pendingDisc = disc; self.fraction = @0; self.message = @"Checking disc…"; [self refreshLauncher];
    importDisc(disc, key, ^(double f, NSString *name) {
        self.fraction = @(f);
        self.message = [NSString stringWithFormat:@"Importing %.0f%% · %@",100*f,name]; [self refreshLauncher];
    }, ^(di_status status, NSString *message, const Game *game) {
        self.fraction = nil; self.message = message; [self reloadEntries]; [self refreshLauncher];
        if (status == DI_ERR_NEED_KEY || status == DI_ERR_BAD_KEY) {
            self.message = message;
            self.choosingKey = YES;
            UIDocumentPickerViewController *picker = [[UIDocumentPickerViewController alloc] initForOpeningContentTypes:@[UTTypeData] asCopy:NO];
            picker.delegate = self;
            [self presentViewController:picker animated:YES completion:nil];
        } else {
            self.pendingDisc = nil;
            if (status == DI_OK) { self.selected = game; [self launch]; }
            else self.message = message;
        }
    });
}
- (void)updatePadVisibility {
    if (!self.pad) return;
    BOOL forcedOff = [self.touchOverride isEqual:@"0"];
    BOOL autoHide = ![self.touchOverride isEqual:@"1"] && self.hasGamepad && !self.pad.separatePanel;
    BOOL inactive = self.view.window.windowScene.activationState != UISceneActivationStateForegroundActive;
    BOOL hide = forcedOff || autoHide || self.menuOpen || inactive;
    if (self.pad.hidden != hide) {
        self.pad.hidden = hide;
        [self.pad resetTouches];
    }
}
- (void)viewDidLayoutSubviews {
    [super viewDidLayoutSubviews];
    if (!self.pad) return;
    RGPLayout layout = RGPLayoutForView(self.view);
    self.surface.frame = layout.game;
    self.pad.frame = layout.controls;
    self.pad.separatePanel = layout.separate;
    self.pad.backgroundColor = layout.separate ? [UIColor colorWithWhite:0.065 alpha:1] : UIColor.clearColor;
    [self updatePadVisibility];
    [self placeStats];
    [self updateStatsDetail];
}
// The stats sit in the top-left corner of the game area, inside the safe area.
// They take no touches, so the controls under them still work.
- (void)placeStats {
    if (!self.stats.superview) return;
    UIEdgeInsets safe = self.view.safeAreaInsets;
    CGRect game = self.surface.frame;
    CGRect frame = self.stats.frame;
    frame.origin = CGPointMake(MAX(CGRectGetMinX(game), safe.left) + 6, MAX(CGRectGetMinY(game), safe.top) + 6);
    frame.size = self.stats.intrinsicContentSize;
    self.stats.frame = frame;
    [self.view bringSubviewToFront:self.stats];
}
// The last stats line: game resolution, output size, upscaler and frame rate.
- (void)updateStatsDetail {
    if (!self.surface || !self.selected) return;
    [self.surface layoutIfNeeded];
    double scene = sceneValue(self.selected).doubleValue / 100;
    CGSize out = ((CAMetalLayer *)self.surface.layer).drawableSize;
    NSString *scaler = upscalerMode(graphicsValue(scalerKey)) == 1 ? @"MetalFX Spatial" :
                       upscalerMode(graphicsValue(scalerKey)) == 2 ? @"MetalFX Temporal" : @"No upscaler";
    NSString *rate = graphicsValue(rateKey);
    RGPPerfSetDetail([NSString stringWithFormat:@"%.0f×%.0f → %.0f×%.0f · %@ · %@",
                      1280 * scene, 720 * scene, out.width, out.height, scaler,
                      [rate isEqual:@"unlocked"] ? @"Unlocked" : [rate stringByAppendingString:@" fps lock"]]);
}
// Show or hide the stats to match the saved setting. A hidden view is removed,
// so its timer stops.
- (void)updateStats {
    // NFS_PERF_STATS=1 (tests): show them without changing the saved setting.
    BOOL forced = [NSProcessInfo.processInfo.environment[@"NFS_PERF_STATS"] isEqual:@"1"];
    BOOL on = self.running && (forced || [graphicsValue(statsKey) isEqual:@"on"]);
    if (on && !self.stats) self.stats = [[RGPStatsView alloc] initWithFrame:CGRectZero];
    if (on && !self.stats.superview) {
        [self updateStatsDetail];
        [self.view addSubview:self.stats];
        [self placeStats];
    } else if (!on) {
        [self.stats removeFromSuperview];
    }
}
- (void)pump:(NSTimer *)timer {
    SDL_Event event;
    while (SDL_PollEvent(&event)) {}
    self.hasGamepad = SDL_HasGamepad();
    [self updatePadVisibility];
}
- (void)sceneActivityChanged:(NSNotification *)notification {
    [self updatePadVisibility];
}
- (void)launch {
    if (_running) return;
    _running = YES;
    [self refreshLauncher];
    self.view.backgroundColor = UIColor.blackColor;
    MetalSurface *surface = [[MetalSurface alloc] initWithFrame:self.view.bounds];
    NSString *output = NSProcessInfo.processInfo.environment[@"NFS_OUTPUT_WIDTH"] ?: graphicsValue(outputKey);
    surface.outputWidthLimit = output.doubleValue;
    setenv("RENDER_SCALE", sceneValue(self.selected).UTF8String, 0);
    // The in-game menu can change the scale without a restart.
    setenv("RENDER_SCALE_LIVE", "1", 0);
    setenv("NFS_UPSCALER", graphicsValue(scalerKey).UTF8String, 0);
    setenv("NFS_FRAME_RATE", [NSString stringWithFormat:@"%d", graphicsValue(rateKey).intValue].UTF8String, 0);
    nfs_frame_pace_set_display_hz((int)(self.view.window.screen.maximumFramesPerSecond ?: 60));
    self.surface = surface;
    [self.view insertSubview:surface atIndex:0];
    self.launcher.view.hidden = YES;
    if (!launcherKeep()) {
        launcherMediaSuspended(self.launcher.view, YES);
        [self.launcher.view removeFromSuperview];
    }
    SDL_SetMainReady();
    SDL_Init(SDL_INIT_AUDIO | SDL_INIT_GAMEPAD);
    self.touchOverride = NSProcessInfo.processInfo.environment[@"TOUCH_PAD"];
    self.hasGamepad = SDL_HasGamepad();
    self.pad = [[RGPControllerView alloc] initWithFrame:CGRectZero];
    __weak RGPControllerView *pad = self.pad;
    self.pad.onInput = ^(uint16_t buttons, int16_t lx, int16_t ly, int16_t rx, int16_t ry) {
        cellPad_set_touch_state(!pad.hidden, RGPPlayStationButtons(buttons),
                                RGPPlayStationAxis(lx), RGPPlayStationAxis(ly),
                                RGPPlayStationAxis(rx), RGPPlayStationAxis(ry));
    };
    // Racing pedals are analog: L2/R2 follow how high the finger is.
    self.pad.onPressure = ^(const uint8_t *libretro) {
        uint8_t ps[16];
        RGPPlayStationPressure(libretro, ps);
        ps3recomp_pad_set_touch_triggers(ps[8], ps[9]);
    };
    // The pad shows this game's saved layout and follows the menus.
    [self.pad followSavedLayoutForTitle:self.selected ? @(self.selected->id) : nil];
    __weak Library *host = self;
    self.pad.onMenu = ^{ [host showGameMenu]; };
    [self.view addSubview:self.pad];
    [self.view setNeedsLayout];
    [self.view layoutIfNeeded];
    [self updateStats];
    [self.pad resetTouches];
    [surface layoutIfNeeded];
    rsx_metal_backend_set_layer((__bridge void *)surface.layer);
    [NSNotificationCenter.defaultCenter addObserver:self selector:@selector(sceneActivityChanged:)
                                               name:UISceneDidActivateNotification object:self.view.window.windowScene];
    [NSNotificationCenter.defaultCenter addObserver:self selector:@selector(sceneWillDeactivate:)
                                               name:UISceneWillDeactivateNotification object:self.view.window.windowScene];
    [NSNotificationCenter.defaultCenter addObserver:self selector:@selector(enterBackground:)
                                               name:UIApplicationDidEnterBackgroundNotification object:nil];
    [NSNotificationCenter.defaultCenter addObserver:self selector:@selector(enterForeground:)
                                               name:UIApplicationWillEnterForegroundNotification object:nil];
    UIApplication.sharedApplication.idleTimerDisabled = YES;
    // Poll controller events on a short timer, as the inFAMOUS port does. A
    // display link would ask a ProMotion screen for its top refresh rate.
    NSString *pumpMs = NSProcessInfo.processInfo.environment[@"NFS_PUMP_MS"];
    NSTimeInterval interval = MAX(1, MIN(16, pumpMs ? pumpMs.doubleValue : 4)) / 1000.0;
    _pumpTimer = [NSTimer timerWithTimeInterval:interval target:self selector:@selector(pump:) userInfo:nil repeats:YES];
    [NSRunLoop.mainRunLoop addTimer:_pumpTimer forMode:NSRunLoopCommonModes];
    [self startSettingsTest];
    startGame(self.selected, ^(NSString *reason) {
        UIApplication.sharedApplication.idleTimerDisabled = NO;
        self.menuOpen = YES;
        [self updatePadVisibility];
        if (!self.launcher.view.superview) {
            self.launcher.view.frame = self.view.bounds;
            [self.view addSubview:self.launcher.view];
        }
        self.launcher.view.hidden = NO;
        launcherMediaSuspended(self.launcher.view, NO);
        self.message = [reason stringByAppendingString:@" Close and reopen NFS PS3 Recomps to return to the library."];
        [self refreshLauncher]; [self.pumpTimer invalidate];
        [self.stats removeFromSuperview];
        [self.view bringSubviewToFront:self.launcher.view];
    });
}
// iOS stops an app that submits GPU work in the background. Park the frame
// clock (the only thread that encodes Metal work), let the GPU finish, and
// hand spare memory back so iOS is less likely to close the game.
- (void)enterBackground:(NSNotification *)notification {
    if (!self.running || self.backgrounded) return;
    self.backgrounded = YES;
    nfs_frame_clock_set_paused(1);
    for (int i = 0; i < 200 && !nfs_frame_clock_parked(); i++) usleep(10000);
    if (nfs_frame_clock_parked()) rsx_metal_backend_wait_idle();
    malloc_zone_pressure_relief(NULL, 0);
    fprintf(stderr, "[nfs] background: frame clock %s\n", nfs_frame_clock_parked() ? "parked" : "did not park in 2 s");
}
- (void)enterForeground:(NSNotification *)notification {
    if (!self.backgrounded) return;
    self.backgrounded = NO;
    nfs_frame_clock_set_paused(0);
}
- (void)sceneWillDeactivate:(NSNotification *)notification {
    self.pad.hidden = YES;
    [self.pad resetTouches];
}
- (void)showGameMenu {
    if (self.menuOpen || self.presentedViewController) return;
    self.menuOpen = YES;
    self.quitArmed = NO;
    [self updatePadVisibility];
    __weak Library *host = self;
    __block __weak UIViewController *shown = nil;
    __block __weak void (^weakAction)(NSString *) = nil;
    void (^action)(NSString *) = ^(NSString *key) {
        Library *owner = host;
        if (!owner) return;
        // Quit asks for a second tap within 4 seconds. GameHost cannot stop a running game,
        // so quitting closes the app; opening it again shows the library.
        if ([key isEqual:@"quit"]) {
            if (owner.quitArmed) {
                [NSUserDefaults.standardUserDefaults synchronize];
                _exit(0);
            }
            owner.quitArmed = YES;
            void (^again)(NSString *) = weakAction;
            if (shown && again) RGPUpdateLauncher((__bridge void *)shown, [owner gameMenuModel], again);
            dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 4 * NSEC_PER_SEC), dispatch_get_main_queue(), ^{
                Library *later = host;
                if (!later.quitArmed) return;
                later.quitArmed = NO;
                void (^next)(NSString *) = weakAction;
                if (shown && next) RGPUpdateLauncher((__bridge void *)shown, [later gameMenuModel], next);
            });
            return;
        }
        if (![SETTING_KEYS containsObject:key] && ![key isEqual:touchKey]) {
            [owner closeGameMenu];
            return;
        }
        [owner applyNextSetting:key];
        void (^again)(NSString *) = weakAction;
        if (shown && again) RGPUpdateLauncher((__bridge void *)shown, [owner gameMenuModel], again);
    };
    weakAction = action;
    UIViewController *menu = (__bridge_transfer UIViewController *)RGPCreateLauncher([self gameMenuModel], action);
    shown = menu;
    menu.modalPresentationStyle = UIModalPresentationFullScreen;
    [self presentViewController:menu animated:NO completion:nil];
}
- (void)closeGameMenu {
    if (!self.presentedViewController) return;
    __weak Library *host = self;
    [self dismissViewControllerAnimated:NO completion:^{
        host.menuOpen = NO;
        [host updatePadVisibility];
        [host updateStatsDetail];
    }];
}
// Each change is saved and applied to the running game at its next frame.
- (void)applyNextSetting:(NSString *)key {
    if ([key isEqual:touchKey]) {
        RGPTouchLayoutMenuSelect(self.selected ? @(self.selected->id) : nil);
        [self reloadEntries];
        return;
    }
    if ([key isEqual:sceneKey]) {
        [self cycleSetting:key];
        rsx_engine_set_render_scale(sceneValue(self.selected).doubleValue);
    } else if ([key isEqual:rateKey]) {
        nfs_frame_pace_set_rate([self cycleSetting:key].intValue);
    } else if ([key isEqual:outputKey]) {
        self.surface.outputWidthLimit = [self cycleSetting:key].doubleValue;
        [self.surface setNeedsLayout];
    } else if ([key isEqual:statsKey]) {
        [self cycleSetting:key];
    } else {
        nfs_metal_set_upscaler(upscalerMode([self cycleSetting:key]));
    }
    fprintf(stderr, "[nfs] setting %s = %s at %.3f\n", key.UTF8String, graphicsValue(key).UTF8String,
            NSDate.date.timeIntervalSince1970);
    [self updateStats];
    [self updateStatsDetail];
    [self reloadEntries];
}
// NFS_GFX_TEST_SECS=<n> (automated tests only): every n seconds, step one
// graphics setting through the same path as the in-game menu. With
// NFS_GFX_TEST_FILE=<path>, the steps wait until that file exists.
// NFS_GFX_TEST_MENU=1: each step opens the in-game menu, changes the setting
// there and closes the menu, as a player does. The menu covers the game, which
// takes the game view out of the window while it is open. These steps leave
// every setting as it was.
- (void)startSettingsTest {
    NSDictionary *env = NSProcessInfo.processInfo.environment;
    double every = [env[@"NFS_GFX_TEST_SECS"] doubleValue];
    if (every <= 0) return;
    NSString *trigger = env[@"NFS_GFX_TEST_FILE"];
    BOOL viaMenu = [env[@"NFS_GFX_TEST_MENU"] isEqual:@"1"];
    NSArray *steps = viaMenu ? @[outputKey, outputKey, sceneKey, sceneKey, sceneKey, sceneKey, scalerKey, scalerKey]
                             : @[sceneKey, sceneKey, sceneKey, sceneKey, scalerKey, scalerKey, scalerKey, outputKey, outputKey];
    __block NSUInteger step = 0;
    __weak Library *host = self;
    [NSTimer scheduledTimerWithTimeInterval:every repeats:YES block:^(NSTimer *timer) {
        if (!host || step >= steps.count) { [timer invalidate]; return; }
        if (trigger.length && ![NSFileManager.defaultManager fileExistsAtPath:trigger]) return;
        NSString *key = steps[step++];
        if (!viaMenu) { [host applyNextSetting:key]; return; }
        [host showGameMenu];
        dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)(1.5 * NSEC_PER_SEC)), dispatch_get_main_queue(), ^{
            [host applyNextSetting:key];
            dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)(1.5 * NSEC_PER_SEC)), dispatch_get_main_queue(), ^{
                [host closeGameMenu];
            });
        });
    }];
}
- (NSDictionary *)gameMenuModel {
    NSMutableArray *items = [NSMutableArray arrayWithObject:@{@"id":@"resume", @"title":@"Return to game", @"icon":@"play.fill"}];
    [items addObjectsFromArray:[self settingRows:self.selected]];
    [items addObject:@{@"id":@"quit", @"title":self.quitArmed ? @"Tap again to quit" : @"Quit game",
                       @"detail":@"Closes the app. Open it again for the library.", @"icon":@"xmark.circle"}];
    return @{@"title":@(self.selected->title), @"menu":@YES, @"items":items};
}
@end
@interface NFSScene : UIResponder <UIWindowSceneDelegate>
@property(nonatomic,strong) UIWindow *window;
@end
@implementation NFSScene
- (void)scene:(UIScene *)scene willConnectToSession:(UISceneSession *)session options:(UISceneConnectionOptions *)options {
    self.window = [[UIWindow alloc] initWithWindowScene:(UIWindowScene *)scene];
    self.window.rootViewController = [Library new];
    [self.window makeKeyAndVisible];
}
@end
@interface NFSApp : UIResponder <UIApplicationDelegate> @end
@implementation NFSApp @end
int main(int argc, char **argv) {
    @autoreleasepool { return UIApplicationMain(argc, argv, nil, NSStringFromClass(NFSApp.class)); }
}
