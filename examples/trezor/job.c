#include <stddef.h>
#include <string.h>
size_t strlen(const char *s) { size_t n = 0; while (s[n]) n++; return n; }
int strncmp(const char *a, const char *b, size_t n) {
    for (; n; n--, a++, b++) { if (*a != *b) return (unsigned char)*a - (unsigned char)*b; if (!*a) break; }
    return 0;
}
typedef signed char int8_t;
typedef unsigned char uint8_t;
typedef unsigned int uint32_t;
typedef long unsigned int size_t;
typedef unsigned long size_t;
typedef enum {
    BECH32_ENCODING_NONE,
    BECH32_ENCODING_BECH32,
    BECH32_ENCODING_BECH32M
} bech32_encoding;
static uint32_t bech32_polymod_step(uint32_t pre) {
    uint8_t b = pre >> 25;
    return ((pre & 0x1FFFFFF) << 5) ^
        (-((b >> 0) & 1) & 0x3b6a57b2UL) ^
        (-((b >> 1) & 1) & 0x26508e6dUL) ^
        (-((b >> 2) & 1) & 0x1ea119faUL) ^
        (-((b >> 3) & 1) & 0x3d4233ddUL) ^
        (-((b >> 4) & 1) & 0x2a1462b3UL);
}
static uint32_t bech32_final_constant(bech32_encoding enc) {
    if (enc == BECH32_ENCODING_BECH32) return 1;
    if (enc == BECH32_ENCODING_BECH32M) return 0x2bc830a3;
    return 0;
}
static const int8_t charset_rev[128] = {
    -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1,
    -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1,
    -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1,
    15, -1, 10, 17, 21, 20, 26, 30, 7, 5, -1, -1, -1, -1, -1, -1,
    -1, 29, -1, 24, 13, 25, 9, 8, 23, -1, 18, 22, 31, 27, 19, -1,
     1, 0, 3, 16, 11, 28, 12, 14, 6, 4, 2, -1, -1, -1, -1, -1,
    -1, 29, -1, 24, 13, 25, 9, 8, 23, -1, 18, 22, 31, 27, 19, -1,
     1, 0, 3, 16, 11, 28, 12, 14, 6, 4, 2, -1, -1, -1, -1, -1
};
bech32_encoding bech32_decode(char* hrp, uint8_t *data, size_t *data_len, const char *input) {
    uint32_t chk = 1;
    size_t i = 0;
    size_t input_len = strlen(input);
    size_t hrp_len = 0;
    int have_lower = 0, have_upper = 0;
    if (input_len < 8) {
        return BECH32_ENCODING_NONE;
    }
    *data_len = 0;
    while (*data_len < input_len && input[(input_len - 1) - *data_len] != '1') {
        ++(*data_len);
    }
    hrp_len = input_len - (1 + *data_len);
    if (1 + *data_len >= input_len || *data_len < 6 || hrp_len > 83) {
        return BECH32_ENCODING_NONE;
    }
    *(data_len) -= 6;
    for (i = 0; i < hrp_len; ++i) {
        int ch = input[i];
        if (ch < 33 || ch > 126) {
            return BECH32_ENCODING_NONE;
        }
        if (ch >= 'a' && ch <= 'z') {
            have_lower = 1;
        } else if (ch >= 'A' && ch <= 'Z') {
            have_upper = 1;
            ch = (ch - 'A') + 'a';
        }
        hrp[i] = ch;
        chk = bech32_polymod_step(chk) ^ (ch >> 5);
    }
    hrp[i] = 0;
    chk = bech32_polymod_step(chk);
    for (i = 0; i < hrp_len; ++i) {
        chk = bech32_polymod_step(chk) ^ (input[i] & 0x1f);
    }
    ++i;
    while (i < input_len) {
        int v = (input[i] & 0x80) ? -1 : charset_rev[(int)input[i]];
        if (input[i] >= 'a' && input[i] <= 'z') have_lower = 1;
        if (input[i] >= 'A' && input[i] <= 'Z') have_upper = 1;
        if (v == -1) {
            return BECH32_ENCODING_NONE;
        }
        chk = bech32_polymod_step(chk) ^ v;
        if (i + 6 < input_len) {
            data[i - (1 + hrp_len)] = v;
        }
        ++i;
    }
    if (have_lower && have_upper) {
        return BECH32_ENCODING_NONE;
    }
    if (chk == bech32_final_constant(BECH32_ENCODING_BECH32)) {
        return BECH32_ENCODING_BECH32;
    } else if (chk == bech32_final_constant(BECH32_ENCODING_BECH32M)) {
        return BECH32_ENCODING_BECH32M;
    } else {
        return BECH32_ENCODING_NONE;
    }
}
static int convert_bits(uint8_t* out, size_t* outlen, int outbits, const uint8_t* in, size_t inlen, int inbits, int pad) {
    uint32_t val = 0;
    int bits = 0;
    uint32_t maxv = (((uint32_t)1) << outbits) - 1;
    while (inlen--) {
        val = (val << inbits) | *(in++);
        bits += inbits;
        while (bits >= outbits) {
            bits -= outbits;
            out[(*outlen)++] = (val >> bits) & maxv;
        }
    }
    if (pad) {
        if (bits) {
            out[(*outlen)++] = (val << (outbits - bits)) & maxv;
        }
    } else if (((val << (outbits - bits)) & maxv) || bits >= inbits) {
        return 0;
    }
    return 1;
}
int segwit_addr_decode(int* witver, uint8_t* witdata, size_t* witdata_len, const char* hrp, const char* addr) {
    uint8_t data[84] = {0};
    char hrp_actual[84] = {0};
    size_t data_len = 0;
    if (strlen(addr) > 90) return 0;
    bech32_encoding enc = bech32_decode(hrp_actual, data, &data_len, addr);
    if (enc == BECH32_ENCODING_NONE) return 0;
    if (data_len == 0 || data_len > 65) return 0;
    if (strncmp(hrp, hrp_actual, 84) != 0) return 0;
    if (data[0] > 16) return 0;
    if (data[0] == 0 && enc != BECH32_ENCODING_BECH32) return 0;
    if (data[0] > 0 && enc != BECH32_ENCODING_BECH32M) return 0;
    *witdata_len = 0;
    if (!convert_bits(witdata, witdata_len, 8, data + 1, data_len - 1, 5, 0)) return 0;
    if (*witdata_len < 2 || *witdata_len > 40) return 0;
    if (data[0] == 0 && *witdata_len != 20 && *witdata_len != 32) return 0;
    *witver = data[0];
    return 1;
}

