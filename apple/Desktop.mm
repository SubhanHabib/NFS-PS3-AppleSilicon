#import <Cocoa/Cocoa.h>
#import <UniformTypeIdentifiers/UniformTypeIdentifiers.h>
#import "GameHost.h"

@interface Desktop : NSObject <NSApplicationDelegate>
@property(nonatomic,strong) NSWindow *window;
@property(nonatomic,strong) NSTextField *status;
@property(nonatomic,strong) NSButton *button;
@property(nonatomic) const Game *selected;
@end
@implementation Desktop
- (void)applicationDidFinishLaunching:(NSNotification *)note {
    self.window = [[NSWindow alloc] initWithContentRect:NSMakeRect(0,0,520,250) styleMask:NSWindowStyleMaskTitled|NSWindowStyleMaskClosable backing:NSBackingStoreBuffered defer:NO];
    self.window.title = @"NFS PS3 Recomps";
    self.status = [NSTextField wrappingLabelWithString:@"Choose your PS3 disc image or game folder."];
    self.status.frame = NSMakeRect(24,165,472,62);
    self.button = [NSButton buttonWithTitle:@"Choose ISO or game folder" target:self action:@selector(selectOrPlay)];
    self.button.frame = NSMakeRect(24,35,235,35);
    [self.window.contentView addSubview:self.status]; [self.window.contentView addSubview:self.button];
    for (unsigned i=0; i<gameCount; ++i) {
        if (!installedGame(@(games[i].id))) continue;
        NSButton *play = [NSButton buttonWithTitle:@(games[i].title) target:self action:@selector(playInstalled:)];
        play.tag = i; play.frame = NSMakeRect(24+i*145,95,138,32);
        [self.window.contentView addSubview:play];
    }
    [self.window center]; [self.window makeKeyAndOrderFront:nil]; [NSApp activateIgnoringOtherApps:YES];
}
- (void)playInstalled:(NSButton *)button {
    self.selected = &games[button.tag]; [self launch];
}
- (void)selectOrPlay {
    NSOpenPanel *panel = [NSOpenPanel openPanel]; panel.canChooseDirectories = YES;
    panel.allowedContentTypes = @[[UTType typeWithFilenameExtension:@"iso"], UTTypeFolder];
    if ([panel runModal] == NSModalResponseOK) [self loadDisc:panel.URL key:nil];
}
- (void)enableLibrary:(BOOL)enabled {
    for (NSView *view in self.window.contentView.subviews)
        if ([view isKindOfClass:NSButton.class]) [(NSButton *)view setEnabled:enabled];
}
- (void)loadDisc:(NSURL *)disc key:(NSURL *)key {
    [self enableLibrary:NO];
    importDisc(disc,key,^(double n, NSString *name){ self.status.stringValue = [NSString stringWithFormat:@"Importing %.0f%% · %@",n*100,name]; },
        ^(di_status result, NSString *message, const Game *game){
            self.status.stringValue = message; [self enableLibrary:YES];
            if (result == DI_OK) { self.selected = game; [self launch]; }
            if (result == DI_ERR_NEED_KEY || result == DI_ERR_BAD_KEY) {
                NSOpenPanel *panel = [NSOpenPanel openPanel]; panel.message = message;
                if ([panel runModal] == NSModalResponseOK) [self loadDisc:disc key:panel.URL];
            }
        });
}
- (void)launch {
    self.button.enabled = NO; self.status.stringValue = [NSString stringWithFormat:@"Running %s",self.selected->title];
    [self enableLibrary:NO];
    startGame(self.selected, ^(NSString *reason){ self.status.stringValue = reason; });
}
- (BOOL)applicationShouldTerminateAfterLastWindowClosed:(NSApplication *)app { return YES; }
@end
int main() {
    @autoreleasepool {
        NSApplication *app = NSApplication.sharedApplication;
        [app setActivationPolicy:NSApplicationActivationPolicyRegular];
        Desktop *delegate = [Desktop new]; app.delegate = delegate;
        [app run]; (void)delegate;
    }
    return 0;
}
