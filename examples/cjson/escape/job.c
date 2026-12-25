#include <stddef.h>
#include <string.h>

typedef long unsigned int size_t;
typedef unsigned long size_t;
static unsigned parse_hex4(const unsigned char * const input)
{
    unsigned int h = 0;
    size_t i = 0;
    for (i = 0; i < 4; i++)
    {
        if ((input[i] >= '0') && (input[i] <= '9'))
        {
            h += (unsigned int) input[i] - '0';
        }
        else if ((input[i] >= 'A') && (input[i] <= 'F'))
        {
            h += (unsigned int) 10 + input[i] - 'A';
        }
        else if ((input[i] >= 'a') && (input[i] <= 'f'))
        {
            h += (unsigned int) 10 + input[i] - 'a';
        }
        else
        {
            return 0;
        }
        if (i < 3)
        {
            h = h << 4;
        }
    }
    return h;
}
static unsigned char utf16_literal_to_utf8(const unsigned char * const input_pointer, const unsigned char * const input_end, unsigned char **output_pointer)
{
    long unsigned int codepoint = 0;
    unsigned int first_code = 0;
    const unsigned char *first_sequence = input_pointer;
    unsigned char utf8_length = 0;
    unsigned char utf8_position = 0;
    unsigned char sequence_length = 0;
    unsigned char first_byte_mark = 0;
    if ((input_end - first_sequence) < 6)
    {
        goto fail;
    }
    first_code = parse_hex4(first_sequence + 2);
    if (((first_code >= 0xDC00) && (first_code <= 0xDFFF)))
    {
        goto fail;
    }
    if ((first_code >= 0xD800) && (first_code <= 0xDBFF))
    {
        const unsigned char *second_sequence = first_sequence + 6;
        unsigned int second_code = 0;
        sequence_length = 12;
        if ((input_end - second_sequence) < 6)
        {
            goto fail;
        }
        if ((second_sequence[0] != '\\') || (second_sequence[1] != 'u'))
        {
            goto fail;
        }
        second_code = parse_hex4(second_sequence + 2);
        if ((second_code < 0xDC00) || (second_code > 0xDFFF))
        {
            goto fail;
        }
        codepoint = 0x10000 + (((first_code & 0x3FF) << 10) | (second_code & 0x3FF));
    }
    else
    {
        sequence_length = 6;
        codepoint = first_code;
    }
    if (codepoint < 0x80)
    {
        utf8_length = 1;
    }
    else if (codepoint < 0x800)
    {
        utf8_length = 2;
        first_byte_mark = 0xC0;
    }
    else if (codepoint < 0x10000)
    {
        utf8_length = 3;
        first_byte_mark = 0xE0;
    }
    else if (codepoint <= 0x10FFFF)
    {
        utf8_length = 4;
        first_byte_mark = 0xF0;
    }
    else
    {
        goto fail;
    }
    for (utf8_position = (unsigned char)(utf8_length - 1); utf8_position > 0; utf8_position--)
    {
        (*output_pointer)[utf8_position] = (unsigned char)((codepoint | 0x80) & 0xBF);
        codepoint >>= 6;
    }
    if (utf8_length > 1)
    {
        (*output_pointer)[0] = (unsigned char)((codepoint | first_byte_mark) & 0xFF);
    }
    else
    {
        (*output_pointer)[0] = (unsigned char)(codepoint & 0x7F);
    }
    *output_pointer += utf8_length;
    return sequence_length;
fail:
    return 0;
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
static uint8_t q_a0[1024];
static unsigned char * q_a2;
static uint8_t q_a2_b[1024];
static void q_ptr(const void *v) {
    static const uint8_t *const from[] = {q_a0, q_a2_b, 0};
    const uint8_t *p = v;
    if (!p) { q_put(0); return; }
    for (int i = 0; from[i]; i++) if (p >= from[i] && p < from[i] + 1024) { q_put((uint8_t)(i + 1)); q_num((uint64_t)(p - from[i]), 2); return; }
    uint32_t n = 0;
    while (n < 1024 && p[n]) n++;
    q_put(255);
    q_mem(p, n);
}
int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap) {
    if (cap < 4096) return -1;
    q_in = in; q_left = n; q_out = out;
    uint32_t q_a0_n = q_bytes(q_a0);
    uint32_t q_a2_b_n = q_bytes(q_a2_b);
    q_a2 = (unsigned char *)q_a2_b;
    unsigned char r = utf16_literal_to_utf8((const unsigned char *const)q_a0, (const unsigned char *const)(q_a0 + q_a0_n), &q_a2);
    q_num((uint64_t)(r), 1);
    for (int i = 512; i < 1024; i++) if (q_a2_b[i]) __builtin_trap();
    q_mem(q_a2_b, 512);
    q_ptr(q_a2);
    if (q_w == 4000) for (int i = 0; i < 4; i++) out[q_w++] = (uint8_t)(q_h >> 8 * i);
    return (int32_t)q_w;
}
