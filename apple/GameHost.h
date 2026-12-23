#import <Foundation/Foundation.h>
#include "Catalog.h"
NSURL *gameLibrary(void);
const Game *installedGame(NSString *titleID);
// Every game folder in the library, playable or not, for the Manage games list (PSTouch-iOS RGPStorageRows).
NSArray<NSDictionary *> *storedGames(void);
typedef void (^ImportProgress)(double fraction, NSString *name);
typedef void (^ImportResult)(di_status status, NSString *message, const Game *game);
void importDisc(NSURL *source, NSURL *key, ImportProgress progress, ImportResult completion);
void startGame(const Game *game, void (^onStop)(NSString *));
