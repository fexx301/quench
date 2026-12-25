/* Compares quench/libc.c with the system's own C library on random inputs. Built and run by tests/test_extract.py. */
#include <ctype.h>
#include <errno.h>
#include <float.h>
#include <math.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#undef errno
#undef stdout
#undef stderr
#undef putc
#include "names.h" /* #define strlen our_strlen, for every name in libc.c */
#include "../../quench/libc.c"
#include "unnames.h"
#include <errno.h>
#undef errno
#ifdef __APPLE__
#define system_errno (*__error())
#else
#define system_errno (*__errno_location())
#endif

static uint64_t state = 88172645463325252ull;
static uint32_t rnd(uint32_t n) { state ^= state << 13; state ^= state >> 7; state ^= state << 17; return (uint32_t)(state >> 20) % n; }
static void text(char *s, int most, const char *from) { int n = (int)rnd((uint32_t)most + 1), k = (int)strlen(from); for (int i = 0; i < n; i++) s[i] = from[rnd((uint32_t)k)]; s[n] = 0; }
static int sign(int x) { return (x > 0) - (x < 0); }
static int compare(const void *a, const void *b) { int x = *(const int *)a, y = *(const int *)b; return (x > y) - (x < y); }
static long checks;
#define SAME(what, a, b, about) do { checks++; if ((a) != (b)) { fprintf(__stderrp_, "%s differs on %s\n", what, about); return 1; } } while (0)
#ifdef __APPLE__
#define __stderrp_ __stderrp
#else
extern FILE *stderr;
#define __stderrp_ stderr
#endif

static int number(const char *s) {
    char *e, *f;
    our_errno = 0; system_errno = 0;
    double x = our_strtod(s, &e), y = strtod(s, &f);
    uint64_t u, v;
    memcpy(&u, &x, 8); memcpy(&v, &y, 8);
    SAME("strtod's value", x != x ? 1 : u, y != y ? 1 : v, s);
    SAME("strtod's end", e - s, f - s, s);
    return 0;
}

