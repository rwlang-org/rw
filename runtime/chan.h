#ifndef RW_CHAN_H
#define RW_CHAN_H

#include <stdint.h>

/* Channel[T] (spec 44): a FIFO queue between fibers (and the main thread)
 * with capacity 0 (rendezvous) or N. Values are elem_size bytes, passed by
 * pointer. */
typedef struct rw_chan rw_chan;

rw_chan *rw_chan_new  (int64_t capacity, int64_t elem_size);
void     rw_chan_send (rw_chan *c, const void *value);   /* aborts if closed */
int8_t   rw_chan_recv (rw_chan *c, void *value_out);     /* 0 once closed and empty */
void     rw_chan_close(rw_chan *c);
int64_t  rw_chan_len  (rw_chan *c);                      /* buffered values */

/* select over receives (spec 78): wait until one of the n channels can
 * deliver (a value, or "closed"), receive from it into outs[i] with its
 * Option tag in oks[i], and return i. With has_default, return -1 at once
 * when none is ready. Ready channels are tried from a random start. */
int64_t  rw_chan_select(rw_chan **chs, int64_t n, void **outs, int8_t *oks, int8_t has_default);

#endif

/* Mutex (spec 46): a fiber-aware lock. A fiber that must wait parks (its
 * worker runs other fibers); a non-fiber thread waits on a condition
 * variable. Waiters acquire it in FIFO order. */
typedef struct rw_mutex rw_mutex;

rw_mutex *rw_mutex_new   (void);
void      rw_mutex_lock  (rw_mutex *m);
void      rw_mutex_unlock(rw_mutex *m);   /* aborts if not locked */
int8_t    rw_mutex_try_lock(rw_mutex *m);

/* RWLock and CondVar (spec 76), built on the same waiter queue. */
typedef struct rw_rwlock rw_rwlock;

rw_rwlock *rw_rwlock_new        (void);
void       rw_rwlock_lock_read  (rw_rwlock *l);
void       rw_rwlock_unlock_read(rw_rwlock *l);   /* aborts if not read-locked */
void       rw_rwlock_lock_write (rw_rwlock *l);
void       rw_rwlock_unlock_write(rw_rwlock *l);  /* aborts if not write-locked */

typedef struct rw_cond rw_cond;

rw_cond *rw_cond_new      (void);
void     rw_cond_wait     (rw_cond *c, rw_mutex *m);  /* m must be locked */
void     rw_cond_signal   (rw_cond *c);
void     rw_cond_broadcast(rw_cond *c);
