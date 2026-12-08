/* Customer-style input: a base64 decoder from a legacy codebase, wrapped in Quench's entry point.
   Skips CR/LF, rejects other non-alphabet bytes, accepts '=' padding only at the end. */
static int val(uint8_t c) {
    if (c >= 'A' && c <= 'Z') return c - 'A';
    if (c >= 'a' && c <= 'z') return c - 'a' + 26;
    if (c >= '0' && c <= '9') return c - '0' + 52;
    if (c == '+') return 62;
    if (c == '/') return 63;
    return -1;
}

int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap) {
    uint32_t acc = 0, bits = 0, w = 0, pad = 0;
    for (uint32_t i = 0; i < n; i++) {
        uint8_t c = in[i];
        if (c == '\r' || c == '\n') continue;
        if (c == '=') { pad++; continue; }
        if (pad) return -2;                /* data after padding */
        int v = val(c);
        if (v < 0) return -1;
        acc = (acc << 6) | (uint32_t)v;
        bits += 6;
        if (bits >= 8) {
            bits -= 8;
            if (w >= cap) return -3;
            out[w++] = (uint8_t)(acc >> bits);
        }
    }
    if (pad > 2) return -2;
    return (int32_t)w;
}
