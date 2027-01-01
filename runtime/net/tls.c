/*
 * TLS on sockets, with OpenSSL 3. See docs/specs/127-tls.md.
 *
 * OpenSSL is loaded when a program first uses a tls:// address, so programs
 * that do not need it neither link nor require it. That is also why its
 * functions and constants are declared here and not taken from its headers;
 * they are part of its stable ABI.
 *
 * An SSL object is not thread safe, and its calls do not block because the
 * socket is nonblocking: each one runs under the lock of the connection, and a
 * fiber waits on the netpoller only after it has let go of the lock.
 */

#include "tls.h"
#include "netpoller.h"
#include "../aio.h"
#include "../fiber/sched.h"
#include "../timer.h"

#include <arpa/inet.h>
#include <dlfcn.h>
#include <errno.h>
#include <gc/gc.h>
#include <limits.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

/* ---- OpenSSL ---- */

typedef struct ssl_st SSL;
typedef struct ssl_ctx_st SSL_CTX;
typedef struct ssl_method_st SSL_METHOD;

#define SSL_FUNCTIONS(F) \
    F(int, OPENSSL_init_ssl, (uint64_t, const void *)) \
    F(const SSL_METHOD *, TLS_client_method, (void)) \
    F(const SSL_METHOD *, TLS_server_method, (void)) \
    F(SSL_CTX *, SSL_CTX_new, (const SSL_METHOD *)) \
    F(void, SSL_CTX_free, (SSL_CTX *)) \
    F(long, SSL_CTX_ctrl, (SSL_CTX *, int, long, void *)) \
    F(uint64_t, SSL_CTX_set_options, (SSL_CTX *, uint64_t)) \
    F(int, SSL_CTX_set_default_verify_paths, (SSL_CTX *)) \
    F(int, SSL_CTX_load_verify_locations, (SSL_CTX *, const char *, const char *)) \
    F(void, SSL_CTX_set_verify, (SSL_CTX *, int, void *)) \
    F(void, SSL_CTX_set_default_passwd_cb, (SSL_CTX *, int (*)(char *, int, int, void *))) \
    F(int, SSL_CTX_use_certificate_chain_file, (SSL_CTX *, const char *)) \
    F(int, SSL_CTX_use_PrivateKey_file, (SSL_CTX *, const char *, int)) \
    F(int, SSL_CTX_check_private_key, (const SSL_CTX *)) \
    F(SSL *, SSL_new, (SSL_CTX *)) \
    F(void, SSL_free, (SSL *)) \
    F(int, SSL_set_fd, (SSL *, int)) \
    F(void, SSL_set_connect_state, (SSL *)) \
    F(void, SSL_set_accept_state, (SSL *)) \
    F(long, SSL_ctrl, (SSL *, int, long, void *)) \
    F(int, SSL_set1_host, (SSL *, const char *)) \
    F(void *, SSL_get0_param, (SSL *)) \
    F(int, SSL_do_handshake, (SSL *)) \
    F(int, SSL_read, (SSL *, void *, int)) \
    F(int, SSL_write, (SSL *, const void *, int)) \
    F(int, SSL_shutdown, (SSL *)) \
    F(int, SSL_get_error, (const SSL *, int)) \
    F(long, SSL_get_verify_result, (const SSL *)) \
    F(int, X509_VERIFY_PARAM_set1_ip_asc, (void *, const char *)) \
    F(const char *, X509_verify_cert_error_string, (long)) \
    F(const char *, X509_get_default_cert_file, (void)) \
    F(void, ERR_clear_error, (void)) \
    F(unsigned long, ERR_peek_error, (void)) \
    F(const char *, ERR_reason_error_string, (unsigned long))

static struct {
#define F(ret, name, args) ret (*name) args;
    SSL_FUNCTIONS(F)
#undef F
} ossl;

enum {
    INIT_NO_ATEXIT = 0x00080000,
    CTRL_MODE = 33, CTRL_SET_SERVER_NAME = 55, CTRL_SET_MIN_VERSION = 123,
    MODE_PARTIAL_WRITE = 1, MODE_MOVING_BUFFER = 2, MODE_RELEASE_BUFFERS = 16,
    OP_NO_RENEGOTIATION = 1 << 30,
    TLS_1_2 = 0x0303,
    VERIFY_PEER = 1,
    FILETYPE_PEM = 1,
    ERROR_NONE = 0, ERROR_SSL = 1, ERROR_WANT_READ = 2, ERROR_WANT_WRITE = 3, ERROR_SYSCALL = 5,
    ERROR_ZERO_RETURN = 6,
    LIB_SSL = 20, REASON_UNEXPECTED_EOF = 294,
};

