/*
 * The process that runs what is typed into `rwc repl` (spec 124).
 *
 * usage: host COMMAND_FD REPLY_FD
 *
 * Each input is compiled to a shared library. Its path comes in as a line, and
 * the outcome goes back as a line: ok, panic, interrupted, or task. This file is
 * not part of librw.a; the REPL links it with the whole archive, so that the
 * libraries find every function of the runtime here.
 */
#include "runtime.h"
#include "rwgc.h"

#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <setjmp.h>
#include <signal.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

extern void (*rw_fail_hook)(void);
extern void (*rw_interrupt_hook)(void);
extern _Atomic int32_t rw_preempt_flag;

static jmp_buf   g_top;
static pthread_t g_main;
static int       g_reply;
static _Atomic int g_running = 0;
static _Atomic int g_interrupted = 0;

/* ---- variables ---- */

static void  **g_slots = NULL;
static int64_t g_nslots = 0;

/* The place of variable number `i`, which the collector scans. It is zero
 * before the first use. */
void *rw_repl_slot(int64_t i, int64_t size) {
    if (i >= g_nslots) {
        int64_t n = i * 2 + 16;
        void **p = (void **)realloc(g_slots, (size_t)n * sizeof(void *));
        if (!p) abort();
        memset(p + g_nslots, 0, (size_t)(n - g_nslots) * sizeof(void *));
        g_slots = p;
        g_nslots = n;
    }
    if (!g_slots[i]) g_slots[i] = rw_gc_alloc_uncollectable((size_t)size);
    return g_slots[i];
}

/* ---- leaving the code of an input ---- */

enum { OK, PANIC, INTERRUPTED };

static void reply(const char *s) {
    size_t n = strlen(s);
    while (n > 0) {
        ssize_t w = write(g_reply, s, n);
        if (w < 0 && errno == EINTR) continue;
        if (w <= 0) _exit(1);
        s += w;
        n -= (size_t)w;
    }
}

/* The code runs on the main thread, which never runs a fiber, so its stack can
 * be unwound. A task cannot be: whatever waits for it would wait forever. */
static void on_fail(void) {
    fflush(NULL);
    if (pthread_equal(pthread_self(), g_main)) longjmp(g_top, PANIC);
    reply("task\n");
    _exit(1);
}

static void on_sigint(int sig) {
    (void)sig;
    if (atomic_load(&g_running) && !atomic_exchange(&g_interrupted, 1)) atomic_fetch_add(&rw_preempt_flag, 1);
}

/* At a safe point, so no lock of the runtime or of malloc is held. */
static void on_safepoint(void) {
    if (atomic_load(&g_interrupted) && pthread_equal(pthread_self(), g_main)) longjmp(g_top, INTERRUPTED);
}

static const char *run(const char *path) {
    void *lib = dlopen(path, RTLD_NOW | RTLD_LOCAL);
    void *sym = lib ? dlsym(lib, "rw_user_rw__cell") : NULL;
    if (!sym) {
        fprintf(stderr, "rw: %s\n", dlerror());
        return "panic\n";
    }
    void (*fn)(void);
    memcpy(&fn, &sym, sizeof fn);
    atomic_store(&g_running, 1);
    int why = setjmp(g_top);
    if (why == OK) fn();
    atomic_store(&g_running, 0);
    if (atomic_exchange(&g_interrupted, 0)) atomic_fetch_sub(&rw_preempt_flag, 1);
    fflush(NULL);
    return why == OK ? "ok\n" : why == PANIC ? "panic\n" : "interrupted\n";
}

int main(int argc, char **argv) {
    if (argc != 3) return 2;
    int commands = atoi(argv[1]);
    g_reply = atoi(argv[2]);
    fcntl(commands, F_SETFD, FD_CLOEXEC);
    fcntl(g_reply, F_SETFD, FD_CLOEXEC);
    g_main = pthread_self();
    rw_set_args(1, argv);
    rw_init();
    rw_fail_hook = on_fail;
    rw_interrupt_hook = on_safepoint;
    struct sigaction sa;
    memset(&sa, 0, sizeof sa);
    sa.sa_handler = on_sigint;
    sa.sa_flags = SA_RESTART;
    sigaction(SIGINT, &sa, NULL);

    static char path[4096];
    size_t n = 0;
    for (;;) {
        ssize_t got = read(commands, path + n, 1);
        if (got < 0 && errno == EINTR) continue;
        if (got <= 0) break;
        if (path[n] != '\n') {
            if (++n == sizeof path) return 2;
            continue;
        }
        path[n] = '\0';
        n = 0;
        reply(run(path));
    }
    /* Tasks may still be running; they end here. */
    fflush(NULL);
    _exit(0);
}
