// NFS_PGO=GEN only (CMakeLists.txt): a training build for profile-guided optimisation.
// iOS stops an app without running its exit handlers, so the counters are written every 30 s instead,
// to Documents/nfs-pgo-<pid>.profraw (each write replaces that file; the counts add up over the run).
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

int __llvm_profile_write_file(void);
void __llvm_profile_set_filename(const char *name);

static void *nfs_pgo_dump(void *arg) {
    (void)arg;
    for (;;) {
        sleep(30);
        __llvm_profile_write_file();
    }
    return NULL;
}

__attribute__((constructor)) static void nfs_pgo_start(void) {
    static char path[1024];
    const char *home = getenv("HOME");
    snprintf(path, sizeof path, "%s/Documents/nfs-pgo-%%p.profraw", home ? home : ".");
    __llvm_profile_set_filename(path);
    pthread_t thread;
    if (pthread_create(&thread, NULL, nfs_pgo_dump, NULL) == 0) pthread_detach(thread);
    fprintf(stderr, "[pgo] training build: counters written to %s every 30 s\n", path);
}
