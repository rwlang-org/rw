/*
 * Timer test (spec 39): sleeping fibers wake in deadline order, no earlier
 * than asked, and 10,000 concurrent sleepers all wake.
 */

#include "sched.h"
#include "../runtime.h"
#include "../timer.h"

#include <assert.h>
#include <inttypes.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>

static _Atomic int64_t g_order = 0;
static int64_t g_rank[3];
static int64_t g_deadline[3];
static _Atomic int64_t g_woken = 0;

static int64_t sleeper(void *arg) {
    int64_t i = (int64_t)(intptr_t)arg;
    int64_t ms = (3 - i) * 30;  /* 90, 60, 30 ms: reverse of spawn order */
    int64_t t0 = rw_mono_ns();
    g_deadline[i] = t0 + ms * 1000000;
    rw_sleep_ms(ms);
    int64_t slept = rw_mono_ns() - t0;
    assert(slept >= ms * 1000000);
    g_rank[i] = atomic_fetch_add(&g_order, 1);
    return 0;
}

static int64_t many(void *arg) {
    rw_sleep_ms((int64_t)(intptr_t)arg % 50);
    atomic_fetch_add(&g_woken, 1);
    return 0;
}

#define CANCELS 2000
static rw_timer g_timers[CANCELS];
static _Atomic int g_fired[CANCELS];

static void fire(void *arg, uint64_t tag) {
    (void)tag;
    atomic_fetch_add(&g_fired[(intptr_t)arg], 1);
}

/* Cancelling from the middle of the heap: a timer fires exactly once, unless
 * rw_timer_cancel returned 1. */
static void test_cancel(void) {
    int64_t now = rw_mono_ns();
    int cancelled[CANCELS] = {0};
    for (int i = 0; i < CANCELS; i++) {
        int64_t ms = 1 + (int64_t)i * 7919 % 60;
        rw_timer_start(&g_timers[i], now + ms * 1000000, fire, (void *)(intptr_t)i);
    }
    for (int i = 0; i < CANCELS; i += 2) cancelled[i] = rw_timer_cancel(&g_timers[i]);
    rw_sleep_ms(150);
    for (int i = 0; i < CANCELS; i++) {
        assert(atomic_load(&g_fired[i]) == !cancelled[i]);
        assert(rw_timer_cancel(&g_timers[i]) == 0);
    }
}

int main(void) {
    /* One worker: woken fibers then run in the order the timer fires them,
     * so the ordering check below does not depend on how promptly a busy CI
     * machine schedules a second worker thread. */
    setenv("RW_WORKERS", "1", 1);
    rw_sched_init();
    rw_timer_init();
    rw_fiber_handle *h[3];
    for (int i = 0; i < 3; i++) h[i] = rw_sched_spawn_i64(sleeper, (void *)(intptr_t)i);
    for (int i = 0; i < 3; i++) rw_sched_join_i64(h[i]);
    /* Fibers wake in deadline order. The deadlines are taken when each
     * fiber starts, so on a loaded machine a late start can move one; compare
     * actual deadlines (with 5 ms of slack) rather than assuming 30 ms gaps. */
    for (int a = 0; a < 3; a++)
        for (int b = 0; b < 3; b++)
            if (g_deadline[a] + 5000000 < g_deadline[b]) assert(g_rank[a] < g_rank[b]);

    const int N = 10000;
    int64_t t0 = rw_mono_ns();
    for (int i = 0; i < N; i++) rw_sched_detach(rw_sched_spawn_i64(many, (void *)(intptr_t)i));
    while (atomic_load(&g_woken) < N) rw_sleep_ms(5);  /* main thread: nanosleep */
    double ms = (rw_mono_ns() - t0) / 1e6;
    assert(ms < 5000);
    assert(rw_time_ms() > 1700000000000LL);  /* after 2023: a real wall clock */
    test_cancel();
    rw_timer_shutdown();
    rw_sched_shutdown();
    printf("test_timer: OK (%d sleepers in %.0f ms)\n", N, ms);
    return 0;
}
