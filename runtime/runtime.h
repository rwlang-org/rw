#ifndef RW_RUNTIME_H
#define RW_RUNTIME_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct {
    int64_t len;
    const char *ptr;
} rw_str;

typedef struct rw_future rw_future_t;

/* print */
void rw_print_i64(int64_t v);
void rw_print_u64(int64_t v);   /* the bits of a u64 (spec 80) */
void rw_print_f64(double v);
void rw_print_bool(int8_t v);
void rw_print_str(rw_str s);

/* assertion failure: print message to stderr and exit(1) */
void rw_panic(rw_str msg);
void rw_panic_at(rw_str msg, rw_str where);   /* panic(msg) (spec 95) */

/* assert_eq failures (spec 68): print both values and exit(1). */
void rw_assert_eq_fail_i64 (int64_t a, int64_t b, rw_str where);
void rw_assert_eq_fail_u64 (int64_t a, int64_t b, rw_str where);
void rw_assert_eq_fail_f64 (double a, double b, rw_str where);
void rw_assert_eq_fail_bool(int8_t a, int8_t b, rw_str where);
void rw_assert_eq_fail_str (rw_str a, rw_str b, rw_str where);
void rw_assert_eq_fail_repr(rw_str a, rw_str b, rw_str where);  /* str() of compound values */

/* Structural == and str() (spec 88). A frame lives on the stack of the
 * generated function that is visiting the values a and b. */
typedef struct rw_visit {
    const struct rw_visit *outer;
    const void            *a, *b;
} rw_visit;
int8_t rw_visiting(const rw_visit *v, const void *a, const void *b);

/* String builder: amortized O(1) per appended byte. */
typedef struct rw_sb rw_sb;
rw_sb *rw_sb_new       (void);
void   rw_sb_add       (rw_sb *sb, rw_str s);
void   rw_sb_add_quoted(rw_sb *sb, rw_str s);   /* as a literal: "a\n" */
rw_str rw_sb_str       (const rw_sb *sb);

/* Bytes (spec 94): one byte, and the text b"...". */
uint8_t rw_bytes_at  (rw_str b, int64_t i);
rw_str  rw_bytes_repr(rw_str b);

/* Format specs in f-strings (spec 92). `base` is 2, 8, 16, or -16 for upper
 * case; `type` is 'f' or 'e'. rw_fmt_pad adds a '+' to a number without a
 * sign, then pads to `width` characters: with zeros after the sign, or with
 * `fill` on the side given by `align` ('<', '>', '^'). */
rw_str rw_fmt_radix(int64_t v, int8_t is_signed, int64_t base);
rw_str rw_fmt_float(double v, int8_t type, int64_t precision);
rw_str rw_fmt_pad  (rw_str s, int64_t width, int8_t align, rw_str fill, int8_t plus, int8_t zero);

/* string helper */
rw_str rw_str_from_cstr(const char *cstr, int64_t len);  /* wraps, no copy */
rw_str rw_str_copy_cstr(const char *cstr);              /* heap copy */

/* string ops */
int64_t rw_str_len   (rw_str s);
int8_t  rw_str_eq    (rw_str a, rw_str b);
rw_str  rw_str_concat(rw_str a, rw_str b);

/* string search / conversion (spec 18). Indices are byte offsets. */
int64_t rw_str_find       (rw_str s, rw_str sub);
rw_str  rw_str_slice      (rw_str s, int64_t start, int64_t end);
int8_t  rw_str_starts_with(rw_str s, rw_str prefix);
rw_str  rw_str_from_int   (int64_t n);
rw_str  rw_str_from_u64   (int64_t n);

/* C interop (spec 81). */
char   *rw_cstr          (rw_str s);
rw_str  rw_str_from_cptr (const char *p);
rw_str  rw_bytes_from_ptr(const char *p, int64_t n);

/* Conversions and ordering (spec 26). */
rw_str  rw_str_from_float(double v);       /* shortest round-trip text */
int64_t rw_str_cmp       (rw_str a, rw_str b);  /* <0, 0, >0 by bytes */

