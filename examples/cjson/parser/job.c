#include <stddef.h>
#include <string.h>
int strncmp(const char *a, const char *b, size_t n) {
    for (; n; n--, a++, b++) { if (*a != *b) return (unsigned char)*a - (unsigned char)*b; if (!*a) break; }
    return 0;
}
int errno;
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
typedef long unsigned int size_t;
typedef unsigned long size_t;
typedef struct cJSON
{
    struct cJSON *next;
    struct cJSON *prev;
    struct cJSON *child;
    int type;
    char *valuestring;
    int valueint;
    double valuedouble;
    char *string;
} cJSON;
typedef int cJSON_bool;
typedef struct {
    const unsigned char *json;
    size_t position;
} error;
static error global_error = { ((void*)0), 0 };
typedef struct internal_hooks
{
    void *( *allocate)(size_t size);
    void ( *deallocate)(void *pointer);
    void *( *reallocate)(void *pointer, size_t size);
} internal_hooks;
static internal_hooks global_hooks = { malloc, free, realloc };
static cJSON *cJSON_New_Item(const internal_hooks * const hooks)
{
    cJSON* node = (cJSON*)hooks->allocate(sizeof(cJSON));
    if (node)
    {
        memset(node, '\0', sizeof(cJSON));
    }
    return node;
}
void cJSON_Delete(cJSON *item)
{
    cJSON *next = ((void*)0);
    while (item != ((void*)0))
    {
        next = item->next;
        if (!(item->type & 256) && (item->child != ((void*)0)))
        {
            cJSON_Delete(item->child);
        }
        if (!(item->type & 256) && (item->valuestring != ((void*)0)))
        {
            global_hooks.deallocate(item->valuestring);
            item->valuestring = ((void*)0);
        }
        if (!(item->type & 512) && (item->string != ((void*)0)))
        {
            global_hooks.deallocate(item->string);
            item->string = ((void*)0);
        }
        global_hooks.deallocate(item);
        item = next;
    }
}
static unsigned char get_decimal_point(void)
{
    return '.';
}
typedef struct
{
    const unsigned char *content;
    size_t length;
    size_t offset;
    size_t depth;
    internal_hooks hooks;
} parse_buffer;
static cJSON_bool parse_number(cJSON * const item, parse_buffer * const input_buffer)
{
    double number = 0;
    unsigned char *after_end = ((void*)0);
    unsigned char *number_c_string;
    unsigned char decimal_point = get_decimal_point();
    size_t i = 0;
    size_t number_string_length = 0;
    cJSON_bool has_decimal_point = ((cJSON_bool)0);
    if ((input_buffer == ((void*)0)) || (input_buffer->content == ((void*)0)))
    {
        return ((cJSON_bool)0);
    }
    for (i = 0; ((input_buffer != ((void*)0)) && (((input_buffer)->offset + i) < (input_buffer)->length)); i++)
    {
        switch (((input_buffer)->content + (input_buffer)->offset)[i])
        {
            case '0':
            case '1':
            case '2':
            case '3':
            case '4':
            case '5':
            case '6':
            case '7':
            case '8':
            case '9':
            case '+':
            case '-':
            case 'e':
            case 'E':
                number_string_length++;
                break;
            case '.':
                number_string_length++;
                has_decimal_point = ((cJSON_bool)1);
                break;
            default:
                goto loop_end;
        }
    }
loop_end:
    number_c_string = (unsigned char *) input_buffer->hooks.allocate(number_string_length + 1);
    if (number_c_string == ((void*)0))
    {
        return ((cJSON_bool)0);
    }
    memcpy(number_c_string, ((input_buffer)->content + (input_buffer)->offset), number_string_length);
    number_c_string[number_string_length] = '\0';
    if (has_decimal_point)
    {
        for (i = 0; i < number_string_length; i++)
        {
            if (number_c_string[i] == '.')
            {
                number_c_string[i] = decimal_point;
            }
        }
    }
    number = strtod((const char*)number_c_string, (char**)&after_end);
    if (number_c_string == after_end)
    {
        input_buffer->hooks.deallocate(number_c_string);
        return ((cJSON_bool)0);
    }
    item->valuedouble = number;
    if (number >= 2147483647)
    {
        item->valueint = 2147483647;
    }
    else if (number <= (double)(-2147483647 -1))
    {
        item->valueint = (-2147483647 -1);
    }
    else
    {
        item->valueint = (int)number;
    }
    item->type = (1 << 3);
    input_buffer->offset += (size_t)(after_end - number_c_string);
    input_buffer->hooks.deallocate(number_c_string);
    return ((cJSON_bool)1);
}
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
static cJSON_bool parse_string(cJSON * const item, parse_buffer * const input_buffer)
{
    const unsigned char *input_pointer = ((input_buffer)->content + (input_buffer)->offset) + 1;
    const unsigned char *input_end = ((input_buffer)->content + (input_buffer)->offset) + 1;
    unsigned char *output_pointer = ((void*)0);
    unsigned char *output = ((void*)0);
    if (((input_buffer)->content + (input_buffer)->offset)[0] != '\"')
    {
        goto fail;
    }
    {
        size_t allocation_length = 0;
        size_t skipped_bytes = 0;
        while (((size_t)(input_end - input_buffer->content) < input_buffer->length) && (*input_end != '\"'))
        {
            if (input_end[0] == '\\')
            {
                if ((size_t)(input_end + 1 - input_buffer->content) >= input_buffer->length)
                {
                    goto fail;
                }
                skipped_bytes++;
                input_end++;
            }
            input_end++;
        }
        if (((size_t)(input_end - input_buffer->content) >= input_buffer->length) || (*input_end != '\"'))
        {
            goto fail;
        }
        allocation_length = (size_t) (input_end - ((input_buffer)->content + (input_buffer)->offset)) - skipped_bytes;
        output = (unsigned char*)input_buffer->hooks.allocate(allocation_length + sizeof(""));
        if (output == ((void*)0))
        {
            goto fail;
        }
    }
    output_pointer = output;
    while (input_pointer < input_end)
    {
        if (*input_pointer != '\\')
        {
            *output_pointer++ = *input_pointer++;
        }
        else
        {
            unsigned char sequence_length = 2;
            if ((input_end - input_pointer) < 1)
            {
                goto fail;
            }
            switch (input_pointer[1])
            {
                case 'b':
                    *output_pointer++ = '\b';
                    break;
                case 'f':
                    *output_pointer++ = '\f';
                    break;
                case 'n':
                    *output_pointer++ = '\n';
                    break;
                case 'r':
                    *output_pointer++ = '\r';
                    break;
                case 't':
                    *output_pointer++ = '\t';
                    break;
                case '\"':
                case '\\':
                case '/':
                    *output_pointer++ = input_pointer[1];
                    break;
                case 'u':
                    sequence_length = utf16_literal_to_utf8(input_pointer, input_end, &output_pointer);
                    if (sequence_length == 0)
                    {
                        goto fail;
                    }
                    break;
                default:
                    goto fail;
            }
            input_pointer += sequence_length;
        }
    }
    *output_pointer = '\0';
    item->type = (1 << 4);
    item->valuestring = (char*)output;
    input_buffer->offset = (size_t) (input_end - input_buffer->content);
    input_buffer->offset++;
    return ((cJSON_bool)1);
fail:
    if (output != ((void*)0))
    {
        input_buffer->hooks.deallocate(output);
        output = ((void*)0);
    }
    if (input_pointer != ((void*)0))
    {
        input_buffer->offset = (size_t)(input_pointer - input_buffer->content);
    }
    return ((cJSON_bool)0);
}
static cJSON_bool parse_value(cJSON * const item, parse_buffer * const input_buffer);
static cJSON_bool parse_array(cJSON * const item, parse_buffer * const input_buffer);
static cJSON_bool parse_object(cJSON * const item, parse_buffer * const input_buffer);
static parse_buffer *buffer_skip_whitespace(parse_buffer * const buffer)
{
    if ((buffer == ((void*)0)) || (buffer->content == ((void*)0)))
    {
        return ((void*)0);
    }
    if ((!((buffer != ((void*)0)) && (((buffer)->offset + 0) < (buffer)->length))))
    {
        return buffer;
    }
    while (((buffer != ((void*)0)) && (((buffer)->offset + 0) < (buffer)->length)) && (((buffer)->content + (buffer)->offset)[0] <= 32))
    {
       buffer->offset++;
    }
    if (buffer->offset == buffer->length)
    {
        buffer->offset--;
    }
    return buffer;
}
static parse_buffer *skip_utf8_bom(parse_buffer * const buffer)
{
    if ((buffer == ((void*)0)) || (buffer->content == ((void*)0)) || (buffer->offset != 0))
    {
        return ((void*)0);
    }
    if (((buffer != ((void*)0)) && (((buffer)->offset + 4) < (buffer)->length)) && (strncmp((const char*)((buffer)->content + (buffer)->offset), "\xEF\xBB\xBF", 3) == 0))
    {
        buffer->offset += 3;
    }
    return buffer;
}
cJSON * cJSON_ParseWithLengthOpts(const char *value, size_t buffer_length, const char **return_parse_end, cJSON_bool require_null_terminated)
{
    parse_buffer buffer = { 0, 0, 0, 0, { 0, 0, 0 } };
    cJSON *item = ((void*)0);
    global_error.json = ((void*)0);
    global_error.position = 0;
    if (value == ((void*)0) || 0 == buffer_length)
    {
        goto fail;
    }
    buffer.content = (const unsigned char*)value;
    buffer.length = buffer_length;
    buffer.offset = 0;
    buffer.hooks = global_hooks;
    item = cJSON_New_Item(&global_hooks);
    if (item == ((void*)0))
    {
        goto fail;
    }
    if (!parse_value(item, buffer_skip_whitespace(skip_utf8_bom(&buffer))))
    {
        goto fail;
    }
    if (require_null_terminated)
    {
        buffer_skip_whitespace(&buffer);
        if ((buffer.offset >= buffer.length) || ((&buffer)->content + (&buffer)->offset)[0] != '\0')
        {
            goto fail;
        }
    }
    if (return_parse_end)
    {
        *return_parse_end = (const char*)((&buffer)->content + (&buffer)->offset);
    }
    return item;
fail:
    if (item != ((void*)0))
    {
        cJSON_Delete(item);
    }
    if (value != ((void*)0))
    {
        error local_error;
        local_error.json = (const unsigned char*)value;
        local_error.position = 0;
        if (buffer.offset < buffer.length)
        {
            local_error.position = buffer.offset;
        }
        else if (buffer.length > 0)
        {
            local_error.position = buffer.length - 1;
        }
        if (return_parse_end != ((void*)0))
        {
            *return_parse_end = (const char*)local_error.json + local_error.position;
        }
        global_error = local_error;
    }
    return ((void*)0);
}
static cJSON_bool parse_value(cJSON * const item, parse_buffer * const input_buffer)
{
    if ((input_buffer == ((void*)0)) || (input_buffer->content == ((void*)0)))
    {
        return ((cJSON_bool)0);
    }
    if (((input_buffer != ((void*)0)) && (((input_buffer)->offset + 4) <= (input_buffer)->length)) && (strncmp((const char*)((input_buffer)->content + (input_buffer)->offset), "null", 4) == 0))
    {
        item->type = (1 << 2);
        input_buffer->offset += 4;
        return ((cJSON_bool)1);
    }
    if (((input_buffer != ((void*)0)) && (((input_buffer)->offset + 5) <= (input_buffer)->length)) && (strncmp((const char*)((input_buffer)->content + (input_buffer)->offset), "false", 5) == 0))
    {
        item->type = (1 << 0);
        input_buffer->offset += 5;
        return ((cJSON_bool)1);
    }
    if (((input_buffer != ((void*)0)) && (((input_buffer)->offset + 4) <= (input_buffer)->length)) && (strncmp((const char*)((input_buffer)->content + (input_buffer)->offset), "true", 4) == 0))
    {
        item->type = (1 << 1);
        item->valueint = 1;
        input_buffer->offset += 4;
        return ((cJSON_bool)1);
    }
    if (((input_buffer != ((void*)0)) && (((input_buffer)->offset + 0) < (input_buffer)->length)) && (((input_buffer)->content + (input_buffer)->offset)[0] == '\"'))
    {
        return parse_string(item, input_buffer);
    }
    if (((input_buffer != ((void*)0)) && (((input_buffer)->offset + 0) < (input_buffer)->length)) && ((((input_buffer)->content + (input_buffer)->offset)[0] == '-') || ((((input_buffer)->content + (input_buffer)->offset)[0] >= '0') && (((input_buffer)->content + (input_buffer)->offset)[0] <= '9'))))
    {
        return parse_number(item, input_buffer);
    }
    if (((input_buffer != ((void*)0)) && (((input_buffer)->offset + 0) < (input_buffer)->length)) && (((input_buffer)->content + (input_buffer)->offset)[0] == '['))
    {
        return parse_array(item, input_buffer);
    }
    if (((input_buffer != ((void*)0)) && (((input_buffer)->offset + 0) < (input_buffer)->length)) && (((input_buffer)->content + (input_buffer)->offset)[0] == '{'))
    {
        return parse_object(item, input_buffer);
    }
    return ((cJSON_bool)0);
}
static cJSON_bool parse_array(cJSON * const item, parse_buffer * const input_buffer)
{
    cJSON *head = ((void*)0);
    cJSON *current_item = ((void*)0);
    if (input_buffer->depth >= 1000)
    {
        return ((cJSON_bool)0);
    }
    input_buffer->depth++;
    if (((input_buffer)->content + (input_buffer)->offset)[0] != '[')
    {
        goto fail;
    }
    input_buffer->offset++;
    buffer_skip_whitespace(input_buffer);
    if (((input_buffer != ((void*)0)) && (((input_buffer)->offset + 0) < (input_buffer)->length)) && (((input_buffer)->content + (input_buffer)->offset)[0] == ']'))
    {
        goto success;
    }
    if ((!((input_buffer != ((void*)0)) && (((input_buffer)->offset + 0) < (input_buffer)->length))))
    {
        input_buffer->offset--;
        goto fail;
    }
    input_buffer->offset--;
    do
    {
        cJSON *new_item = cJSON_New_Item(&(input_buffer->hooks));
        if (new_item == ((void*)0))
        {
            goto fail;
        }
        if (head == ((void*)0))
        {
            current_item = head = new_item;
        }
        else
        {
            current_item->next = new_item;
            new_item->prev = current_item;
            current_item = new_item;
        }
        input_buffer->offset++;
        buffer_skip_whitespace(input_buffer);
        if (!parse_value(current_item, input_buffer))
        {
            goto fail;
        }
        buffer_skip_whitespace(input_buffer);
    }
    while (((input_buffer != ((void*)0)) && (((input_buffer)->offset + 0) < (input_buffer)->length)) && (((input_buffer)->content + (input_buffer)->offset)[0] == ','));
    if ((!((input_buffer != ((void*)0)) && (((input_buffer)->offset + 0) < (input_buffer)->length))) || ((input_buffer)->content + (input_buffer)->offset)[0] != ']')
    {
        goto fail;
    }
success:
    input_buffer->depth--;
    if (head != ((void*)0)) {
        head->prev = current_item;
    }
    item->type = (1 << 5);
    item->child = head;
    input_buffer->offset++;
    return ((cJSON_bool)1);
fail:
    if (head != ((void*)0))
    {
        cJSON_Delete(head);
    }
    return ((cJSON_bool)0);
}
static cJSON_bool parse_object(cJSON * const item, parse_buffer * const input_buffer)
{
    cJSON *head = ((void*)0);
    cJSON *current_item = ((void*)0);
    if (input_buffer->depth >= 1000)
    {
        return ((cJSON_bool)0);
    }
    input_buffer->depth++;
    if ((!((input_buffer != ((void*)0)) && (((input_buffer)->offset + 0) < (input_buffer)->length))) || (((input_buffer)->content + (input_buffer)->offset)[0] != '{'))
    {
        goto fail;
    }
    input_buffer->offset++;
    buffer_skip_whitespace(input_buffer);
    if (((input_buffer != ((void*)0)) && (((input_buffer)->offset + 0) < (input_buffer)->length)) && (((input_buffer)->content + (input_buffer)->offset)[0] == '}'))
    {
        goto success;
    }
    if ((!((input_buffer != ((void*)0)) && (((input_buffer)->offset + 0) < (input_buffer)->length))))
    {
        input_buffer->offset--;
        goto fail;
    }
    input_buffer->offset--;
    do
    {
        cJSON *new_item = cJSON_New_Item(&(input_buffer->hooks));
        if (new_item == ((void*)0))
        {
            goto fail;
        }
        if (head == ((void*)0))
        {
            current_item = head = new_item;
        }
        else
        {
            current_item->next = new_item;
            new_item->prev = current_item;
            current_item = new_item;
        }
        if ((!((input_buffer != ((void*)0)) && (((input_buffer)->offset + 1) < (input_buffer)->length))))
        {
            goto fail;
        }
        input_buffer->offset++;
        buffer_skip_whitespace(input_buffer);
        if (!parse_string(current_item, input_buffer))
        {
            goto fail;
        }
        buffer_skip_whitespace(input_buffer);
        current_item->string = current_item->valuestring;
        current_item->valuestring = ((void*)0);
        if ((!((input_buffer != ((void*)0)) && (((input_buffer)->offset + 0) < (input_buffer)->length))) || (((input_buffer)->content + (input_buffer)->offset)[0] != ':'))
        {
            goto fail;
        }
        input_buffer->offset++;
        buffer_skip_whitespace(input_buffer);
        if (!parse_value(current_item, input_buffer))
        {
            goto fail;
        }
        buffer_skip_whitespace(input_buffer);
    }
    while (((input_buffer != ((void*)0)) && (((input_buffer)->offset + 0) < (input_buffer)->length)) && (((input_buffer)->content + (input_buffer)->offset)[0] == ','));
    if ((!((input_buffer != ((void*)0)) && (((input_buffer)->offset + 0) < (input_buffer)->length))) || (((input_buffer)->content + (input_buffer)->offset)[0] != '}'))
    {
        goto fail;
    }
success:
    input_buffer->depth--;
    if (head != ((void*)0)) {
        head->prev = current_item;
    }
    item->type = (1 << 6);
    item->child = head;
    input_buffer->offset++;
    return ((cJSON_bool)1);
fail:
    if (head != ((void*)0))
    {
        cJSON_Delete(head);
    }
    return ((cJSON_bool)0);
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
static const char * q_a2;
static void q_ptr(const void *v) {
    static const uint8_t *const from[] = {q_a0, 0};
    const uint8_t *p = v;
    if (!p) { q_put(0); return; }
    for (int i = 0; from[i]; i++) if (p >= from[i] && p < from[i] + 1024) { q_put((uint8_t)(i + 1)); q_num((uint64_t)(p - from[i]), 2); return; }
    uint32_t n = 0;
    while (n < 1024 && p[n]) n++;
    q_put(255);
    q_mem(p, n);
}
static void q_show0(const cJSON *p);
static void q_show0(const cJSON *p) {
    if (q_new(p->next)) q_show0(p->next);
    if (q_new(p->prev)) q_show0(p->prev);
    if (q_new(p->child)) q_show0(p->child);
    q_num((uint64_t)(p->type), 4);
    q_ptr(p->valuestring);
    q_num((uint64_t)(p->valueint), 4);
    q_real(p->valuedouble);
    q_ptr(p->string);
}
int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap) {
    if (cap < 4096) return -1;
    q_in = in; q_left = n; q_out = out;
    uint32_t q_a0_n = q_bytes(q_a0);
    q_a2 = (const char *)q_a0;
    cJSON_bool q_a3 = (cJSON_bool)q_int(4);
    cJSON * r = cJSON_ParseWithLengthOpts((const char *)q_a0, (size_t)q_a0_n, &q_a2, q_a3);
    if (q_new(r)) q_show0(r);
    q_ptr(q_a2);
    q_ptr(global_error.json);
    q_num((uint64_t)(global_error.position), 4);
    if (q_w == 4000) for (int i = 0; i < 4; i++) out[q_w++] = (uint8_t)(q_h >> 8 * i);
    return (int32_t)q_w;
}
