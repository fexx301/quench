/* The parts of the C library that a job may call, written out so that a job compiles alone and means the same everywhere.
   quench/extract.py copies the blocks a function needs, and nothing else. tests/test_extract.py compares them with the
   system's own library. memcpy, memmove, memset, memcmp and strnlen come from c_adapter.py. */
#include <stddef.h>
#include <stdint.h>
#include <string.h>

size_t strlen(const char *s) { size_t n = 0; while (s[n]) n++; return n; }

int strcmp(const char *a, const char *b) { while (*a && *a == *b) { a++; b++; } return (unsigned char)*a - (unsigned char)*b; }

int strncmp(const char *a, const char *b, size_t n) {
    for (; n; n--, a++, b++) { if (*a != *b) return (unsigned char)*a - (unsigned char)*b; if (!*a) break; }
    return 0;
}

int isdigit(int c) { return (unsigned)c - '0' < 10; }

int isalpha(int c) { return ((unsigned)c | 32) - 'a' < 26; }

int isupper(int c) { return (unsigned)c - 'A' < 26; }

int islower(int c) { return (unsigned)c - 'a' < 26; }

int isalnum(int c) { return ((unsigned)c | 32) - 'a' < 26 || (unsigned)c - '0' < 10; }

int isspace(int c) { return c == ' ' || (unsigned)c - '\t' < 5; }

int isblank(int c) { return c == ' ' || c == '\t'; }

int isxdigit(int c) { return (unsigned)c - '0' < 10 || ((unsigned)c | 32) - 'a' < 6; }

int isprint(int c) { return (unsigned)c - 0x20 < 0x5f; }

int isgraph(int c) { return (unsigned)c - 0x21 < 0x5e; }

int iscntrl(int c) { return (unsigned)c < 0x20 || c == 0x7f; }

int ispunct(int c) { return (unsigned)c - 0x21 < 0x5e && !(((unsigned)c | 32) - 'a' < 26 || (unsigned)c - '0' < 10); }

int tolower(int c) { return (unsigned)c - 'A' < 26 ? c | 32 : c; }

int toupper(int c) { return (unsigned)c - 'a' < 26 ? c & 0x5f : c; }

int strcasecmp(const char *a, const char *b) {
    while (*a && tolower((unsigned char)*a) == tolower((unsigned char)*b)) { a++; b++; }
    return tolower((unsigned char)*a) - tolower((unsigned char)*b);
}

int strncasecmp(const char *a, const char *b, size_t n) {
    for (; n; n--, a++, b++) {
        int x = tolower((unsigned char)*a), y = tolower((unsigned char)*b);
        if (x != y) return x - y;
        if (!x) break;
    }
    return 0;
}

char *strchr(const char *s, int c) { for (;; s++) { if (*s == (char)c) return (char *)s; if (!*s) return 0; } }

char *strrchr(const char *s, int c) { const char *r = 0; do if (*s == (char)c) r = s; while (*s++); return (char *)r; }

char *strstr(const char *h, const char *n) {
    for (;; h++) { size_t i = 0; while (n[i] && h[i] == n[i]) i++; if (!n[i]) return (char *)h; if (!*h) return 0; }
}

size_t strspn(const char *s, const char *a) { size_t n = 0; while (s[n] && strchr(a, s[n])) n++; return n; }

size_t strcspn(const char *s, const char *a) { size_t n = 0; while (s[n] && !strchr(a, s[n])) n++; return n; }

char *strpbrk(const char *s, const char *a) { s += strcspn(s, a); return *s ? (char *)s : 0; }

void *memchr(const void *s, int c, size_t n) {
    for (const unsigned char *p = s; n; n--, p++) if (*p == (unsigned char)c) return (void *)p;
    return 0;
}

char *strcpy(char *d, const char *s) { char *r = d; while ((*d++ = *s++)) ; return r; }

char *strncpy(char *d, const char *s, size_t n) {
    size_t i = 0;
    for (; i < n && s[i]; i++) d[i] = s[i];
    for (; i < n; i++) d[i] = 0;
    return d;
}

char *strcat(char *d, const char *s) { strcpy(d + strlen(d), s); return d; }

char *strncat(char *d, const char *s, size_t n) { char *e = d + strlen(d); while (n-- && *s) *e++ = *s++; *e = 0; return d; }

