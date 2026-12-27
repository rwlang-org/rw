/*
 * Channels (spec 44).
 *
 * All state is guarded by the channel's mutex. A sender or receiver that
 * cannot proceed appends a waiter (living on its own stack) to the channel
 * and blocks:
 *   - on a worker fiber, it parks with rw_sched_park_commit; the commit
 *     releases the channel mutex only after the fiber's context is saved,
 *     so the side that completes the operation (which needs the mutex) can
 *     never re-enqueue a half-saved fiber (spec 24);
 *   - on a thread that is not a fiber (main), it waits on a per-waiter
 *     condition variable.
 * The completing side copies the value directly into / out of the waiter,
 * marks it done, and wakes it.
 */

#include "chan.h"
#include "rwgc.h"
#include "fiber/sched.h"

#include <pthread.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

struct rw_select;

typedef struct rw_waiter {
    struct rw_waiter *next;
    struct rw_select *sel;     /* non-NULL: one case of a select (spec 78) */
    int64_t           idx;     /* the case index within sel */
    rw_fiber_handle  *fiber;   /* NULL: a non-fiber thread waiting on cv */
    pthread_cond_t    cv;
    void             *value;   /* send: source; recv: destination */
    int               done;
    int8_t            ok;      /* recv: 1 = got a value, 0 = closed */
} rw_waiter;

typedef struct {
    rw_waiter *head, *tail;
} rw_waitq;

struct rw_chan {
    pthread_mutex_t mu;
    int64_t  cap, elem_size;
    char    *buf;
    int64_t  head, len;        /* ring buffer of cap elements */
    int      closed;
    rw_waitq senders, receivers;
};

static void q_push(rw_waitq *q, rw_waiter *w) {
    w->next = NULL;
    if (q->tail) q->tail->next = w; else q->head = w;
    q->tail = w;
}

static rw_waiter *q_pop(rw_waitq *q) {
    rw_waiter *w = q->head;
    if (w) {
        q->head = w->next;
        if (!q->head) q->tail = NULL;
    }
    return w;
}

rw_chan *rw_chan_new(int64_t capacity, int64_t elem_size) {
    if (capacity < 0) {
        fputs("rw: chan_new: negative capacity\n", stderr);
        abort();
    }
    rw_chan *c = (rw_chan *)rw_gc_alloc(sizeof *c);   /* zero-filled (spec 67) */
    pthread_mutex_init(&c->mu, NULL);
    c->cap = capacity;
    c->elem_size = elem_size;
    if (capacity > 0) {
        c->buf = (char *)rw_gc_alloc((size_t)(capacity * elem_size));
    }
    return c;
}

/* A select blocked on several channels (spec 78). Its waiters sit in the
 * receiver queues of all of them; the first party to complete one claims
 * the whole select by setting `fired`, and the others skip its waiters. */
typedef struct rw_select {
    _Atomic int64_t  fired;    /* -1 until a case fires */
    rw_fiber_handle *fiber;    /* NULL: a non-fiber thread waiting on cv */
    pthread_mutex_t  mu;       /* non-fiber wait only */
    pthread_cond_t   cv;
    int              done;
} rw_select;

/* Called with the waiter's channel mutex held, before completing w: 1 if
 * the caller may complete it, 0 if it is a case of a select that another
 * case already won (drop it and try the next waiter). */
static int claim(rw_waiter *w) {
    if (!w->sel) return 1;
    int64_t none = -1;
    return atomic_compare_exchange_strong(&w->sel->fired, &none, w->idx);
}

/* Wake a waiter whose operation the caller (holding c->mu) completed. */
static void wake(rw_waiter *w) {
    if (w->sel) {
        rw_select *s = w->sel;
        if (s->fiber) {
            rw_sched_enqueue_ready(s->fiber);
        } else {
            pthread_mutex_lock(&s->mu);
            s->done = 1;
            pthread_cond_signal(&s->cv);
            pthread_mutex_unlock(&s->mu);
        }
        return;
    }
    w->done = 1;
    if (w->fiber) rw_sched_enqueue_ready(w->fiber);
    else pthread_cond_signal(&w->cv);
}