/* List[int] type and ops.
 *
 * The struct is 3 words (24 bytes) which puts it past arm64's
 * "return in registers" threshold and triggers sret on most ABIs.
 * To keep llvmlite-emitted IR compatible with the C ABI without
 * having to tag every declare with sret, we expose all helpers as
 * pointer-out functions: the caller allocates a stack slot and
 * passes its address as the first argument. Per-value reads
 * (len/at) still return their results by value (i64). */
typedef struct {
    int64_t  len;
    int64_t  cap;
    int64_t *data;
} rw_list_int;

/* Option[int] type. Two-word fat struct: tag (0=None, 1=Some) +
 * payload (int value when Some). 16 bytes — fits in two registers,
 * so value-return ABI is safe (no pointer-out needed for the type
 * itself). The list_at_opt helper still uses pointer-out for the
 * output to match the List helpers' calling convention. */
typedef struct {
    int64_t tag;       /* 0 = None, 1 = Some */
    int64_t payload;
} rw_option_int;

void    rw_list_int_new (rw_list_int *out);
void    rw_list_int_push(rw_list_int *out, const rw_list_int *l, int64_t v);
int64_t rw_list_int_at  (const rw_list_int *l, int64_t i);
int64_t rw_list_int_len (const rw_list_int *l);

/* Parse a decimal int ("-"? digit+); None on any other input or overflow. */
void rw_str_to_int(rw_option_int *out, rw_str s);

/* List[T] for element types other than int (spec 22). Same three-word
 * layout as rw_list_int, with elements of `elem_size` bytes. Immutable:
 * push returns a new list (copy-on-push), like rw_list_int_push. */
typedef struct {
    int64_t len;
    int64_t cap;
    char   *data;
} rw_list;

void    rw_list_new (rw_list *out);
void    rw_list_push(rw_list *out, const rw_list *l, const void *elem, int64_t elem_size);
/* Append in place, for a list no one else has seen yet (spec 102).
 * `atomic`: the elements hold no pointers. */
void    rw_list_append(rw_list *l, const void *elem, int64_t elem_size, int8_t atomic);
void    rw_list_at  (void *elem_out, const rw_list *l, int64_t i, int64_t elem_size);

/* String builtins (spec 28). ASCII only; indices are bytes. */
void    rw_str_split    (rw_list *out, rw_str s, rw_str sep);
rw_str  rw_str_join     (const rw_list *parts, rw_str sep);
rw_str  rw_str_strip    (rw_str s);
rw_str  rw_str_lstrip   (rw_str s);   /* spec 55 */
rw_str  rw_str_rstrip   (rw_str s);
int64_t rw_str_rfind    (rw_str s, rw_str sub);
rw_str  rw_str_replace  (rw_str s, rw_str old, rw_str new_);
rw_str  rw_str_lower    (rw_str s);
rw_str  rw_str_upper    (rw_str s);
int8_t  rw_str_contains (rw_str s, rw_str sub);
int8_t  rw_str_ends_with(rw_str s, rw_str suffix);

/* Indexing and slicing (spec 29). A missing slice bound is RW_SLICE_NONE;
 * negative indices and bounds count from the end; slice bounds are
 * clamped to [0, len], an out-of-range index aborts. */
#define RW_SLICE_NONE INT64_MIN
rw_str rw_str_index   (rw_str s, int64_t i);
rw_str rw_str_slice_py(rw_str s, int64_t start, int64_t stop);
void   rw_list_slice  (rw_list *out, const rw_list *l, int64_t start, int64_t stop, int64_t elem_size);

/* Dict[K, V] (spec 31): an insertion-ordered hash table. key_kind 0 = int
 * (int64_t keys), 1 = string (rw_str keys). Keys and values are passed by
 * pointer; values are val_size bytes. */
typedef struct rw_dict rw_dict;
rw_dict *rw_dict_new   (int64_t key_kind, int64_t val_size);
/* Any other key type (spec 90): key_size bytes, with the hash and equality
 * the compiler generated for it. */