int abs(int a) { return a > 0 ? a : -a; }

long labs(long a) { return a > 0 ? a : -a; }

int atoi(const char *s) {
    int n = 0, minus = 0;
    while (isspace((unsigned char)*s)) s++;
    if (*s == '-' || *s == '+') minus = *s++ == '-';
    while (isdigit((unsigned char)*s)) n = 10 * n - (*s++ - '0');
    return minus ? n : -n;
}

int errno;

/* strtol and its family. `most` is the largest value; a signed number may go one further below zero. */
static unsigned long long q_number(const char *s, char **end, int base, unsigned long long most, int is_signed) {
    const char *p = s;
    unsigned long long n = 0;
    int minus = 0, digits = 0, over = 0;
    while (*p == ' ' || (unsigned)*p - '\t' < 5) p++;
    if (*p == '+' || *p == '-') minus = *p++ == '-';
    if (base < 0 || base == 1 || base > 36) { errno = 28; if (end) *end = (char *)s; return 0; }
    if ((base == 0 || base == 16) && p[0] == '0' && (p[1] | 32) == 'x' && ((unsigned)p[2] - '0' < 10 || ((unsigned)p[2] | 32) - 'a' < 6)) { p += 2; base = 16; }
    else if (base == 0) base = *p == '0' ? 8 : 10;
    if (is_signed && minus) most++;
    for (;; p++) {
        unsigned d = (unsigned)*p - '0' < 10 ? (unsigned)*p - '0' : ((unsigned)*p | 32) - 'a' < 26 ? ((unsigned)*p | 32) - 'a' + 10 : 99;
        if (d >= (unsigned)base) break;
        digits = 1;
        if (over || n > (most - d) / (unsigned)base) over = 1; else n = n * (unsigned)base + d;
    }
    if (end) *end = (char *)(digits ? p : s);
    if (over) { errno = 68; n = most; if (!is_signed) return n; }
    return minus ? 0 - n : n;
}
long strtol(const char *s, char **end, int base) { return (long)q_number(s, end, base, __LONG_MAX__, 1); }
unsigned long strtoul(const char *s, char **end, int base) { return (unsigned long)q_number(s, end, base, __LONG_MAX__ * 2UL + 1, 0); }
long long strtoll(const char *s, char **end, int base) { return (long long)q_number(s, end, base, __LONG_LONG_MAX__, 1); }
unsigned long long strtoull(const char *s, char **end, int base) { return q_number(s, end, base, __LONG_LONG_MAX__ * 2ULL + 1, 0); }

long atol(const char *s) { return strtol(s, 0, 10); }

/* Rounded correctly: the text is an exact fraction a/b of two large integers, and long division gives its first 53 bits. Digits
   after the 800th only say that the number is a little larger. Hexadecimal floats are outside the comparison. */