/* The first receiver that may still be completed, or NULL. */
static rw_waiter *pop_receiver(rw_chan *c) {
    rw_waiter *r;
    while ((r = q_pop(&c->receivers)) != NULL && !claim(r)) {}
    return r;
}

static void unlock_commit(rw_fiber_handle *self, void *arg) {
    (void)self;
    pthread_mutex_unlock(&((rw_chan *)arg)->mu);
}

/* Block until another party completes w. Called with c->mu held; returns
 * with it released. */
static void block_on(rw_chan *c, rw_waiter *w) {
    w->fiber = rw_sched_current_fiber();
    w->done = 0;
    if (w->fiber) {
        rw_sched_park_commit(unlock_commit, c);   /* releases c->mu */
        return;                                   /* woken with done == 1 */
    }
    pthread_cond_init(&w->cv, NULL);
    while (!w->done) pthread_cond_wait(&w->cv, &c->mu);
    pthread_cond_destroy(&w->cv);
    pthread_mutex_unlock(&c->mu);
}

void rw_chan_send(rw_chan *c, const void *value) {
    pthread_mutex_lock(&c->mu);
    if (c->closed) {
        pthread_mutex_unlock(&c->mu);
        fputs("rw: send on a closed channel\n", stderr);
        abort();
    }
    rw_waiter *r = pop_receiver(c);
    if (r) {  /* hand the value straight to a waiting receiver */
        memcpy(r->value, value, (size_t)c->elem_size);
        r->ok = 1;
        wake(r);
        pthread_mutex_unlock(&c->mu);
        return;
    }
    if (c->len < c->cap) {
        memcpy(c->buf + ((c->head + c->len) % c->cap) * c->elem_size, value, (size_t)c->elem_size);
        c->len++;
        pthread_mutex_unlock(&c->mu);
        return;
    }
    rw_waiter w = {0};
    w.value = (void *)value;
    q_push(&c->senders, &w);
    block_on(c, &w);
    if (!w.ok) {  /* the channel was closed while we waited */
        fputs("rw: send on a closed channel\n", stderr);
        abort();
    }
}

/* With c->mu held: receive at once if a value is buffered or a sender is
 * waiting, or report "closed". Returns 1 when done, with the Option tag in
 * *ok; 0 when the receiver would have to wait. */
static int recv_now(rw_chan *c, void *value_out, int8_t *ok) {
    if (c->len > 0) {
        memcpy(value_out, c->buf + c->head * c->elem_size, (size_t)c->elem_size);
        c->head = (c->head + 1) % c->cap;
        c->len--;
        rw_waiter *s = q_pop(&c->senders);
        if (s) {  /* the freed slot goes to the first blocked sender */
            memcpy(c->buf + ((c->head + c->len) % c->cap) * c->elem_size, s->value,
                   (size_t)c->elem_size);
            c->len++;
            s->ok = 1;
            wake(s);
        }
        *ok = 1;
        return 1;
    }
    rw_waiter *s = q_pop(&c->senders);
    if (s) {  /* rendezvous: take the value straight from a waiting sender */
        memcpy(value_out, s->value, (size_t)c->elem_size);
        s->ok = 1;
        wake(s);
        *ok = 1;
        return 1;
    }
    if (c->closed) {
        *ok = 0;
        return 1;
    }
    return 0;
}

int8_t rw_chan_recv(rw_chan *c, void *value_out) {
    pthread_mutex_lock(&c->mu);
    int8_t ok;
    if (recv_now(c, value_out, &ok)) {
        pthread_mutex_unlock(&c->mu);
        return ok;
    }
    rw_waiter w = {0};
    w.value = value_out;
    w.ok = 0;
    q_push(&c->receivers, &w);
    block_on(c, &w);
    return w.ok;
}

void rw_chan_close(rw_chan *c) {
    pthread_mutex_lock(&c->mu);
    if (!c->closed) {
        c->closed = 1;
        rw_waiter *w;
        while ((w = pop_receiver(c)) != NULL) { w->ok = 0; wake(w); }
        while ((w = q_pop(&c->senders)) != NULL) { w->ok = 0; wake(w); }
    }
    pthread_mutex_unlock(&c->mu);
}