int main(void) {
    char a[1400], b[256], c[256], d[256], about[600];
    for (int i = -1; i < 256; i++) {
        snprintf(about, sizeof about, "%d", i);
#define KIND(f) SAME(#f, !our_##f(i), !f(i), about)
        KIND(isdigit); KIND(isalpha); KIND(isupper); KIND(islower); KIND(isalnum); KIND(isspace); KIND(isblank); KIND(isxdigit); KIND(isprint); KIND(isgraph); KIND(iscntrl); KIND(ispunct);
        SAME("tolower", our_tolower(i), tolower(i), about); SAME("toupper", our_toupper(i), toupper(i), about);
    }
    for (int i = 0; i < 200000; i++) {
        const char *from = (const char *[]){"ab", "aAbB .", "abc,;: \t\n", "0123456789", "\x7f\x80\xff" "a"}[rnd(5)];
        text(a, 12, from); text(b, rnd(2) ? 3 : 12, from);
        size_t n = rnd(14);
        int ch = rnd(4) ? from[rnd((uint32_t)strlen(from))] : (int)rnd(256);
        snprintf(about, sizeof about, "\"%s\" \"%s\" %zu %d", a, b, n, ch);
        SAME("strlen", our_strlen(a), strlen(a), about); SAME("strcmp", sign(our_strcmp(a, b)), sign(strcmp(a, b)), about);
        SAME("strncmp", sign(our_strncmp(a, b, n)), sign(strncmp(a, b, n)), about); SAME("strcasecmp", sign(our_strcasecmp(a, b)), sign(strcasecmp(a, b)), about);
        SAME("strncasecmp", sign(our_strncasecmp(a, b, n)), sign(strncasecmp(a, b, n)), about);
        SAME("strchr", our_strchr(a, ch), strchr(a, ch), about); SAME("strrchr", our_strrchr(a, ch), strrchr(a, ch), about); SAME("strstr", our_strstr(a, b), strstr(a, b), about);
        SAME("strspn", our_strspn(a, b), strspn(a, b), about); SAME("strcspn", our_strcspn(a, b), strcspn(a, b), about); SAME("strpbrk", our_strpbrk(a, b), strpbrk(a, b), about);
        SAME("memchr", our_memchr(a, ch, strlen(a)), memchr(a, ch, strlen(a)), about);
        memset(c, 7, 64); memset(d, 7, 64); our_strcpy(c, a); strcpy(d, a); SAME("strcpy", memcmp(c, d, 64), 0, about);
        our_strcat(c, b); strcat(d, b); SAME("strcat", memcmp(c, d, 64), 0, about);
        our_strncat(c, b, n); strncat(d, b, n); SAME("strncat", memcmp(c, d, 64), 0, about);
        memset(c, 7, 64); memset(d, 7, 64); our_strncpy(c, a, n); strncpy(d, a, n); SAME("strncpy", memcmp(c, d, 64), 0, about);
        /* numbers */
        text(b, 22, (const char *[]){"0123456789", "01234567", "0123456789abcdefxX", "09", "zZ19"}[rnd(5)]);
        snprintf(a, sizeof a, "%s%s%s%s", (const char *[]){"", " ", "\t\n "}[rnd(3)], (const char *[]){"", "-", "+"}[rnd(3)], (const char *[]){"", "0", "0x", "00"}[rnd(4)], b);
        int base = (int[]){0, 10, 16, 8, 2, 36, 7}[rnd(7)];
        snprintf(about, sizeof about, "\"%s\" base %d", a, base);
        char *e, *f;
#define PARSE(name) our_errno = 0; system_errno = 0; SAME(#name, our_##name(a, &e, base), name(a, &f, base), about); SAME(#name "'s end", e - a, f - a, about); SAME(#name "'s range", our_errno != 0, system_errno == 34, about)
        PARSE(strtol); PARSE(strtoul); PARSE(strtoll); PARSE(strtoull);
        if (strlen(b) < 9) { SAME("atoi", our_atoi(a), atoi(a), about); SAME("atol", our_atol(a), atol(a), about); }
        /* printf */
        const char *flags[] = {"", "-", "0", "+", " ", "#", "-+", "0+", "#0"}, *widths[] = {"", "1", "5", "12"}, *most[] = {"", ".0", ".1", ".7"}, *kinds[] = {"d", "i", "u", "x", "X", "o", "hd", "hhu", "hhx", "ld", "lu", "lx", "lld", "llu", "llx", "zu"};
        const char *kind = kinds[rnd(16)];
        uint64_t v = rnd(3) ? rnd(300) : ((uint64_t)rnd(1u << 31) << 33 | rnd(1u << 31));
        if (rnd(4) == 0) v = 0 - v;
        const char *flag = flags[rnd(9)];
        if (strchr("ux", kind[strlen(kind) - 1]) || strchr("Xo", kind[strlen(kind) - 1])) { if (strchr(flag, '+') || strchr(flag, ' ')) flag = ""; } 
        if (strchr("diu", kind[strlen(kind) - 1]) && strchr(flag, '#')) flag = "";
        snprintf(b, sizeof b, "[%%%s%s%s%s] %%5s|%%-4s|%%.2s|%%c|%%%%|%%*d", flag, widths[rnd(4)], most[rnd(4)], kind);
        size_t room = rnd(3) ? sizeof c : rnd(20);
        memset(c, 7, 64); memset(d, 7, 64);
        int x = kind[0] == 'l' || kind[0] == 'z' ? our_snprintf(c, room, b, v, "ab", "cd", "xyz", 'q', -6, 42) : our_snprintf(c, room, b, (int)v, "ab", "cd", "xyz", 'q', -6, 42);
        int y = kind[0] == 'l' || kind[0] == 'z' ? snprintf(d, room, b, v, "ab", "cd", "xyz", 'q', -6, 42) : snprintf(d, room, b, (int)v, "ab", "cd", "xyz", 'q', -6, 42);
        snprintf(about, sizeof about, "%s with %llx: \"%.80s\" against \"%.80s\"", b, (unsigned long long)v, room ? c : "", room ? d : "");
        SAME("snprintf's length", x, y, about); SAME("snprintf", memcmp(c, d, 64), 0, about);
    }
    for (int i = 0; i < 60000; i++) {
        double x;
        uint64_t u = (uint64_t)rnd(1u << 31) << 33 ^ (uint64_t)rnd(1u << 31) << 11 ^ rnd(1u << 31);
        memcpy(&x, &u, 8);
        if (i % 3 == 0) { text(a, 25, "0123456789"); snprintf(b, sizeof b, "%s%s.%se%d", rnd(2) ? "-" : "", a, rnd(2) ? "5" : "", (int)rnd(700) - 350); if (number(b)) return 1; }
        else if (i % 3 == 1) { snprintf(b, sizeof b, "%.*e", (int)rnd(25), x); if (number(b)) return 1; }
        else if (i % 6 == 2) { /* exactly halfway between two doubles, just above and just below */
            unsigned long long odd = ((1ull << 52 | (uint64_t)rnd(1u << 31) << 20 | rnd(1u << 20)) << 1) + 1;
            int down = (int)rnd(5), up = (int)rnd(10);
            const char *tail = (const char *[]){"", ".0", ".00000000000000000000000000000000000000001"}[rnd(3)];
            if (rnd(2)) snprintf(a, sizeof a, "%llu%s", odd << up, tail);
            else { for (int k = 0; k < down; k++) odd *= 5; snprintf(a, sizeof a, "%llu%se-%d", odd - (rnd(3) == 0), tail, down); }
            if (number(a)) return 1;
        } else { text(a, 14, "0123456789.eE+- infaty"); if (number(a)) return 1; }
    }
    const char *known[] = {"", ".", "-", "1", "0", "-0", ".5", "5.", "1e", "1e+", "1e5", "inf", "-Infinity", "infinit", "nan", "NANx", "4.9e-324", "2.4703282292062327e-324", "2.4703282292062328e-324", "2.2250738585072011e-308", "2.2250738585072014e-308", "1.7976931348623157e308", "1.7976931348623159e308", "9007199254740993", "9007199254740992.5", "1e23", "8.5e22", "1e-400", "1e400", "0e999999", "123456789012345678901234567890e-20"};
    for (size_t i = 0; i < sizeof known / sizeof *known; i++) if (number(known[i])) return 1;
    for (int i = 0; i < 5000; i++) {
        int m[40], k[40], n = (int)rnd(40), key = (int)rnd(50);
        for (int j = 0; j < n; j++) m[j] = k[j] = (int)rnd(50);
        our_qsort(m, (size_t)n, 4, compare); qsort(k, (size_t)n, 4, compare);
        SAME("qsort", memcmp(m, k, (size_t)n * 4), 0, "an array");
        SAME("bsearch", !our_bsearch(&key, m, (size_t)n, 4, compare), !bsearch(&key, k, (size_t)n, 4, compare), "an array");
    }
    printf("%ld checks\n", checks);
    return 0;
}