enum { Q_WORDS = 160 };
static void q_scale(uint32_t *x, uint32_t by, uint32_t add) {
    uint64_t c = add;
    for (int i = 0; i < Q_WORDS; i++) { c += (uint64_t)x[i] * by; x[i] = (uint32_t)c; c >>= 32; }
}
static int q_bits(const uint32_t *x) { for (int i = Q_WORDS - 1; i >= 0; i--) if (x[i]) return 32 * i + 32 - __builtin_clz(x[i]); return 0; }
static int q_take(uint32_t *a, const uint32_t *b) {
    int i = Q_WORDS - 1;
    while (i > 0 && a[i] == b[i]) i--;
    if (a[i] < b[i]) return 0;
    int64_t c = 0;
    for (i = 0; i < Q_WORDS; i++) { c += (int64_t)a[i] - b[i]; a[i] = (uint32_t)c; c >>= 32; }
    return 1;
}
double strtod(const char *s, char **end) {
    const char *p = s, *word = "infinity";
    uint32_t a[Q_WORDS] = {0}, b[Q_WORDS] = {1};
    int minus = 0, any = 0, kept = 0, point = 0, dot = 0;
    while (*p == ' ' || (unsigned)*p - '\t' < 5) p++;
    if (*p == '+' || *p == '-') minus = *p++ == '-';
    double sign = minus ? -1 : 1;
    if ((*p | 32) == 'i' || (*p | 32) == 'n') {
        int n = 0;
        if ((*p | 32) == 'n') word = "nan";
        while (word[n] && (p[n] | 32) == word[n]) n++;
        if (n > 3 && word[n]) n = 3;
        if (end) *end = (char *)(n < 3 ? s : p + n);
        return n < 3 ? 0 : *word == 'i' ? sign * __builtin_inf() : __builtin_nan("");
    }
    if (p[0] == '0' && (p[1] | 32) == 'x') __builtin_trap();
    for (;; p++) {
        if (*p == '.' && !dot) { dot = 1; continue; }
        if ((unsigned)*p - '0' > 9) break;
        any = 1;
        if (kept < 800) { q_scale(a, 10, (uint32_t)(*p - '0')); kept += kept || *p != '0'; point -= dot; }
        else { a[0] |= *p != '0'; point += !dot; }
    }
    if (!any) { if (end) *end = (char *)s; return 0; }
    if ((*p | 32) == 'e') {
        const char *q = p + 1;
        int e = 0, down = 0;
        if (*q == '+' || *q == '-') down = *q++ == '-';
        if ((unsigned)*q - '0' < 10) {
            for (; (unsigned)*q - '0' < 10; q++) if (e < 100000) e = 10 * e + (*q - '0');
            point += down ? -e : e;
            p = q;
        }
    }
    if (end) *end = (char *)p;
    if (!kept || point + kept < -330) return sign * 0.0;
    if (point + kept > 310) { errno = 68; return sign * __builtin_inf(); }
    for (int i = 0; i < point; i++) q_scale(a, 10, 0);
    for (int i = 0; i > point; i--) q_scale(b, 10, 0);
    int e = q_bits(a) - q_bits(b);  /* the value is between 2^(e-1) and 2^(e+1) */
    for (int i = 0; i < e; i++) q_scale(b, 2, 0);
    for (int i = 0; i > e; i--) q_scale(a, 2, 0);
    uint64_t m = 0;
    int bits = 0, half;
    if (q_take(a, b)) m = 1; else { e--; q_scale(a, 2, 0); m = (uint64_t)q_take(a, b); }
    int want = e < -1022 ? 53 + 1022 + e : 53;
    if (want < 0) return sign * 0.0;
    if (!want) { half = 1; m = 0; }
    else {
        for (bits = 1; bits < want; bits++) { q_scale(a, 2, 0); m = 2 * m + (uint64_t)q_take(a, b); }
        q_scale(a, 2, 0);
        half = q_take(a, b);
    }
    if (half && (q_bits(a) || m & 1)) m++;
    if (e >= -1022) m += (uint64_t)(e + 1022) << 52;
    if (m >> 52 >= 2047) { errno = 68; m = (uint64_t)2047 << 52; }
    double r;
    memcpy(&r, &m, 8);
    return sign * r;
}
double atof(const char *s) { return strtod(s, 0); }

