/* tvOS builds only (CMakeLists.txt adds it to each disc_import.c with -include).
 * tvOS has no "available capacity for important usage" volume key; use the plain
 * available-capacity key there. CFURL.h is read first, so its declarations keep their names. */
#pragma once
#include <CoreFoundation/CoreFoundation.h>
#define kCFURLVolumeAvailableCapacityForImportantUsageKey kCFURLVolumeAvailableCapacityKey
