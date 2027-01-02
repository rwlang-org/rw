/*
 * RWLock and CondVar test (spec 76).
 *
 * RWLock: writers update two counters with a yield in between; readers
 * check they are equal and that no writer is inside. Then two readers
 * each hold the lock until the other one is inside too.
 *
 * CondVar: producers and consumers share a bounded buffer guarded by a
 * Mutex and two CondVars; the main thread (not a fiber) waits on a third
 * CondVar until every item is consumed.
 */

#include "sched.h"
#include "../runtime.h"
#include "../chan.h"

#include <assert.h>
#include <inttypes.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>

#define WRITERS 10
#define READERS 40
#define ITERS 100

static rw_rwlock *g_rw;
static int64_t g_a, g_b;
static atomic_int g_writing, g_reading, g_met;

static int64_t writer(void *arg) {
    (void)arg;
    for (int i = 0; i < ITERS; i++) {
        rw_rwlock_lock_write(g_rw);
        assert(atomic_fetch_add(&g_writing, 1) == 0);
        assert(atomic_load(&g_reading) == 0);
        g_a++;
        if (i % 5 == 0) rw_sched_yield();
        g_b++;
        atomic_fetch_sub(&g_writing, 1);
        rw_rwlock_unlock_write(g_rw);
    }
    return 0;
}

static int64_t reader(void *arg) {
    (void)arg;
    for (int i = 0; i < ITERS; i++) {
        rw_rwlock_lock_read(g_rw);
        atomic_fetch_add(&g_reading, 1);
        assert(atomic_load(&g_writing) == 0);
        assert(g_a == g_b);
        if (i % 3 == 0) rw_sched_yield();
        assert(g_a == g_b);
        atomic_fetch_sub(&g_reading, 1);
        rw_rwlock_unlock_read(g_rw);
    }
    return 0;
}

/* Never returns if the lock lets in only one reader at a time. The fibers
 * above cannot show this: each may finish before the next one is spawned. */
static int64_t meeting_reader(void *arg) {
    (void)arg;
    rw_rwlock_lock_read(g_rw);
    atomic_fetch_add(&g_met, 1);
    while (atomic_load(&g_met) < 2) rw_sched_yield();
    rw_rwlock_unlock_read(g_rw);
    return 0;
}

#define PRODUCERS 8
#define CONSUMERS 8
#define ITEMS 200   /* per producer */
#define CAP 4

static rw_mutex *g_mu;
static rw_cond *g_not_full, *g_not_empty, *g_all_done;
static int64_t g_buf[CAP];
static int g_len;
static int64_t g_sum, g_consumed;

static int64_t producer(void *arg) {
    int64_t base = (int64_t)(intptr_t)arg * ITEMS;
    for (int64_t i = 1; i <= ITEMS; i++) {
        rw_mutex_lock(g_mu);
        while (g_len == CAP) rw_cond_wait(g_not_full, g_mu);
        g_buf[g_len++] = base + i;
        rw_cond_signal(g_not_empty);
        rw_mutex_unlock(g_mu);
    }
    return 0;
}

static int64_t consumer(void *arg) {
    (void)arg;
    for (;;) {
        rw_mutex_lock(g_mu);
        while (g_len == 0 && g_consumed < PRODUCERS * ITEMS) rw_cond_wait(g_not_empty, g_mu);
        if (g_consumed == PRODUCERS * ITEMS) {
            rw_mutex_unlock(g_mu);
            return 0;
        }
        g_sum += g_buf[--g_len];
        if (++g_consumed == PRODUCERS * ITEMS) {
            rw_cond_broadcast(g_not_empty);   /* release the other consumers */
            rw_cond_signal(g_all_done);
        }
        rw_cond_signal(g_not_full);
        rw_mutex_unlock(g_mu);
    }
}

int main(void) {
    setenv("RW_WORKERS", "4", 1);
    rw_sched_init();

    g_rw = rw_rwlock_new();
    rw_fiber_handle *hs[WRITERS + READERS];
    int n = 0;
    for (int i = 0; i < READERS; i++) {
        hs[n++] = rw_sched_spawn_i64(reader, NULL);
        if (i % 4 == 0) hs[n++] = rw_sched_spawn_i64(writer, NULL);
    }
    for (int i = 0; i < n; i++) rw_sched_join_i64(hs[i]);
    assert(n == WRITERS + READERS);
    assert(g_a == WRITERS * ITERS && g_b == g_a);
    rw_fiber_handle *r1 = rw_sched_spawn_i64(meeting_reader, NULL);
    rw_fiber_handle *r2 = rw_sched_spawn_i64(meeting_reader, NULL);
    rw_sched_join_i64(r1);
    rw_sched_join_i64(r2);
    rw_rwlock_lock_write(g_rw);        /* the main thread can take it too */
    rw_rwlock_unlock_write(g_rw);
    rw_rwlock_lock_read(g_rw);
    rw_rwlock_unlock_read(g_rw);

    g_mu = rw_mutex_new();
    g_not_full = rw_cond_new();
    g_not_empty = rw_cond_new();
    g_all_done = rw_cond_new();
    rw_fiber_handle *ps[PRODUCERS], *cs[CONSUMERS];
    for (int i = 0; i < CONSUMERS; i++) cs[i] = rw_sched_spawn_i64(consumer, NULL);
    for (int i = 0; i < PRODUCERS; i++) ps[i] = rw_sched_spawn_i64(producer, (void *)(intptr_t)i);
    rw_mutex_lock(g_mu);
    while (g_consumed < PRODUCERS * ITEMS) rw_cond_wait(g_all_done, g_mu);
    rw_mutex_unlock(g_mu);
    for (int i = 0; i < PRODUCERS; i++) rw_sched_join_i64(ps[i]);
    for (int i = 0; i < CONSUMERS; i++) rw_sched_join_i64(cs[i]);
    int64_t total = PRODUCERS * ITEMS;
    assert(g_sum == total * (total + 1) / 2);

    rw_sched_shutdown();
    printf("test_rwlock: OK (sum %" PRId64 ")\n", g_sum);
    return 0;
}