/* ---------- select (spec 78) ---------- */

static void q_remove(rw_waitq *q, rw_waiter *w) {
    rw_waiter *prev = NULL;
    for (rw_waiter *x = q->head; x; prev = x, x = x->next) {
        if (x != w) continue;
        if (prev) prev->next = x->next; else q->head = x->next;
        if (q->tail == x) q->tail = prev;
        return;
    }
}

static int cmp_chan(const void *a, const void *b) {
    uintptr_t x = (uintptr_t)*(rw_chan *const *)a, y = (uintptr_t)*(rw_chan *const *)b;
    return x < y ? -1 : x > y;
}

typedef struct {
    rw_chan **locked;   /* distinct channels, in lock (address) order */
    int64_t   n;
} select_locks;

static void unlock_all(rw_chan **locked, int64_t n) {
    for (int64_t i = 0; i < n; i++) pthread_mutex_unlock(&locked[i]->mu);
}

static void select_commit(rw_fiber_handle *self, void *arg) {
    (void)self;
    /* Copy the list first: once one channel is unlocked the fiber may be
     * resumed elsewhere and its stack (where arg lives) reused. */
    select_locks *sl = (select_locks *)arg;
    int64_t n = sl->n;
    rw_chan *copy[n];
    memcpy(copy, sl->locked, (size_t)n * sizeof copy[0]);
    unlock_all(copy, n);
}

static _Thread_local uint64_t select_rng;

static int64_t random_start(int64_t n) {
    if (!select_rng) select_rng = (uint64_t)(uintptr_t)&select_rng | 1;
    select_rng ^= select_rng << 13;
    select_rng ^= select_rng >> 7;
    select_rng ^= select_rng << 17;
    return (int64_t)(select_rng % (uint64_t)n);
}

int64_t rw_chan_select(rw_chan **chs, int64_t n, void **outs, int8_t *oks, int8_t has_default) {
    /* Lock every distinct channel in address order (other operations lock
     * one channel at a time, so this cannot deadlock). */
    rw_chan *locked[n];
    memcpy(locked, chs, (size_t)n * sizeof locked[0]);
    qsort(locked, (size_t)n, sizeof locked[0], cmp_chan);
    int64_t nl = 0;
    for (int64_t i = 0; i < n; i++) {
        if (nl == 0 || locked[nl - 1] != locked[i]) locked[nl++] = locked[i];
    }
    for (int64_t i = 0; i < nl; i++) pthread_mutex_lock(&locked[i]->mu);

    int64_t start = random_start(n);
    for (int64_t k = 0; k < n; k++) {
        int64_t i = (start + k) % n;
        if (recv_now(chs[i], outs[i], &oks[i])) {
            unlock_all(locked, nl);
            return i;
        }
    }
    if (has_default) {
        unlock_all(locked, nl);
        return -1;
    }

    rw_select sel;
    atomic_init(&sel.fired, -1);
    sel.fiber = rw_sched_current_fiber();
    sel.done = 0;
    rw_waiter ws[n];
    memset(ws, 0, sizeof ws);
    for (int64_t i = 0; i < n; i++) {
        ws[i].sel = &sel;
        ws[i].idx = i;
        ws[i].value = outs[i];
        q_push(&chs[i]->receivers, &ws[i]);
    }
    if (sel.fiber) {
        select_locks sl = {locked, nl};
        rw_sched_park_commit(select_commit, &sl);   /* releases every lock */
    } else {
        pthread_mutex_init(&sel.mu, NULL);
        pthread_cond_init(&sel.cv, NULL);
        unlock_all(locked, nl);
        pthread_mutex_lock(&sel.mu);
        while (!sel.done) pthread_cond_wait(&sel.cv, &sel.mu);
        pthread_mutex_unlock(&sel.mu);
        pthread_cond_destroy(&sel.cv);
        pthread_mutex_destroy(&sel.mu);
    }

    /* Take the losing cases off their queues before ws goes away. A waker
     * that already popped one saw `fired` set and dropped it. */
    int64_t won = atomic_load(&sel.fired);
    for (int64_t i = 0; i < n; i++) {
        if (i == won) continue;
        pthread_mutex_lock(&chs[i]->mu);
        q_remove(&chs[i]->receivers, &ws[i]);
        pthread_mutex_unlock(&chs[i]->mu);
    }
    oks[won] = ws[won].ok;
    return won;
}