/* printf into a buffer, for integers, characters and text. Floating point, %p and %n are outside the comparison. */
static size_t q_append(char *d, size_t room, size_t w, const char *s, size_t n, int repeat) {
    for (size_t i = 0; i < n; i++, w++) if (w + 1 < room) d[w] = repeat ? *s : s[i];
    return w;
}
int vsnprintf(char *d, size_t room, const char *f, __builtin_va_list v) {
    size_t w = 0;
    for (; *f; f++) {
        if (*f != '%') { w = q_append(d, room, w, f, 1, 0); continue; }
        char digits[24], before[2];
        const char *s = digits;
        size_t n = 1, width = 0, zeros = 0, prefix = 0;
        int left = 0, zero = 0, plus = 0, blank = 0, alt = 0, size = 0, most = -1;
        for (f++;; f++) if (*f == '-') left = 1; else if (*f == '0') zero = 1; else if (*f == '+') plus = 1; else if (*f == ' ') blank = 1; else if (*f == '#') alt = 1; else break;
        if (*f == '*') { int x = __builtin_va_arg(v, int); if (x < 0) left = 1; width = x < 0 ? 0u - (unsigned)x : (unsigned)x; f++; }
        else while (*f >= '0' && *f <= '9') width = 10 * width + (size_t)(*f++ - '0');
        if (*f == '.') {
            most = 0;
            if (*++f == '*') { most = __builtin_va_arg(v, int); f++; } else while (*f >= '0' && *f <= '9') most = 10 * most + (*f++ - '0');
        }
        for (;; f++) if (*f == 'l') size++; else if (*f == 'h') size--; else if (*f == 'j') size = 2; else if (*f == 'z' || *f == 't') size = 1; else break;
        if (*f == '%') s = f;
        else if (*f == 'c') digits[0] = (char)__builtin_va_arg(v, int);
        else if (*f == 's') { s = __builtin_va_arg(v, const char *); for (n = 0; (most < 0 || n < (size_t)most) && s[n]; n++) ; }
        else {
            unsigned long long u;
            unsigned base = *f == 'o' ? 8 : *f == 'x' || *f == 'X' ? 16 : 10;
            if (*f == 'd' || *f == 'i') {
                long long x = size > 1 ? __builtin_va_arg(v, long long) : size == 1 ? __builtin_va_arg(v, long) : __builtin_va_arg(v, int);
                if (size == -1) x = (short)x; else if (size < -1) x = (signed char)x;
                u = x < 0 ? 0 - (unsigned long long)x : (unsigned long long)x;
                if (x < 0 || plus || blank) before[prefix++] = x < 0 ? '-' : plus ? '+' : ' ';
            } else if (*f == 'u' || base != 10) {
                u = size > 1 ? __builtin_va_arg(v, unsigned long long) : size == 1 ? __builtin_va_arg(v, unsigned long) : __builtin_va_arg(v, unsigned);
                if (size == -1) u = (unsigned short)u; else if (size < -1) u = (unsigned char)u;
                if (alt && base == 16 && u) { before[prefix++] = '0'; before[prefix++] = *f; }
            } else __builtin_trap();
            char *p = digits + sizeof digits;
            if (u || most) for (unsigned long long x = u; p == digits + sizeof digits || x; x /= base) *--p = (*f == 'X' ? "0123456789ABCDEF" : "0123456789abcdef")[x % base];
            s = p;
            n = (size_t)(digits + sizeof digits - p);
            if (most > 0 && (size_t)most > n) zeros = (size_t)most - n;
            if (alt && base == 8 && !zeros && (!n || *s != '0')) zeros = 1;
            if (zero && !left && most < 0 && width > prefix + zeros + n) zeros = width - prefix - n;
        }
        size_t pad = width > prefix + zeros + n ? width - prefix - zeros - n : 0;
        if (!left) w = q_append(d, room, w, " ", pad, 1);
        w = q_append(d, room, w, before, prefix, 0);
        w = q_append(d, room, w, "0", zeros, 1);
        w = q_append(d, room, w, s, n, 0);
        if (left) w = q_append(d, room, w, " ", pad, 1);
    }
    if (room) d[w < room ? w : room - 1] = 0;
    return (int)w;
}
int vsprintf(char *d, const char *f, __builtin_va_list v) { return vsnprintf(d, __INT_MAX__, f, v); }
int snprintf(char *d, size_t room, const char *f, ...) {
    __builtin_va_list v; __builtin_va_start(v, f); int n = vsnprintf(d, room, f, v); __builtin_va_end(v); return n;
}
int sprintf(char *d, const char *f, ...) {
    __builtin_va_list v; __builtin_va_start(v, f); int n = vsnprintf(d, __INT_MAX__, f, v); __builtin_va_end(v); return n;
}

/* A sort that keeps the order of equal elements, which the standard leaves open. */
void qsort(void *base, size_t n, size_t size, int (*order)(const void *, const void *)) {
    for (size_t i = 1; i < n; i++)
        for (unsigned char *b = (unsigned char *)base + i * size, *a = b - size; b > (unsigned char *)base; b = a, a = b - size) {
            if (order(a, b) <= 0) break;
            for (size_t k = 0; k < size; k++) { unsigned char t = a[k]; a[k] = b[k]; b[k] = t; }
            if (a == (unsigned char *)base) break;
        }
}

void *bsearch(const void *key, const void *base, size_t n, size_t size, int (*order)(const void *, const void *)) {
    for (const unsigned char *low = base; n; ) {
        const unsigned char *middle = low + n / 2 * size;
        int o = order(key, middle);
        if (!o) return (void *)middle;
        if (o > 0) { low = middle + size; n -= n / 2 + 1; } else n /= 2;
    }
    return 0;
}

