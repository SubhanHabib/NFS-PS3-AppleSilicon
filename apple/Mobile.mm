#import <UIKit/UIKit.h>
#import <QuartzCore/CAMetalLayer.h>
#import <UniformTypeIdentifiers/UniformTypeIdentifiers.h>
#import <GameController/GameController.h>
#import <MetalFX/MetalFX.h>
#import "GameHost.h"
#include <string.h>
#include <SDL3/SDL.h>
#define SDL_MAIN_HANDLED
#include <SDL3/SDL_main.h>
#include "rsx_metal_backend.h"

extern "C" void port_touch_pad_attach(void *);
extern "C" void port_touch_pad_gamepads(int);
extern "C" void port_touch_pad_menu(int);
static NSString *const sceneKey = @"NFSSceneResolution";
static NSString *const outputKey = @"NFSOutputResolution";
static NSString *const scalerKey = @"NFSUpscaler";

static NSString *graphicsValue(NSString *key) {
    NSString *value = [NSUserDefaults.standardUserDefaults stringForKey:key];
    if (value) return value;
    if ([key isEqual:sceneKey]) return @"75";
    if ([key isEqual:outputKey]) return @"1920";
    return @"temporal";
}

@interface MetalSurface : UIView
@property(nonatomic) CGFloat outputWidthLimit;
@end
@implementation MetalSurface
+ (Class)layerClass { return CAMetalLayer.class; }
- (void)layoutSubviews {
    [super layoutSubviews];
    CAMetalLayer *layer = (CAMetalLayer *)self.layer;
    CGFloat scale = self.window.screen.scale ?: self.contentScaleFactor;
    CGSize size = CGSizeMake(self.bounds.size.width * scale, self.bounds.size.height * scale);
    if (size.width <= 0 || size.height <= 0) return;
    CGFloat gameWidth = MIN(size.width, size.height * 16.0 / 9.0);
    CGFloat ratio = self.outputWidthLimit > 0 ? MIN(1, self.outputWidthLimit / gameWidth) : 1;
    CGSize pixels = CGSizeMake(round(size.width * ratio), round(size.height * ratio));
    if (!CGSizeEqualToSize(layer.drawableSize, pixels)) layer.drawableSize = pixels;
}
@end