int64_t rw_chan_len(rw_chan *c) {
    pthread_mutex_lock(&c->mu);
    int64_t n = c->len;
    pthread_mutex_unlock(&c->mu);
    return n;
}

/* ---------- Mutex (spec 46) ----------
 *
 * Same waiter machinery as channels. unlock hands the lock directly to the
 * first waiter (no barging), so waiters acquire it in FIFO order. */

struct rw_mutex {
    pthread_mutex_t mu;
    int      locked;
    rw_waitq waiters;
};

rw_mutex *rw_mutex_new(void) {
    rw_mutex *m = (rw_mutex *)rw_gc_alloc(sizeof *m);
    pthread_mutex_init(&m->mu, NULL);
    return m;
}

static void mutex_unlock_commit(rw_fiber_handle *self, void *arg) {
    (void)self;
    pthread_mutex_unlock(&((rw_mutex *)arg)->mu);
}

void rw_mutex_lock(rw_mutex *m) {
    pthread_mutex_lock(&m->mu);
    if (!m->locked) {
        m->locked = 1;
        pthread_mutex_unlock(&m->mu);
        return;
    }
    rw_waiter w = {0};
    w.value = NULL;
    q_push(&m->waiters, &w);
    w.fiber = rw_sched_current_fiber();
    w.done = 0;
    if (w.fiber) {
        rw_sched_park_commit(mutex_unlock_commit, m);  /* releases m->mu */
        return;  /* the unlocker handed us the lock */
    }
    pthread_cond_init(&w.cv, NULL);
    while (!w.done) pthread_cond_wait(&w.cv, &m->mu);
    pthread_cond_destroy(&w.cv);
    pthread_mutex_unlock(&m->mu);
}

int8_t rw_mutex_try_lock(rw_mutex *m) {
    pthread_mutex_lock(&m->mu);
    int8_t got = !m->locked;
    if (got) m->locked = 1;
    pthread_mutex_unlock(&m->mu);
    return got;
}

void rw_mutex_unlock(rw_mutex *m) {
    pthread_mutex_lock(&m->mu);
    if (!m->locked) {
        pthread_mutex_unlock(&m->mu);
        fputs("rw: unlock of a mutex that is not locked\n", stderr);
        abort();
    }
    rw_waiter *w = q_pop(&m->waiters);
    if (w) {
        wake(w);          /* ownership passes to w; stays locked */
    } else {
        m->locked = 0;
    }
    pthread_mutex_unlock(&m->mu);
}

/* ---------- RWLock and CondVar (spec 76) ---------- */

static void pmutex_unlock_commit(rw_fiber_handle *self, void *arg) {
    (void)self;
    pthread_mutex_unlock((pthread_mutex_t *)arg);
}

/* Push w (already filled in) onto q and block until someone wake()s it.
 * Called with *mu held; returns with it released. */
static void wait_on(pthread_mutex_t *mu, rw_waitq *q, rw_waiter *w) {
    q_push(q, w);
    w->fiber = rw_sched_current_fiber();
    w->done = 0;
    if (w->fiber) {
        rw_sched_park_commit(pmutex_unlock_commit, mu);  /* releases *mu */
        return;
    }
    pthread_cond_init(&w->cv, NULL);
    while (!w->done) pthread_cond_wait(&w->cv, mu);
    pthread_cond_destroy(&w->cv);
    pthread_mutex_unlock(mu);
}

/* A waiter's `value` tells what it waits for. */
static char RW_WANT_WRITE;
#define WANTS_WRITE(w) ((w)->value == &RW_WANT_WRITE)