typedef uint64_t (*rw_key_hash)(const void *key);
typedef int8_t   (*rw_key_eq)  (const void *a, const void *b);
rw_dict *rw_dict_new_keyed(int64_t key_size, rw_key_hash hash, rw_key_eq eq, int64_t val_size);
uint64_t rw_hash_int   (uint64_t h, int64_t v);   /* h extended with v */
uint64_t rw_hash_str   (uint64_t h, rw_str s);
void     rw_dict_missing(rw_str key);             /* report a missing key and abort */
void     rw_dict_set   (rw_dict *d, const void *key, const void *val);
int8_t   rw_dict_get   (rw_dict *d, const void *key, void *val_out);
void     rw_dict_at    (rw_dict *d, const void *key, void *val_out);
int8_t   rw_dict_has   (rw_dict *d, const void *key);
int8_t   rw_dict_remove(rw_dict *d, const void *key);
int64_t  rw_dict_len   (rw_dict *d);
void     rw_dict_keys  (rw_list *out, rw_dict *d);
void     rw_dict_values(rw_list *out, rw_dict *d);

/* OS API (spec 40). */
typedef struct {
    int64_t tag;    /* 0 = None, 1 = Some */
    rw_str  value;
} rw_option_str;
void    rw_set_args (int32_t argc, char **argv);   /* called by the C main */
void    rw_os_args  (rw_list *out);                /* List[string] */
void    rw_os_getenv(rw_option_str *out, rw_str name);
int8_t  rw_os_setenv(rw_str name, rw_str value);
void    rw_os_exit  (int64_t code);
rw_str  rw_os_getcwd(void);
int8_t  rw_os_chdir (rw_str path);

/* Random numbers (spec 43). */
int64_t rw_rand_int  (int64_t lo, int64_t hi);   /* uniform in [lo, hi] */
double  rw_rand_float(void);                     /* uniform in [0, 1) */
void    rw_rand_seed (int64_t seed);
rw_str  rw_rand_bytes(int64_t n);                /* OS CSPRNG */

/* List[int]: range-checked accessor returning Option[int]. */
/* Option[float]: {tag, payload} like rw_option_int (spec 30). */
typedef struct {
    int64_t tag;
    double  payload;
} rw_option_float;

/* Bytes and code points (spec 58). */
int64_t rw_byte_at     (rw_str s, int64_t i);           /* 0..255, or -1 */
rw_str  rw_chr         (int64_t cp);                    /* UTF-8 encoding */
rw_str  rw_str_from_byte(int64_t b);                    /* one raw byte (spec 62) */
void    rw_str_to_float(rw_option_float *out, rw_str s);

void rw_list_int_at_opt(rw_option_int *out, const rw_list_int *l, int64_t i);

/* TCP API (runtime/net/tcp.c). */
int64_t rw_tcp_listen(int64_t port);
int64_t rw_tcp_accept(int64_t listen_fd);

/* Generic fd I/O (runtime/io.c): works on sockets, files, pipes. */
void    rw_read     (rw_str *out, int64_t fd, int64_t max);
int64_t rw_write    (int64_t fd, rw_str b);
int64_t rw_close    (int64_t fd);
int64_t rw_write_all(int64_t fd, rw_str b);   /* spec 52 */
int64_t rw_file_open(rw_str path, rw_str mode);

/* I/O error reporting (spec 51). Every I/O builtin records 0 on success
 * and an errno value on failure; RW_ENOHOST means name resolution failed. */
#define RW_ENOHOST 10001
/* TLS (spec 127): OpenSSL is missing, the certificate of the peer is not good
 * (plus the X.509 result), or anything else (plus the reason of OpenSSL). */
#define RW_ENOTLS  10002
#define RW_ECERT   10100
#define RW_ECERT_COUNT 400
#define RW_ETLS    20000
#define RW_ETLS_COUNT  10000

/* errno for code that can park. A fiber may resume on another thread, and
 * glibc declares __errno_location const, so the compiler may reuse the
 * errno address computed before a park. rw_errno_ptr lives in another
 * translation unit and is not const, so every use re-reads it. */
int *rw_errno_ptr(void);
#define rw_errno (*rw_errno_ptr())
void    rw_set_last_error(int err);
int64_t rw_last_error    (void);
void    rw_set_last_error_i64(int64_t err);
rw_str  rw_error_name    (int64_t err);
rw_str  rw_error_message (int64_t err);