@interface Library : UIViewController <UIDocumentPickerDelegate>
@property(nonatomic,strong) UIButton *action;
@property(nonatomic,strong) UIButton *graphics;
@property(nonatomic,strong) UILabel *status;
@property(nonatomic,strong) UIProgressView *progress;
@property(nonatomic,strong) UIStackView *stack;
@property(nonatomic,strong) NSURL *pendingDisc;
@property(nonatomic,strong) CADisplayLink *displayLink;
@property(nonatomic) BOOL running, choosingKey;
@property(nonatomic) const Game *selected;
@end
static __weak Library *library;
@implementation Library
- (void)viewDidLoad {
    [super viewDidLoad];
    library = self;
    self.view.backgroundColor = UIColor.systemBackgroundColor;
    UILabel *heading = [UILabel new];
    heading.text = @"NFS PS3 Recomps";
    heading.font = [UIFont preferredFontForTextStyle:UIFontTextStyleTitle1];
    _status = [UILabel new]; _status.numberOfLines = 0;
    _status.font = [UIFont preferredFontForTextStyle:UIFontTextStyleBody];
    NSMutableArray *titles = [NSMutableArray new];
    for (unsigned i=0; i<gameCount; ++i) [titles addObject:@(games[i].title)];
    _status.text = [titles componentsJoinedByString:@" · "];
    _progress = [UIProgressView new]; _progress.hidden = YES;
    _action = [UIButton buttonWithType:UIButtonTypeSystem];
    _action.configuration = UIButtonConfiguration.filledButtonConfiguration;
    [_action addTarget:self action:@selector(selectOrPlay) forControlEvents:UIControlEventTouchUpInside];
    [_action setTitle:@"Choose ISO or game folder" forState:UIControlStateNormal];
    NSMutableArray *rows = [NSMutableArray arrayWithObjects:heading,_status,_progress,nil];
    for (unsigned i=0; i<gameCount; ++i) {
        if (!installedGame(@(games[i].id))) continue;
        UIButton *play = [UIButton buttonWithType:UIButtonTypeSystem];
        play.tag = i;
        [play setTitle:[NSString stringWithFormat:@"Play %s",games[i].title] forState:UIControlStateNormal];
        [play addTarget:self action:@selector(playInstalled:) forControlEvents:UIControlEventTouchUpInside];
        [rows addObject:play];
    }
    [rows addObject:_action];
    _graphics = [UIButton buttonWithType:UIButtonTypeSystem];
    [_graphics setTitle:@"Graphics" forState:UIControlStateNormal];
    _graphics.showsMenuAsPrimaryAction = YES;
    [self updateGraphicsMenu];
    [rows addObject:_graphics];
    _stack = [[UIStackView alloc] initWithArrangedSubviews:rows];
    _stack.axis = UILayoutConstraintAxisVertical;
    _stack.spacing = self.traitCollection.verticalSizeClass == UIUserInterfaceSizeClassCompact ? 4 : 14;
    _stack.translatesAutoresizingMaskIntoConstraints = NO;
    [self.view addSubview:_stack];
    UILayoutGuide *safe = self.view.safeAreaLayoutGuide;
    [NSLayoutConstraint activateConstraints:@[[_stack.centerXAnchor constraintEqualToAnchor:safe.centerXAnchor],[_stack.centerYAnchor constraintEqualToAnchor:safe.centerYAnchor],[_stack.widthAnchor constraintLessThanOrEqualToAnchor:safe.widthAnchor multiplier:0.9]]];
}
- (UIMenu *)graphicsSetting:(NSString *)title key:(NSString *)key labels:(NSArray<NSString *> *)labels
                     values:(NSArray<NSString *> *)values {
    NSMutableArray *actions = [NSMutableArray array];
    NSString *current = graphicsValue(key);
    __weak Library *host = self;
    for (NSUInteger i = 0; i < values.count; i++) {
        NSString *value = values[i];
        UIAction *action = [UIAction actionWithTitle:labels[i] image:nil identifier:nil handler:^(UIAction *) {
            [NSUserDefaults.standardUserDefaults setObject:value forKey:key];
            [host updateGraphicsMenu];
        }];
        action.state = [current isEqual:value] ? UIMenuElementStateOn : UIMenuElementStateOff;
        [actions addObject:action];
    }
    return [UIMenu menuWithTitle:title children:actions];
}
- (void)updateGraphicsMenu {
    BOOL temporal = NO;
    if (@available(iOS 17.4, *)) temporal = [MTLFXTemporalScalerDescriptor supportsDevice:MTLCreateSystemDefaultDevice()];
    NSArray *names = temporal ? @[@"MetalFX Temporal", @"MetalFX Spatial", @"Linear"] : @[@"MetalFX Spatial", @"Linear"];
    NSArray *values = temporal ? @[@"temporal", @"spatial", @"linear"] : @[@"spatial", @"linear"];
    UIMenu *upscaler = [self graphicsSetting:@"Upscaling" key:scalerKey labels:names values:values];
    if (!temporal && [graphicsValue(scalerKey) isEqual:@"temporal"])
        ((UIAction *)upscaler.children.firstObject).state = UIMenuElementStateOn;
    self.graphics.menu = [UIMenu menuWithChildren:@[
        [self graphicsSetting:@"Game resolution" key:sceneKey labels:@[@"960 × 540 (720p for Undercover)", @"1280 × 720"] values:@[@"75", @"100"]],
        [self graphicsSetting:@"Output resolution" key:outputKey labels:@[@"Up to 1080p", @"Display resolution"] values:@[@"1920", @"0"]],
        upscaler
    ]];
}
- (void)viewDidAppear:(BOOL)animated {
    [super viewDidAppear:animated];
    NSString *title = NSProcessInfo.processInfo.environment[@"NFS_PLAY_TITLE"];
    if (title.length && !self.running) {
        self.selected = installedGame(title);
        if (self.selected) { [self launch]; return; }
        self.status.text = [NSString stringWithFormat:@"No installed game matches %@.", title];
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
- (void)playInstalled:(UIButton *)button {
    self.selected = &games[button.tag];
    [self launch];
}
- (void)selectOrPlay {
    _choosingKey = NO;
    UIDocumentPickerViewController *picker = [[UIDocumentPickerViewController alloc] initForOpeningContentTypes:@[[UTType typeWithFilenameExtension:@"iso"],UTTypeFolder] asCopy:NO];
    picker.delegate = self;
    [self presentViewController:picker animated:YES completion:nil];
}
- (void)documentPickerWasCancelled:(UIDocumentPickerViewController *)picker {
    _choosingKey = NO; _pendingDisc = nil; _action.enabled = YES; _stack.userInteractionEnabled = YES;
}
- (void)documentPicker:(UIDocumentPickerViewController *)picker didPickDocumentsAtURLs:(NSArray<NSURL *> *)urls {
    NSURL *picked = urls.firstObject; if (!picked) return;
    if (_choosingKey) { _choosingKey = NO; [self performImport:_pendingDisc key:picked]; }
    else [self performImport:picked key:nil];
}
- (void)performImport:(NSURL *)disc key:(NSURL *)key {
    _stack.userInteractionEnabled = NO; _action.enabled = NO; _pendingDisc = disc; _progress.hidden = NO; _progress.progress = 0; _status.text = @"Checking disc…";
    importDisc(disc, key, ^(double f, NSString *name) {
        self.progress.progress = f;
        self.status.text = [NSString stringWithFormat:@"Importing %.0f%% · %@",100*f,name];
    }, ^(di_status status, NSString *message, const Game *game) {
        self.progress.hidden = YES; self.stack.userInteractionEnabled = YES;
        if (status == DI_ERR_NEED_KEY || status == DI_ERR_BAD_KEY) {
            self.status.text = message;
            self.choosingKey = YES;
            UIDocumentPickerViewController *picker = [[UIDocumentPickerViewController alloc] initForOpeningContentTypes:@[UTTypeData] asCopy:NO];
            picker.delegate = self;
            [self presentViewController:picker animated:YES completion:nil];
        } else {
            self.pendingDisc = nil; self.action.enabled = YES;
            if (status == DI_OK) { self.selected = game; [self launch]; }
            else self.status.text = message;
        }
    });
}
- (void)pump:(CADisplayLink *)link {
    SDL_Event event;
    while (SDL_PollEvent(&event)) {}
    port_touch_pad_gamepads(SDL_HasGamepad() ? 1 : 0);
}
- (void)launch {
    if (_running) return;
    _running = YES;
    self.view.backgroundColor = UIColor.blackColor;
    MetalSurface *surface = [[MetalSurface alloc] initWithFrame:self.view.bounds];
    NSString *output = NSProcessInfo.processInfo.environment[@"NFS_OUTPUT_WIDTH"] ?: graphicsValue(outputKey);
    surface.outputWidthLimit = output.doubleValue;
    // Undercover's full-screen lighting passes need their original 720p coordinates.
    NSString *sceneScale = strcmp(self.selected->id, "BLES00449") == 0 ? @"100" : graphicsValue(sceneKey);
    setenv("RENDER_SCALE", sceneScale.UTF8String, 0);
    setenv("NFS_UPSCALER", graphicsValue(scalerKey).UTF8String, 0);
    surface.autoresizingMask = UIViewAutoresizingFlexibleHeight | UIViewAutoresizingFlexibleWidth;
    [self.view insertSubview:surface atIndex:0];
    [surface setNeedsLayout];
    [surface layoutIfNeeded];
    rsx_metal_backend_set_layer((__bridge void *)surface.layer);
    _stack.hidden = YES;
    SDL_SetMainReady();
    SDL_Init(SDL_INIT_AUDIO | SDL_INIT_GAMEPAD);
    port_touch_pad_attach((__bridge void *)self.view.window);
    UIApplication.sharedApplication.idleTimerDisabled = YES;
    _displayLink = [CADisplayLink displayLinkWithTarget:self selector:@selector(pump:)];
    [_displayLink addToRunLoop:NSRunLoop.mainRunLoop forMode:NSRunLoopCommonModes];
    startGame(self.selected, ^(NSString *reason) {
        UIApplication.sharedApplication.idleTimerDisabled = NO;
        port_touch_pad_menu(1);
        self.stack.hidden = NO; self.stack.backgroundColor = UIColor.systemBackgroundColor;
        self.status.text = [reason stringByAppendingString:@" Close and reopen NFS PS3 Recomps to return to the library."];
        for (UIView *row in self.stack.arrangedSubviews) {
            if ([row isKindOfClass:UIButton.class]) row.hidden = YES;
        }
        [self.displayLink invalidate];
        [self.view bringSubviewToFront:self.stack];
    });
}
@end
extern "C" void port_game_menu_show(void) {
    Library *host = library;
    if (!host || host.presentedViewController) return;
    port_touch_pad_menu(1);
    UIAlertController *menu = [UIAlertController alertControllerWithTitle:@(host.selected->title) message:nil preferredStyle:UIAlertControllerStyleAlert];
    [menu addAction:[UIAlertAction actionWithTitle:@"Return to game" style:UIAlertActionStyleCancel handler:^(UIAlertAction *){ port_touch_pad_menu(0); }]];
    [host presentViewController:menu animated:YES completion:nil];
}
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