struct rw_rwlock {
    pthread_mutex_t mu;
    int64_t  readers;   /* holders of the read lock */
    int      writer;    /* 1 while the write lock is held */
    rw_waitq waiters;   /* FIFO of readers and writers */
};

rw_rwlock *rw_rwlock_new(void) {
    rw_rwlock *l = (rw_rwlock *)rw_gc_alloc(sizeof *l);
    pthread_mutex_init(&l->mu, NULL);
    return l;
}

/* Hand the lock to waiters at the head of the queue: one writer once the
 * lock is free, or every reader up to the next writer while no writer
 * holds it. Called with l->mu held. */
static void rwlock_grant(rw_rwlock *l) {
    rw_waiter *w;
    while ((w = l->waiters.head) != NULL && !l->writer) {
        if (WANTS_WRITE(w)) {
            if (l->readers > 0) return;
            l->writer = 1;
            wake(q_pop(&l->waiters));
            return;
        }
        l->readers++;
        wake(q_pop(&l->waiters));
    }
}

void rw_rwlock_lock_read(rw_rwlock *l) {
    pthread_mutex_lock(&l->mu);
    /* A queued writer goes first, so a stream of readers cannot starve it. */
    if (!l->writer && !l->waiters.head) {
        l->readers++;
        pthread_mutex_unlock(&l->mu);
        return;
    }
    rw_waiter w = {0};
    w.value = NULL;
    wait_on(&l->mu, &l->waiters, &w);   /* rwlock_grant counted us in */
}

void rw_rwlock_lock_write(rw_rwlock *l) {
    pthread_mutex_lock(&l->mu);
    if (!l->writer && l->readers == 0 && !l->waiters.head) {
        l->writer = 1;
        pthread_mutex_unlock(&l->mu);
        return;
    }
    rw_waiter w = {0};
    w.value = &RW_WANT_WRITE;
    wait_on(&l->mu, &l->waiters, &w);   /* rwlock_grant set l->writer */
}

void rw_rwlock_unlock_read(rw_rwlock *l) {
    pthread_mutex_lock(&l->mu);
    if (l->readers == 0) {
        pthread_mutex_unlock(&l->mu);
        fputs("rw: read unlock of an RWLock that is not read-locked\n", stderr);
        abort();
    }
    l->readers--;
    rwlock_grant(l);
    pthread_mutex_unlock(&l->mu);
}

void rw_rwlock_unlock_write(rw_rwlock *l) {
    pthread_mutex_lock(&l->mu);
    if (!l->writer) {
        pthread_mutex_unlock(&l->mu);
        fputs("rw: write unlock of an RWLock that is not write-locked\n", stderr);
        abort();
    }
    l->writer = 0;
    rwlock_grant(l);
    pthread_mutex_unlock(&l->mu);
}

struct rw_cond {
    pthread_mutex_t mu;
    rw_waitq waiters;
};

rw_cond *rw_cond_new(void) {
    rw_cond *c = (rw_cond *)rw_gc_alloc(sizeof *c);
    pthread_mutex_init(&c->mu, NULL);
    return c;
}

void rw_cond_wait(rw_cond *c, rw_mutex *m) {
    rw_waiter w = {0};
    w.value = NULL;
    /* Enqueue before releasing m: a signal sent after m is released must
     * find us in the queue. The signaller needs c->mu to pop us, and
     * wait_on releases c->mu only once we are parked. */
    pthread_mutex_lock(&c->mu);
    rw_mutex_unlock(m);                 /* aborts if m is not locked */
    wait_on(&c->mu, &c->waiters, &w);
    rw_mutex_lock(m);
}

void rw_cond_signal(rw_cond *c) {
    pthread_mutex_lock(&c->mu);
    rw_waiter *w = q_pop(&c->waiters);
    if (w) wake(w);
    pthread_mutex_unlock(&c->mu);
}

void rw_cond_broadcast(rw_cond *c) {
    pthread_mutex_lock(&c->mu);
    rw_waiter *w;
    while ((w = q_pop(&c->waiters)) != NULL) wake(w);
    pthread_mutex_unlock(&c->mu);
}
