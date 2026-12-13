int __dns_parse(const unsigned char *r, int rlen, int (*callback)(void *, int, const void *, int, const void *, int), void *ctx)
{
	int qdcount, ancount;
	const unsigned char *p;
	int len;

	if (rlen<12) return -1;
	if ((r[3]&15)) return 0;
	p = r+12;
	qdcount = r[4]*256 + r[5];
	ancount = r[6]*256 + r[7];
	while (qdcount--) {
		while (p-r < rlen && *p-1U < 127) p++;
		if (p>r+rlen-6)
			return -1;
		p += 5 + !!*p;
	}
	while (ancount--) {
		while (p-r < rlen && *p-1U < 127) p++;
		if (p>r+rlen-12)
			return -1;
		p += 1 + !!*p;
		len = p[8]*256 + p[9];
		if (len+10 > r+rlen-p) return -1;
		if (callback(ctx, p[1], p+10, len, r, rlen) < 0) return -1;
		p += 10 + len;
	}
	return 0;
}

struct dns_out {
    uint8_t *out;
    uint32_t pos;
    uint32_t cap;
    int overflow;
};

static int collect_rr(void *ctx, int rr, const void *data, int len, const void *packet, int plen)
{
    struct dns_out *s = ctx;
    const uint8_t *d = data, *pkt = packet;
    (void)plen;
    uint32_t need = 5u + (uint32_t)len;
    if (need > s->cap - s->pos) {
        s->overflow = 1;
        return -1;
    }
    uint32_t off = (uint32_t)(d - pkt);
    s->out[s->pos++] = (uint8_t)rr;
    s->out[s->pos++] = (uint8_t)(off >> 8);
    s->out[s->pos++] = (uint8_t)off;
    s->out[s->pos++] = (uint8_t)((uint32_t)len >> 8);
    s->out[s->pos++] = (uint8_t)len;
    for (int i = 0; i < len; i++) s->out[s->pos++] = d[i];
    return 0;
}

int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap)
{
    struct dns_out st = { out, 0, cap, 0 };
    int r = __dns_parse(in, (int)n, collect_rr, &st);
    if (st.overflow) return -2;
    if (r < 0) return -1;
    return (int32_t)st.pos;
}