#ifdef __APPLE__
#define LIBSSL "libssl.3.dylib"
#else
#define LIBSSL "libssl.so.3"
#endif

static void *open_libssl(void) {
    char path[PATH_MAX];
    void *lib;
    const char *dir = getenv("RW_OPENSSL_DIR");
    if (dir && *dir) {
        snprintf(path, sizeof path, "%s/%s", dir, LIBSSL);
        return dlopen(path, RTLD_NOW | RTLD_LOCAL);
    }
    /* With a GC from Homebrew, take its OpenSSL too: PREFIX/opt/bdw-gc/... or
     * PREFIX/Cellar/bdw-gc/... */
    Dl_info gc;
    if (dladdr((void *)(uintptr_t)GC_malloc, &gc) && gc.dli_fname) {
        const char *at = strstr(gc.dli_fname, "/opt/bdw-gc/");
        if (!at) at = strstr(gc.dli_fname, "/Cellar/bdw-gc/");
        if (at) {
            snprintf(path, sizeof path, "%.*s/opt/openssl@3/lib/%s", (int)(at - gc.dli_fname), gc.dli_fname, LIBSSL);
            if ((lib = dlopen(path, RTLD_NOW | RTLD_LOCAL))) return lib;
        }
    }
    if ((lib = dlopen(LIBSSL, RTLD_NOW | RTLD_LOCAL))) return lib;
    static const char *const places[] = { "/opt/homebrew/opt/openssl@3/lib", "/usr/local/opt/openssl@3/lib" };
    for (size_t i = 0; i < sizeof places / sizeof places[0]; i++) {
        snprintf(path, sizeof path, "%s/%s", places[i], LIBSSL);
        if ((lib = dlopen(path, RTLD_NOW | RTLD_LOCAL))) return lib;
    }
    return NULL;
}