/* Address-based entry points (runtime/net/addr.c, spec 50). */
int64_t rw_dial      (rw_str addr);
int64_t rw_listen    (rw_str addr);
int64_t rw_accept    (int64_t listen_fd);
int64_t rw_open      (rw_str addr, rw_str mode);
rw_str  rw_local_addr(int64_t fd);
rw_str  rw_peer_addr (int64_t fd);

/* Datagrams (spec 69): one recv_from result. */
typedef struct {
    rw_str data;
    rw_str addr;   /* "udp://host:port" of the sender, "" on error */
} rw_datagram;
void    rw_recv_from(rw_datagram *out, int64_t fd, int64_t max);
int64_t rw_send_to  (int64_t fd, rw_str data, rw_str addr);

/* Timeouts (spec 53). */
int64_t rw_dial_timeout     (rw_str addr, int64_t ms);
void    rw_set_read_timeout (int64_t fd, int64_t ms);
void    rw_set_write_timeout(int64_t fd, int64_t ms);

/* Socket operations (spec 56): 0 on success, -1 with last_error. */
int64_t rw_sock_shutdown(int64_t fd, rw_str how);   /* "read" / "write" / "both" */
int64_t rw_set_nodelay  (int64_t fd, int8_t on);
int64_t rw_set_keepalive(int64_t fd, int8_t on);
int64_t rw_set_backlog  (int64_t fd, int64_t n);

/* Filesystem (spec 59): -1 / "" / empty on error, with last_error. */
rw_str  rw_fs_kind    (rw_str path);    /* "file" / "dir" / "other" / "" */
int64_t rw_fs_size    (rw_str path);
int64_t rw_fs_mtime_ms(rw_str path);
void    rw_fs_read_dir(rw_list *out, rw_str path);   /* sorted names */
int64_t rw_fs_rename  (rw_str from, rw_str to);
int64_t rw_fs_remove  (rw_str path);    /* file or empty directory */
int64_t rw_fs_mkdir   (rw_str path);

/* Child processes (spec 61). */
void    rw_proc_start(rw_list_int *out, const rw_list *argv);  /* [pid, in, out, err] */
int64_t rw_proc_wait (int64_t pid);
int64_t rw_proc_kill (int64_t pid, rw_str sig);

/* Signals (spec 57): wait for one of the named signals ("SIGTERM", ...). */
rw_str  rw_signal_wait(const rw_list *names);

/* spawn (one per return type) */
rw_future_t *rw_spawn_i64 (int64_t (*fn)(void *), void *args);
rw_future_t *rw_spawn_f64 (double  (*fn)(void *), void *args);
rw_future_t *rw_spawn_bool(int8_t  (*fn)(void *), void *args);
rw_future_t *rw_spawn_str (rw_str  (*fn)(void *), void *args);
rw_future_t *rw_spawn_void(void    (*fn)(void *), void *args);

/* await (one per return type) */
int64_t rw_await_i64 (rw_future_t *f);
double  rw_await_f64 (rw_future_t *f);
int8_t  rw_await_bool(rw_future_t *f);
rw_str  rw_await_str (rw_future_t *f);
/* await_any (spec 45): index of the first finished Future in a
 * List[Future[T]] (elements are rw_future_t*); polls every millisecond. */
int64_t rw_await_any(const rw_list *futures);
/* Drop a Future without awaiting it; the fiber is freed when it finishes. */
void    rw_detach    (rw_future_t *f);

/* Cooperative cancellation and timed waits (spec 82). */
void    rw_cancel      (rw_future_t *f);
int8_t  rw_cancelled   (void);
int8_t  rw_is_done     (rw_future_t *f);
int8_t  rw_wait_timeout(rw_future_t *f, int64_t ms);
void    rw_await_void(rw_future_t *f);

/* process lifecycle (rwc inserts calls in @main) */
void rw_init(void);

/* abort() after a mistake of the program, such as an index out of range. */
_Noreturn void rw_abort(void);
void rw_shutdown(void);

#ifdef __cplusplus
}
#endif

#endif /* RW_RUNTIME_H */
