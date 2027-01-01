#ifndef RW_TLS_H
#define RW_TLS_H

#include <stdint.h>

#include "../runtime.h"

#ifdef __cplusplus
extern "C" {
#endif

/* TLS on sockets (spec 127). A handle stays the fd of its socket; the state
 * is in a table by fd. Failures are -1 with rw_errno, as in the impls of io.c. */
typedef struct rw_tls rw_tls;

/* The TLS state of fd, or NULL for any other handle. Give it back with
 * rw_tls_put: a fiber may close the handle while another one uses it. */
rw_tls *rw_tls_get(int fd);
void    rw_tls_put(rw_tls *t);

/* Make the connected socket fd a client of `host`, and shake hands. `ca` is a
 * file of certificates to trust instead of the system's, or "". */
int rw_tls_connect(int fd, const char *host, const char *ca, int64_t deadline_ns);

/* Make the listening socket fd give out TLS connections. */
int rw_tls_listen(int fd, const char *cert, const char *key);

/* Make `fd`, accepted on `listener`, a server. The first read or write shakes
 * hands, so that a slow client does not hold up the accept loop. */
int rw_tls_accept(rw_tls *listener, int fd);

/* Like read(2) and write(2), but they wait. 0 from a read is the end that the
 * peer announced. *deadline < 0 means "from the timeout of the handle". */
int64_t rw_tls_read(rw_tls *t, int fd, char *buf, int64_t max);
int64_t rw_tls_write(rw_tls *t, int fd, const char *buf, int64_t len, int64_t *deadline);

/* Tell the peer that no more data follows, if that is possible at once. */
void rw_tls_finish(rw_tls *t);

/* Called by rw_close before the socket is closed. */
void rw_tls_close(int fd);

/* The parts of last_error that are about TLS: an X.509 verification result,
 * or the reason code of OpenSSL. NULL if `err` is not one. */
const char *rw_tls_error_name(int64_t err);
const char *rw_tls_error_message(int64_t err);

#ifdef __cplusplus
}
#endif

#endif /* RW_TLS_H */