static const uint8_t *q_in;
static uint32_t q_left;
static uint64_t q_int(int bytes) { uint64_t v = 0; for (int i = 0; i < bytes; i++) if (q_left) { v |= (uint64_t)*q_in++ << 8 * i; q_left--; } return v; }
static uint32_t q_bytes(uint8_t *b) { uint32_t n = (uint32_t)q_int(1) % 129; if (n > q_left) n = q_left; for (uint32_t i = 0; i < n; i++) b[i] = q_in[i]; q_in += n; q_left -= n; return n; }
/* The answer: 4,000 bytes as they are, and a checksum of what does not fit. */
static uint8_t *q_out;
static uint32_t q_w, q_h = 2166136261u;
static void q_put(uint8_t b) { if (q_w < 4000) q_out[q_w++] = b; else q_h = (q_h ^ b) * 16777619u; }
static void q_num(uint64_t v, int bytes) { for (int i = 0; i < bytes; i++) q_put((uint8_t)(v >> 8 * i)); }
static __attribute__((unused)) void q_real(double v) { uint64_t u = ~0ull; if (v == v) memcpy(&u, &v, 8); q_num(u, 8); }
static __attribute__((unused)) void q_mem(const void *p, uint32_t size) { const uint8_t *b = p; while (size && !b[size - 1]) size--; q_num(size, 2); for (uint32_t i = 0; i < size; i++) q_put(b[i]); }
/* Each object once: 0 for none, its number if it was written before, or 255 in front of a new one. */
static __attribute__((unused)) int q_new(const void *p) {
    static const void *seen[250];
    static int n;
    if (!p) { q_put(0); return 0; }
    for (int i = 0; i < n; i++) if (seen[i] == p) { q_put((uint8_t)(i + 1)); return 0; }
    if (n == 250) { q_put(254); return 0; }
    seen[n++] = p;
    q_put(255);
    return 1;
}
static int q_a0[64];
static uint8_t q_a1[1024];
static size_t q_a2[64];
static uint8_t q_a3[1024];
static uint8_t q_a4[1024];
int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap) {
    if (cap < 4096) return -1;
    q_in = in; q_left = n; q_out = out;
    uint32_t q_a0_n = (uint32_t)q_int(1) % 17; for (uint32_t i = 0; i < q_a0_n; i++) q_a0[i] = (int)q_int(4);
    uint32_t q_a1_n = q_bytes(q_a1);
    q_a2[0] = (size_t)q_int(1);
    uint32_t q_a3_n = q_bytes(q_a3);
    uint32_t q_a4_n = q_bytes(q_a4);
    int r = segwit_addr_decode(q_a0, (uint8_t *)q_a1, q_a2, (const char *)q_a3, (const char *)q_a4);
    q_num((uint64_t)(r), 4);
    for (int i = 32; i < 64; i++) if (q_a0[i] != 0) __builtin_trap();
    q_mem(q_a0, sizeof q_a0 / 2);
    for (int i = 512; i < 1024; i++) if (q_a1[i]) __builtin_trap();
    q_mem(q_a1, 512);
    for (int i = 32; i < 64; i++) if (q_a2[i] != 0) __builtin_trap();
    q_mem(q_a2, sizeof q_a2 / 2);
    if (q_w == 4000) for (int i = 0; i < 4; i++) out[q_w++] = (uint8_t)(q_h >> 8 * i);
    return (int32_t)q_w;
}