static int load_functions(void) {
    /* A collection must not start while this thread has the lock of the
     * dynamic loader, which the GC takes to find the libraries. */
    GC_disable();
    void *lib = open_libssl();
    GC_enable();
    if (!lib) return 0;
#define F(ret, name, args) \
    if (!(*(void **)&ossl.name = dlsym(lib, #name))) return 0;
    SSL_FUNCTIONS(F)
#undef F
    /* Fibers may still be running when the program exits. */
    return ossl.OPENSSL_init_ssl(INIT_NO_ATEXIT, NULL) == 1;
}

static pthread_once_t g_once = PTHREAD_ONCE_INIT;
static _Atomic int    g_loaded = 0;

static void load_once(void) { atomic_store(&g_loaded, load_functions()); }

/* Not on a fiber: dlopen needs more stack. */
static int load(void) {
    pthread_once(&g_once, load_once);
    if (atomic_load(&g_loaded)) return 1;
    rw_errno = RW_ENOTLS;
    return 0;
}

/* ---- handles ---- */

struct rw_tls {
    SSL            *ssl;      /* NULL for a listener */
    SSL_CTX        *ctx;      /* of a listener */
    pthread_mutex_t lock;
    _Atomic int     refs;
    _Atomic int     ready;    /* has shaken hands */
    /* These are under the lock. */
    int             closed;
    int             failed;   /* the error that ended the connection */
    int             write_failed;
    const void     *writer;   /* whose write OpenSSL has to finish first */
};

#define CHUNK  1024
#define CHUNKS 4096   /* fds up to 4M, as in netpoller.c */
#define LOCKS  64

static _Atomic(_Atomic(rw_tls *) *) g_chunks[CHUNKS];
static pthread_mutex_t g_locks[LOCKS] = { [0 ... LOCKS - 1] = PTHREAD_MUTEX_INITIALIZER };

static _Atomic(rw_tls *) *slot_of(int fd, int make) {
    if (fd < 0 || fd >= CHUNK * CHUNKS) return NULL;
    _Atomic(rw_tls *) *chunk = atomic_load_explicit(&g_chunks[fd / CHUNK], memory_order_acquire);
    if (!chunk) {
        if (!make) return NULL;
        _Atomic(rw_tls *) *fresh = calloc(CHUNK, sizeof *fresh);
        if (!fresh) return NULL;
        if (atomic_compare_exchange_strong(&g_chunks[fd / CHUNK], &chunk, fresh)) chunk = fresh;
        else free(fresh);
    }
    return &chunk[fd % CHUNK];
}

rw_tls *rw_tls_get(int fd) {
    _Atomic(rw_tls *) *slot = slot_of(fd, 0);
    if (!slot || !atomic_load_explicit(slot, memory_order_acquire)) return NULL;
    pthread_mutex_lock(&g_locks[fd % LOCKS]);
    rw_tls *t = atomic_load(slot);
    if (t) atomic_fetch_add(&t->refs, 1);
    pthread_mutex_unlock(&g_locks[fd % LOCKS]);
    return t;
}

void rw_tls_put(rw_tls *t) {
    if (atomic_fetch_sub(&t->refs, 1) != 1) return;
    if (t->ssl) ossl.SSL_free(t->ssl);
    if (t->ctx) ossl.SSL_CTX_free(t->ctx);
    pthread_mutex_destroy(&t->lock);
    free(t);
}

/* Takes over ssl and ctx, also when it fails. */
static int attach(int fd, SSL *ssl, SSL_CTX *ctx) {
    _Atomic(rw_tls *) *slot = slot_of(fd, 1);
    rw_tls *t = slot ? calloc(1, sizeof *t) : NULL;
    if (!t) {
        if (ssl) ossl.SSL_free(ssl);
        if (ctx) ossl.SSL_CTX_free(ctx);
        rw_errno = ENOMEM;
        return -1;
    }
    t->ssl = ssl;
    t->ctx = ctx;
    pthread_mutex_init(&t->lock, NULL);
    atomic_store(&t->refs, 1);
    atomic_store_explicit(slot, t, memory_order_release);
    return 0;
}

/* With the lock: say that no more data follows, if nothing is in the way. */
static void send_end(rw_tls *t) {
    if (!t->ssl || !atomic_load(&t->ready) || t->closed || t->failed || t->writer) return;
    ossl.ERR_clear_error();
    ossl.SSL_shutdown(t->ssl);
}

void rw_tls_finish(rw_tls *t) {
    pthread_mutex_lock(&t->lock);
    send_end(t);
    pthread_mutex_unlock(&t->lock);
}

void rw_tls_close(int fd) {
    _Atomic(rw_tls *) *slot = slot_of(fd, 0);
    if (!slot || !atomic_load_explicit(slot, memory_order_acquire)) return;
    pthread_mutex_lock(&g_locks[fd % LOCKS]);
    rw_tls *t = atomic_exchange(slot, NULL);
    pthread_mutex_unlock(&g_locks[fd % LOCKS]);
    if (!t) return;
    pthread_mutex_lock(&t->lock);
    send_end(t);
    t->closed = 1;   /* the number of the fd may soon be another socket's */
    pthread_mutex_unlock(&t->lock);
    rw_tls_put(t);
}

/* ---- one call into OpenSSL ---- */

typedef enum { DO_HANDSHAKE, DO_READ, DO_WRITE } step_kind;

typedef struct {
    rw_tls     *t;
    step_kind   kind;
    void       *buf;
    int         len;
    const void *who;      /* identifies a writer */
    int         result;   /* > 0, or 0 for the end of the data */
    int         want;     /* RW_NET_READ / RW_NET_WRITE to wait for, or -1 */
    int         err;
} step;

static int ssl_error(rw_tls *t, step_kind kind) {
    if (kind == DO_HANDSHAKE) {
        long v = ossl.SSL_get_verify_result(t->ssl);
        if (v > 0 && v < RW_ECERT_COUNT) return RW_ECERT + (int)v;
    }
    unsigned long e = ossl.ERR_peek_error();
    unsigned long lib = (e >> 23) & 0xff, reason = e & 0x7fffff;
    if (lib != LIB_SSL || reason >= RW_ETLS_COUNT) return RW_ETLS;
    /* The socket was closed without the message that announces the end. */
    return reason == REASON_UNEXPECTED_EOF ? ECONNRESET : RW_ETLS + (int)reason;
}

static void run_step(void *arg) {
    step *s = arg;
    rw_tls *t = s->t;
    s->want = -1;
    s->err = s->result = 0;
    pthread_mutex_lock(&t->lock);
    if (t->closed) s->err = EBADF;
    else if (t->failed) s->err = t->failed;
    else if (s->kind == DO_WRITE && t->write_failed) s->err = t->write_failed;
    else if (s->kind == DO_WRITE && t->writer && t->writer != s->who) s->want = RW_NET_WRITE;
    else {
        ossl.ERR_clear_error();
        rw_errno = 0;
        int r = s->kind == DO_HANDSHAKE ? ossl.SSL_do_handshake(t->ssl)
              : s->kind == DO_READ ? ossl.SSL_read(t->ssl, s->buf, s->len)
              : ossl.SSL_write(t->ssl, s->buf, s->len);
        int sys = rw_errno;
        switch (ossl.SSL_get_error(t->ssl, r)) {
        case ERROR_NONE:        s->result = r; break;
        case ERROR_ZERO_RETURN: if (s->kind != DO_READ) s->err = EPIPE; break;
        case ERROR_WANT_READ:   s->want = RW_NET_READ; break;
        case ERROR_WANT_WRITE:  s->want = RW_NET_WRITE; break;
        case ERROR_SYSCALL:     s->err = t->failed = sys ? sys : ECONNRESET; break;
        default:                s->err = t->failed = ssl_error(t, s->kind); break;
        }
        if (s->kind == DO_HANDSHAKE && s->result > 0) atomic_store(&t->ready, 1);
        if (s->kind == DO_WRITE) t->writer = s->want >= 0 ? s->who : NULL;
    }
    pthread_mutex_unlock(&t->lock);
}

/* ---- waiting ---- */

#define HANDSHAKE_SLICE_NS 50000000

static int handshake(rw_tls *t, int fd, int64_t deadline_ns) {
    while (!atomic_load(&t->ready)) {
        step s = { .t = t, .kind = DO_HANDSHAKE };
        rw_aio_call(run_step, &s);   /* checking certificates needs more stack than a fiber has */
        if (s.err) { rw_errno = s.err; return -1; }
        if (s.want < 0) break;
        /* Another fiber may be doing the same and read what this one waits
         * for, so look every now and then. */
        int r;
        do {
            int64_t slice = rw_mono_ns() + HANDSHAKE_SLICE_NS;
            int last = deadline_ns > 0 && deadline_ns <= slice;
            r = rw_net_block(fd, s.want, last ? deadline_ns : slice);
            if (r == RW_NET_CLOSED || (r && last)) { rw_errno = RW_NET_ERRNO(r); return -1; }
        } while (r && !atomic_load(&t->ready));
    }
    return 0;
}

static int prepare(rw_tls *t, int fd, int dir, int64_t *deadline) {
    if (!t->ssl) { rw_errno = EINVAL; return -1; }   /* a listener */
    if (atomic_load(&t->ready)) return 0;
    if (*deadline < 0) *deadline = rw_net_deadline(fd, dir);
    return handshake(t, fd, *deadline);
}

int64_t rw_tls_read(rw_tls *t, int fd, char *buf, int64_t max) {
    int64_t deadline = -1;
    if (prepare(t, fd, RW_NET_READ, &deadline) != 0) return -1;
    for (;;) {
        step s = { .t = t, .kind = DO_READ, .buf = buf, .len = max > INT_MAX ? INT_MAX : (int)max };
        run_step(&s);
        if (s.err) { rw_errno = s.err; return -1; }
        if (s.want < 0) return s.result;
        if (deadline < 0) deadline = rw_net_deadline(fd, RW_NET_READ);
        int r = rw_net_block(fd, s.want, deadline);
        if (r) { rw_errno = RW_NET_ERRNO(r); return -1; }
    }
}

/* All of it, and not one record: callers are used to a write that takes a
 * small text as a whole. After an error, what was written before counts. */
int64_t rw_tls_write(rw_tls *t, int fd, const char *buf, int64_t len, int64_t *deadline) {
    if (prepare(t, fd, RW_NET_WRITE, deadline) != 0) return -1;
    int64_t done = 0;
    while (done < len) {
        int64_t left = len - done;
        step s = { .t = t, .kind = DO_WRITE, .buf = (void *)(uintptr_t)(buf + done),
                   .len = left > INT_MAX ? INT_MAX : (int)left, .who = &done };
        run_step(&s);
        if (s.err) { rw_errno = s.err; return done > 0 ? done : -1; }
        if (s.want < 0) { done += s.result; continue; }
        if (*deadline < 0) *deadline = rw_net_deadline(fd, RW_NET_WRITE);
        int r = rw_net_block(fd, s.want, *deadline);
        if (r) {
            /* If a part of a record is out, nothing can follow it. */
            pthread_mutex_lock(&t->lock);
            if (t->writer == &done) t->write_failed = RW_NET_ERRNO(r);
            pthread_mutex_unlock(&t->lock);
            rw_errno = RW_NET_ERRNO(r);
            return done > 0 ? done : -1;
        }
    }
    return done;
}

/* ---- setting up ---- */

static int no_password(char *buf, int size, int writing, void *arg) {
    (void)buf; (void)size; (void)writing; (void)arg;
    return 0;   /* instead of asking for it on the terminal */
}

static SSL_CTX *new_ctx(const SSL_METHOD *method) {
    SSL_CTX *ctx = ossl.SSL_CTX_new(method);
    if (!ctx) { rw_errno = ENOMEM; return NULL; }
    ossl.SSL_CTX_ctrl(ctx, CTRL_SET_MIN_VERSION, TLS_1_2, NULL);
    ossl.SSL_CTX_ctrl(ctx, CTRL_MODE, MODE_PARTIAL_WRITE | MODE_MOVING_BUFFER | MODE_RELEASE_BUFFERS, NULL);
    ossl.SSL_CTX_set_options(ctx, OP_NO_RENEGOTIATION);
    ossl.SSL_CTX_set_default_passwd_cb(ctx, no_password);
    return ctx;
}

/* The certificates that OpenSSL was built to use, or those that SSL_CERT_FILE
 * and SSL_CERT_DIR name. An OpenSSL that does not come with the system may have
 * none (Homebrew's without ca-certificates), so then also those of the system. */
static void system_certificates(SSL_CTX *ctx) {
    static const char *const files[] = {
        "/etc/ssl/certs/ca-certificates.crt",   /* Debian, Alpine */
        "/etc/pki/tls/certs/ca-bundle.crt",     /* Fedora, RHEL */
        "/etc/ssl/cert.pem",                    /* macOS */
    };
    ossl.SSL_CTX_set_default_verify_paths(ctx);
    if (getenv("SSL_CERT_FILE") || getenv("SSL_CERT_DIR")
        || access(ossl.X509_get_default_cert_file(), R_OK) == 0) return;
    for (size_t i = 0; i < sizeof files / sizeof *files; i++)
        if (ossl.SSL_CTX_load_verify_locations(ctx, files[i], NULL) == 1) break;
    ossl.ERR_clear_error();
}

/* Reading the certificates of the system takes a while: once per program. */
static SSL_CTX *client_ctx(const char *ca, int *shared) {
    static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;
    static SSL_CTX *system_ctx;
    *shared = ca[0] == '\0';
    SSL_CTX *ctx = NULL;
    if (*shared) {
        pthread_mutex_lock(&lock);
        ctx = system_ctx;
        if (!ctx && (ctx = new_ctx(ossl.TLS_client_method()))) {
            system_certificates(ctx);
            ossl.SSL_CTX_set_verify(ctx, VERIFY_PEER, NULL);
            system_ctx = ctx;
        }
        pthread_mutex_unlock(&lock);
        return ctx;
    }
    if (access(ca, R_OK) != 0 || !(ctx = new_ctx(ossl.TLS_client_method()))) return NULL;
    if (ossl.SSL_CTX_load_verify_locations(ctx, ca, NULL) != 1) {
        ossl.SSL_CTX_free(ctx);
        rw_errno = EINVAL;
        return NULL;
    }
    ossl.SSL_CTX_set_verify(ctx, VERIFY_PEER, NULL);
    return ctx;
}

typedef struct {
    int         fd;
    const char *host, *ca;     /* client */
    const char *cert, *key;    /* listener */
    int         err;           /* 0 if it worked */
} setup;

static void setup_client(void *arg) {
    setup *s = arg;
    int shared;
    SSL_CTX *ctx;
    s->err = EINVAL;
    if (!load() || !(ctx = client_ctx(s->ca, &shared))) { s->err = rw_errno; return; }
    SSL *ssl = ossl.SSL_new(ctx);
    if (!shared) ossl.SSL_CTX_free(ctx);   /* ssl has a reference */
    if (!ssl) { s->err = ENOMEM; return; }
    unsigned char ip[sizeof(struct in6_addr)];
    int named;
    if (inet_pton(AF_INET, s->host, ip) == 1 || inet_pton(AF_INET6, s->host, ip) == 1) {
        named = ossl.X509_VERIFY_PARAM_set1_ip_asc(ossl.SSL_get0_param(ssl), s->host);
    } else {
        named = ossl.SSL_set1_host(ssl, s->host) == 1
             && ossl.SSL_ctrl(ssl, CTRL_SET_SERVER_NAME, 0, (void *)(uintptr_t)s->host) == 1;
    }
    /* Without the name, a certificate for any other host would do. */
    if (named != 1 || ossl.SSL_set_fd(ssl, s->fd) != 1) { ossl.SSL_free(ssl); return; }
    ossl.SSL_set_connect_state(ssl);
    s->err = attach(s->fd, ssl, NULL) == 0 ? 0 : rw_errno;
}

int rw_tls_connect(int fd, const char *host, const char *ca, int64_t deadline_ns) {
    setup s = { .fd = fd, .host = host, .ca = ca };
    rw_aio_call(setup_client, &s);
    if (s.err) { rw_errno = s.err; return -1; }
    rw_tls *t = rw_tls_get(fd);
    int rc = handshake(t, fd, deadline_ns);
    int saved = rw_errno;
    rw_tls_put(t);
    if (rc != 0) rw_tls_close(fd);
    rw_errno = saved;
    return rc;
}

static void setup_listener(void *arg) {
    setup *s = arg;
    SSL_CTX *ctx;
    if (!load() || access(s->cert, R_OK) != 0 || access(s->key, R_OK) != 0
        || !(ctx = new_ctx(ossl.TLS_server_method()))) { s->err = rw_errno; return; }
    if (ossl.SSL_CTX_use_certificate_chain_file(ctx, s->cert) != 1
        || ossl.SSL_CTX_use_PrivateKey_file(ctx, s->key, FILETYPE_PEM) != 1
        || ossl.SSL_CTX_check_private_key(ctx) != 1) {
        ossl.SSL_CTX_free(ctx);
        s->err = EINVAL;
        return;
    }
    s->err = attach(s->fd, NULL, ctx) == 0 ? 0 : rw_errno;
}

int rw_tls_listen(int fd, const char *cert, const char *key) {
    setup s = { .fd = fd, .cert = cert, .key = key };
    rw_aio_call(setup_listener, &s);
    if (s.err) { rw_errno = s.err; return -1; }
    return 0;
}

int rw_tls_accept(rw_tls *listener, int fd) {
    SSL *ssl = listener->ctx ? ossl.SSL_new(listener->ctx) : NULL;
    if (!ssl) { rw_errno = ENOMEM; return -1; }
    if (ossl.SSL_set_fd(ssl, fd) != 1) { ossl.SSL_free(ssl); rw_errno = ENOMEM; return -1; }
    ossl.SSL_set_accept_state(ssl);
    return attach(fd, ssl, NULL);
}

/* ---- errors ---- */

const char *rw_tls_error_name(int64_t err) {
    if (err == RW_ENOTLS) return "ENOTLS";
    if (err >= RW_ECERT && err < RW_ECERT + RW_ECERT_COUNT) return "ECERT";
    if (err >= RW_ETLS && err < RW_ETLS + RW_ETLS_COUNT) return "ETLS";
    return NULL;
}

const char *rw_tls_error_message(int64_t err) {
    if (err == RW_ENOTLS) return "OpenSSL 3 (" LIBSSL ") was not found";
    if (!rw_tls_error_name(err)) return NULL;
    const char *why = NULL;
    if (err < RW_ETLS) {
        if (atomic_load(&g_loaded)) why = ossl.X509_verify_cert_error_string((long)(err - RW_ECERT));
        return why ? why : "the certificate is not valid";
    }
    if (err > RW_ETLS && atomic_load(&g_loaded))
        why = ossl.ERR_reason_error_string(((unsigned long)LIB_SSL << 23) | (unsigned long)(err - RW_ETLS));
    return why ? why : "TLS failed";
}
