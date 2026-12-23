#import <Cocoa/Cocoa.h>
#import <UniformTypeIdentifiers/UniformTypeIdentifiers.h>
#import "GameHost.h"
#import "PSTouchLauncher.h"

@interface Desktop : NSObject <NSApplicationDelegate>
@property(nonatomic,strong) NSWindow *window;
@property(nonatomic,strong) NSViewController *launcher;
@property(nonatomic,copy) NSString *message;
@property(nonatomic,strong) NSNumber *fraction;
@property(nonatomic,copy) NSArray *entries;
@property(nonatomic) BOOL busy;
@property(nonatomic) const Game *selected;
@property(nonatomic,strong) id<NSObject> playing;
@end
@implementation Desktop
- (void)applicationDidFinishLaunching:(NSNotification *)note {
    self.window = [[NSWindow alloc] initWithContentRect:NSMakeRect(0,0,800,540) styleMask:NSWindowStyleMaskTitled|NSWindowStyleMaskClosable|NSWindowStyleMaskResizable backing:NSBackingStoreBuffered defer:NO];
    self.window.title = @"NFS PS3 Recomps";
    __weak Desktop *weakSelf=self;
    RGPStorageSetObserver(^{ Desktop *owner=weakSelf; if (owner && !owner.playing) { [owner reloadEntries]; [owner refreshLauncher]; } });
    [self reloadEntries]; [self refreshLauncher];
    [self.window center]; [self.window makeKeyAndOrderFront:nil]; [NSApp activateIgnoringOtherApps:YES];
    // Automated tests start one installed title directly.
    NSString *title = NSProcessInfo.processInfo.environment[@"NFS_PLAY_TITLE"];
    if (title.length && (self.selected = installedGame(title))) [self launch];
}
- (void)reloadEntries {
    NSMutableArray *rows=[NSMutableArray array];
    for (unsigned i=0;i<gameCount;i++) if (installedGame(@(games[i].id))) {
        [rows addObject:@{@"id":@(games[i].id), @"title":[@"Play " stringByAppendingString:@(games[i].title)], @"play":@"1",
                          @"disc":[gameLibrary() URLByAppendingPathComponent:@(games[i].id)].path}];
    }
    [rows addObject:@{@"id":@"import", @"title":@"Choose ISO or game folder", @"icon":@"folder.badge.plus"}];
    [rows addObjectsFromArray:RGPStorageRows(storedGames(), gameLibrary().path)];  // Manage games (saves are kept)
    self.entries=rows;
}
- (void)refreshLauncher {
    NSDictionary *model=@{@"items":self.entries, @"message":self.message ?: @"", @"busy":@(self.busy), @"progress":self.fraction ?: NSNull.null};
    __weak Desktop *host=self;
    void (^action)(NSString *)=^(NSString *key) {
        if (host.busy) return;
        if ([key isEqual:@"import"]) { [host selectOrPlay]; return; }
        if (RGPStorageHandle(key)) return;
        host.selected=installedGame(key);
        if (host.selected) [host launch];
    };
    if (self.launcher) { RGPUpdateLauncher((__bridge void *)self.launcher,model,action); return; }
    self.launcher=(__bridge_transfer NSViewController *)RGPCreateLauncher(model,action);
    self.window.contentViewController=self.launcher;
}
- (void)selectOrPlay {
    NSOpenPanel *panel = [NSOpenPanel openPanel]; panel.canChooseDirectories = YES;
    panel.allowedContentTypes = @[[UTType typeWithFilenameExtension:@"iso"], UTTypeFolder];
    if ([panel runModal] == NSModalResponseOK) [self loadDisc:panel.URL key:nil];
}
- (void)loadDisc:(NSURL *)disc key:(NSURL *)key {
    self.busy=YES; [self refreshLauncher];
    importDisc(disc,key,^(double n, NSString *name){ self.message = name; self.fraction=@(n); [self refreshLauncher]; },
        ^(di_status result, NSString *message, const Game *game){
            self.message=message; self.fraction=nil; self.busy=NO; [self reloadEntries]; [self refreshLauncher];
            if (result == DI_OK) { self.selected = game; [self launch]; }
            if (result == DI_ERR_NEED_KEY || result == DI_ERR_BAD_KEY) {
                NSOpenPanel *panel = [NSOpenPanel openPanel]; panel.message = message;
                if ([panel runModal] == NSModalResponseOK) [self loadDisc:disc key:panel.URL];
            }
        });
}
- (void)launch {
    self.message = [NSString stringWithFormat:@"Running %s",self.selected->title];
    self.busy=YES; [self refreshLauncher];
    // Without this, macOS can move a game whose window is covered or whose display
    // sleeps onto the efficiency cores only (App Nap), and play slows down.
    self.playing = [NSProcessInfo.processInfo beginActivityWithOptions:NSActivityUserInitiated | NSActivityLatencyCritical
                                                                 reason:@"Playing a game"];
    startGame(self.selected, ^(NSString *reason){ self.message = reason; [self refreshLauncher]; });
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