/* Memory that is handed out once and never reused, up to 64 KiB. */
static uint8_t q_heap[65536] __attribute__((aligned(16)));
static uint32_t q_used;
void *malloc(size_t n) {
    uint32_t at = q_used + 8;
    if (n > sizeof q_heap || at + n > sizeof q_heap) return 0;
    q_used = (uint32_t)(at + n + 7) & ~7u;
    *(uint32_t *)(q_heap + at - 8) = (uint32_t)n;
    return q_heap + at;
}
void free(void *p) { (void)p; }
void *calloc(size_t a, size_t b) {
    if (b && a > sizeof q_heap / b) return 0;
    void *p = malloc(a * b);
    if (p) memset(p, 0, a * b);
    return p;
}
void *realloc(void *p, size_t n) {
    void *q = malloc(n);
    if (p && q) { uint32_t was = *(uint32_t *)((uint8_t *)p - 8); memcpy(q, p, was < n ? was : n); }
    return q;
}

/* Allocators with a context in front, the shape many projects ask their callers for, and an order for sorting. */
void *q_malloc(void *with, size_t n) { (void)with; return malloc(n); }
void *q_calloc(void *with, size_t a, size_t b) { (void)with; return calloc(a, b); }
void *q_realloc(void *with, void *p, size_t n) { (void)with; return realloc(p, n); }
void q_free(void *with, void *p) { (void)with; (void)p; }

int q_order(const void *a, const void *b) { return *(const unsigned char *)a - *(const unsigned char *)b; }

char *strdup(const char *s) { size_t n = strlen(s) + 1; char *d = malloc(n); if (d) memcpy(d, s, n); return d; }

char *strndup(const char *s, size_t n) { n = strnlen(s, n); char *d = malloc(n + 1); if (d) { memcpy(d, s, n); d[n] = 0; } return d; }

double fabs(double x) { return __builtin_fabs(x); }

double floor(double x) { return __builtin_floor(x); }

double ceil(double x) { return __builtin_ceil(x); }

double sqrt(double x) { return __builtin_sqrt(x); }

/* What the overflow check of a 64-bit multiplication calls. */
__int128 __multi3(__int128 a, __int128 b) {
    const uint64_t x = (uint64_t)a, y = (uint64_t)b, m = 0xffffffff;
    uint64_t t = (x & m) * (y & m), low = t & m;
    t = (t >> 32) + (x >> 32) * (y & m);
    uint64_t high = t >> 32;
    t = (t & m) + (x & m) * (y >> 32);
    low |= t << 32;
    high += (t >> 32) + (x >> 32) * (y >> 32) + (uint64_t)(a >> 64) * y + x * (uint64_t)(b >> 64);
    return (__int128)((unsigned __int128)high << 64 | low);
}

/* Giving up is outside the comparison, like undefined behaviour. */
_Noreturn void abort(void) { __builtin_trap(); }
_Noreturn void exit(int code) { (void)code; __builtin_trap(); }
_Noreturn void __assert_fail(const char *a, const char *b, int c, const char *d) { (void)a; (void)b; (void)c; (void)d; __builtin_trap(); }

/* What is printed or written to a file is dropped: a caller cannot see it. */
void *const stdout = 0;
void *const stderr = 0;
int printf(const char *f, ...) { (void)f; return 0; }
int vprintf(const char *f, __builtin_va_list v) { (void)f; (void)v; return 0; }
int fprintf(void *file, const char *f, ...) { (void)file; (void)f; return 0; }
int vfprintf(void *file, const char *f, __builtin_va_list v) { (void)file; (void)f; (void)v; return 0; }
int puts(const char *s) { (void)s; return 0; }
int putchar(int c) { return (unsigned char)c; }
int fputs(const char *s, void *file) { (void)s; (void)file; return 0; }
int fputc(int c, void *file) { (void)file; return (unsigned char)c; }
int putc(int c, void *file) { (void)file; return (unsigned char)c; }
int fflush(void *file) { (void)file; return 0; }
void perror(const char *s) { (void)s; }
size_t fwrite(const void *s, size_t size, size_t n, void *file) { (void)s; (void)size; (void)file; return n; }
