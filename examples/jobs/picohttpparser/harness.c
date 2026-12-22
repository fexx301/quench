/* Quench entry point. Pointers are reported as offsets, so a right value at the wrong place is a mismatch.
 * in[0] & 3 selects request, response, headers or chunked. in[1] is the option byte, in[2..4] a little-endian
 * argument, in[4..] the data. Parsers: at most in[1] % 17 headers, last_len = argument % (length + 1).
 * Chunked: bit 0 consumes trailers, bit 1 starts from traffic totals near the overhead limit, the upper six
 * bits are the feed size (0 means all at once). Returns bytes written, -2 if cap is too small, -3 if n < 4. */
static uint8_t *q_out;
static uint32_t q_cap, q_pos;

static void q_put(uint32_t v, int bytes)
{
    for (; bytes; bytes--, v >>= 8, q_pos++)
        if (q_pos < q_cap) q_out[q_pos] = (uint8_t)v;
}

static void q_span(const char *base, const char *p, size_t n)
{
    q_put(p ? (uint32_t)(p - base) + 1 : 0, 2);
    q_put((uint32_t)n, 2);
}

int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap)
{
    static char buf[4096];
    static struct phr_header headers[16];
    if (n < 4) return -3;
    q_out = out; q_cap = cap; q_pos = 0;
    uint32_t opt = in[1], arg = in[2] | (uint32_t)in[3] << 8, len = n - 4;
    const char *data = (const char *)in + 4;
    if ((in[0] & 3) == 3) {
        struct phr_chunked_decoder d = {0};
        uint32_t ready = 0, pos = 0, step = opt >> 2;
        ssize_t ret;
        d.consume_trailer = opt & 1;
        if (opt & 2) {
            d._total_overhead = arg * 4;
            d._total_read = arg * 4 + (arg & 255) * 256;
        }
        do {
            size_t size = step && step < len - pos ? step : len - pos;
            for (size_t i = 0; i < size; i++) buf[ready + i] = data[pos + i];
            pos += size;
            ret = phr_decode_chunked(&d, buf + ready, &size);
            ready += size;
        } while (ret == -2 && pos < len);
        q_put((uint32_t)ret, 4);
        q_put(pos, 2);
        q_put(ready, 2);
        q_put((uint32_t)phr_decode_chunked_is_in_data(&d), 1);
        for (uint32_t i = 0; i < ready + (ret > 0 ? (uint32_t)ret : 0); i++) q_put((uint8_t)buf[i], 1);
    } else {
        const char *a = NULL, *b = NULL;
        size_t a_len = 0, b_len = 0, count = opt % 17, last = arg % (len + 1);
        int minor = -1, status = 0, ret;
        if ((in[0] & 3) == 0)
            ret = phr_parse_request(data, len, &a, &a_len, &b, &b_len, &minor, headers, &count, last);
        else if ((in[0] & 3) == 1)
            ret = phr_parse_response(data, len, &minor, &status, &a, &a_len, headers, &count, last);
        else
            ret = phr_parse_headers(data, len, headers, &count, last);
        q_put((uint32_t)ret, 4);
        q_put((uint32_t)minor, 1);
        q_put((uint32_t)status, 2);
        q_span(data, a, a_len);
        q_span(data, b, b_len);
        q_put((uint32_t)count, 1);
        for (size_t i = 0; i < count; i++) {
            q_span(data, headers[i].name, headers[i].name_len);
            q_span(data, headers[i].value, headers[i].value_len);
        }
    }
    return q_pos > cap ? -2 : (int32_t)q_pos;
}
