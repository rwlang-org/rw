/*
 * select test (spec 78): consumer fibers select over several channels fed
 * by producers on other workers; every value is received exactly once and
 * each consumer sees every channel close. Also: the main thread blocking
 * in a select, a default case, and channels of different element sizes.
 */

#include "sched.h"
#include "../runtime.h"
#include "../chan.h"

#include <assert.h>
#include <inttypes.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>

#define CHANS 4
#define PRODUCERS 8   /* per channel: PRODUCERS / CHANS */
#define CONSUMERS 4
#define PER 1500

static rw_chan *g_chs[CHANS];
static _Atomic int64_t g_sum = 0, g_count = 0;

static int64_t producer(void *arg) {
    int64_t id = (int64_t)(intptr_t)arg;
    rw_chan *c = g_chs[id % CHANS];
    for (int64_t i = 0; i < PER; i++) {
        int64_t v = id * PER + i;
        rw_chan_send(c, &v);
        if (i % 89 == 0) rw_sched_yield();
    }
    return 0;
}

static int64_t consumer(void *arg) {
    (void)arg;
    int64_t vals[CHANS];
    void *outs[CHANS];
    int8_t oks[CHANS];
    int closed[CHANS] = {0};
    int nclosed = 0;
    for (int i = 0; i < CHANS; i++) outs[i] = &vals[i];
    while (nclosed < CHANS) {
        int64_t i = rw_chan_select(g_chs, CHANS, outs, oks, 0);
        assert(i >= 0 && i < CHANS);
        if (oks[i]) {
            atomic_fetch_add(&g_sum, vals[i]);
            atomic_fetch_add(&g_count, 1);
        } else {
            if (!closed[i]) { closed[i] = 1; nclosed++; }
            rw_sched_yield();
        }
    }
    return 0;
}

static void run(int64_t capacity) {
    atomic_store(&g_sum, 0);
    atomic_store(&g_count, 0);
    for (int i = 0; i < CHANS; i++) g_chs[i] = rw_chan_new(capacity, sizeof(int64_t));
    rw_fiber_handle *cons[CONSUMERS], *prod[PRODUCERS];
    for (int i = 0; i < CONSUMERS; i++) cons[i] = rw_sched_spawn_i64(consumer, NULL);
    for (int i = 0; i < PRODUCERS; i++) prod[i] = rw_sched_spawn_i64(producer, (void *)(intptr_t)i);
    for (int i = 0; i < PRODUCERS; i++) rw_sched_join_i64(prod[i]);
    for (int i = 0; i < CHANS; i++) rw_chan_close(g_chs[i]);
    for (int i = 0; i < CONSUMERS; i++) rw_sched_join_i64(cons[i]);
    int64_t n = PRODUCERS * PER;
    assert(atomic_load(&g_count) == n);
    assert(atomic_load(&g_sum) == n * (n - 1) / 2);
}

typedef struct { int64_t a, b; } pair;

static rw_chan *g_ints, *g_pairs;

static int64_t send_pair(void *arg) {
    (void)arg;
    for (int i = 0; i < 50; i++) rw_sched_yield();   /* let main block first */
    pair p = {7, 8};
    rw_chan_send(g_pairs, &p);
    return 0;
}

int main(void) {
    setenv("RW_WORKERS", "4", 1);
    rw_sched_init();
    run(0);
    run(1);
    run(32);

    /* The main thread blocks until a fiber sends on the second channel. */
    g_ints = rw_chan_new(0, sizeof(int64_t));
    g_pairs = rw_chan_new(0, sizeof(pair));
    rw_chan *chs[2] = {g_ints, g_pairs};
    int64_t iv = 0;
    pair pv = {0, 0};
    void *outs[2] = {&iv, &pv};
    int8_t oks[2] = {0, 0};
    assert(rw_chan_select(chs, 2, outs, oks, 1) == -1);   /* default: nothing ready */
    rw_fiber_handle *h = rw_sched_spawn_i64(send_pair, NULL);
    assert(rw_chan_select(chs, 2, outs, oks, 0) == 1);
    assert(oks[1] == 1 && pv.a == 7 && pv.b == 8);
    rw_sched_join_i64(h);

    /* A buffered value wins over the default; a closed channel is ready. */
    rw_chan *b = rw_chan_new(2, sizeof(int64_t));
    int64_t five = 5;
    rw_chan_send(b, &five);
    rw_chan *one[1] = {b};
    void *o1[1] = {&iv};
    assert(rw_chan_select(one, 1, o1, oks, 1) == 0 && oks[0] == 1 && iv == 5);
    rw_chan_close(b);
    assert(rw_chan_select(one, 1, o1, oks, 0) == 0 && oks[0] == 0);

    /* The same channel twice: one value is received once. */
    rw_chan *twice[2] = {g_ints, g_ints};
    void *o2[2] = {&iv, &iv};
    rw_chan_close(g_ints);
    int64_t r = rw_chan_select(twice, 2, o2, oks, 0);
    assert((r == 0 || r == 1) && oks[r] == 0);

    rw_sched_shutdown();
    printf("test_select: OK\n");
    return 0;
}
