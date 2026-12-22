/* Schema-directed JSON. A reader consumes either stdin or one embedded test
   literal. An unsuccessful read can leave a partially built, owned value. */
#include <signal.h>

/* Failure paths borrow field names from static descriptors. */
typedef struct InputPath {
    const char *name;
    size_t index;
    struct InputPath *next;
} InputPath;

typedef struct {
    const unsigned char *source;
    int c;
    bool oom;
    InputPath *bad;
} Reader;

static bool packed(int type) {
    const Type *t = &types[type];
    return P_FAST && (t->kind == K_VEC || t->kind == K_ARRAY) && types[t->a].kind == K_INT;
}

static bool byte_type(int type) { return types[type].kind == K_BYTES; }
static enum Kind kind_of(int type) { return types[type].kind; }

/* Only the top-level reader consumes stdin. Embedded literals and saved
   record fields use their own memory cursors. */
static inline int input_byte(void) {
#if P_FAST
    static unsigned char buffer[32768];
    static size_t pos, used;
    if (pos == used) {
        used = fread(buffer, 1, sizeof(buffer), stdin);
        pos = 0;
        if (!used) return EOF;
    }
    return buffer[pos++];
#else
    return getchar();
#endif
}

static inline void advance(Reader *r) {
    if (!r->source) r->c = input_byte();
    else r->c = *r->source ? *r->source++ : EOF;
}

static Reader reader(const char *source) {
    Reader r = {.source = (const unsigned char *)source};
    advance(&r);
    return r;
}

static void whitespace(Reader *r) {
    while (r->c == ' ' || r->c == '\t' || r->c == '\n' || r->c == '\r') advance(r);
}

static bool accept(Reader *r, int c) {
    whitespace(r);
    if (r->c != c) return false;
    advance(r);
    return true;
}

static bool word(Reader *r, const char *s) {
    for (; *s; ++s) {
        if (r->c != *s) return false;
        advance(r);
    }
    return true;
}

static bool number_end(int c) {
    return c == EOF || c == ',' || c == ']' || c == '}' ||
           c == ' ' || c == '\t' || c == '\r' || c == '\n';
}

static bool number(Reader *r, const Type *t, Value *out) {
    bool neg = r->c == '-';
    if (neg) advance(r);
    if (r->c < '0' || r->c > '9' || (neg && r->c == '0')) return false;
    if (neg && is_unsigned(t->kind)) return false;
    uint64_t limit;
    switch (t->kind) {
        case K_U8: limit = UINT8_MAX; break;
        case K_U32: limit = UINT32_MAX; break;
        case K_U64: limit = UINT64_MAX; break;
        case K_I64: limit = (uint64_t)INT64_MAX + neg; break;
        default: limit = (uint64_t)INT32_MAX + neg; break;
    }
    uint64_t n = 0;
    if (r->c == '0') advance(r);
    else do {
        unsigned digit = (unsigned)(r->c - '0');
        if (n > limit / 10 || (n == limit / 10 && digit > limit % 10)) return false;
        n = n * 10 + digit;
        advance(r);
    } while (r->c >= '0' && r->c <= '9');
    /* Reject the whole token here, before advancing to the next argument. */
    if (!number_end(r->c)) return false;
    if (is_unsigned(t->kind)) {
        out->u = n;
        return true;
    }
    if (neg && n == (uint64_t)INT64_MAX + 1) out->n = INT64_MIN;
    else out->n = neg ? -(int64_t)n : (int64_t)n;
    return t->kind != K_RANGE || (t->lo <= out->n && out->n <= t->hi);
}

static int hex4(Reader *r) {
    int value = 0;
    for (int i = 0; i < 4; ++i) {
        int c = r->c;
        value *= 16;
        if ('0' <= c && c <= '9') value += c - '0';
        else if ('a' <= c && c <= 'f') value += c - 'a' + 10;
        else if ('A' <= c && c <= 'F') value += c - 'A' + 10;
        else return -1;
        advance(r);
    }
    return value;
}

/* Return a scalar or -1. Reject overlong UTF-8 and unpaired surrogates. */
static int codepoint(Reader *r) {
    int c = r->c;
    if (c < 32) return -1;
    advance(r);
    if (c == '\\') {
        c = r->c;
        if (c == EOF) return -1;
        advance(r);
        switch (c) {
            case '"': case '\\': case '/': return c;
            case 'n': return '\n';
            case 'r': return '\r';
            case 't': return '\t';
            case 'u':
                c = hex4(r);
                if (c >= 0xd800 && c <= 0xdbff) {
                    if (!word(r, "\\u")) return -1;
                    int low = hex4(r);
                    if (low < 0xdc00 || low > 0xdfff) return -1;
                    c = 0x10000 + (c - 0xd800) * 1024 + (low - 0xdc00);
                }
                if (c < 32 && c != '\n' && c != '\r' && c != '\t') return -1;
                break;
            default: return -1;
        }
    } else if (c >= 128) {
        if (c < 0xc2 || c > 0xf4) return -1;
        int n = c < 0xe0 ? 1 : c < 0xf0 ? 2 : 3;
        c &= 0x7f >> (n + 1);
        for (int i = 0; i < n; ++i) {
            if ((r->c & 0xc0) != 0x80 || r->c == EOF) return -1;
            c = (c << 6) | (r->c & 0x3f);
            advance(r);
        }
        if ((n == 2 && c < 0x800) || (n == 3 && c < 0x10000)) return -1;
    }
    return c > 0x10ffff || (c >= 0xd800 && c <= 0xdfff) ? -1 : c;
}

static bool no_memory(Reader *r) {
    r->oom = true;
    return false;
}

static bool digit(int c) { return c >= '0' && c <= '9'; }

/* libc also accepts non-JSON forms such as hexadecimal and infinities. */
static bool decimal_syntax(const char *s) {
    if (*s == '-') ++s;
    if (!digit(*s)) return false;
    if (*s == '0') ++s;
    else while (digit(*s)) ++s;
    if (*s == '.') {
        if (!digit(*++s)) return false;
        while (digit(*s)) ++s;
    }
    if (*s == 'e' || *s == 'E') {
        ++s;
        if (*s == '-' || *s == '+') ++s;
        if (!digit(*s)) return false;
        while (digit(*s)) ++s;
    }
    return !*s;
}

static bool read_real(Reader *r, enum Kind kind, Value *out) {
    char local[64], *text = local;
    size_t n = 0, capacity = sizeof(local);
    while (digit(r->c) || r->c == '.' || r->c == '-' || r->c == '+' ||
           r->c == 'e' || r->c == 'E') {
        if (n + 1 == capacity) {
            char *larger = capacity <= SIZE_MAX / 2 ? malloc(capacity * 2) : NULL;
            if (!larger) {
                if (text != local) free(text);
                return no_memory(r);
            }
            memcpy(larger, text, n);
            if (text != local) free(text);
            text = larger;
            capacity *= 2;
        }
        text[n++] = (char)r->c;
        advance(r);
    }
    text[n] = 0;
    bool valid = number_end(r->c) && decimal_syntax(text);
    if (valid) {
        /* Read directly at the target precision to avoid double rounding. */
        double x = kind == K_F32 ? strtof(text, NULL) : strtod(text, NULL);
        valid = isfinite(x);
        if (valid) *out = real_scalar(x);
    }
    if (text != local) free(text);
    return valid;
}

static bool invalid_at(Reader *r, const char *name, size_t index) {
    if (r->oom || P_TEST) return false;
    InputPath *part = malloc(sizeof(*part));
    if (!part) return no_memory(r);
    *part = (InputPath){name, index, r->bad};
    r->bad = part;
    return false;
}

static bool read_text(Reader *r, int type, Value *out) {
    if (!accept(r, '"')) return false;
    *out = object(type);
    Object *s = out->obj;
    if (!s) return no_memory(r);
    size_t capacity = 32;
    s->data = malloc(capacity);
    if (!s->data) return no_memory(r);
    while (r->c != '"') {
        int c = codepoint(r);
        if (c < 0 || s->len == INT32_MAX) return false;
        if (capacity - s->bytes < 5) {
            if (capacity > SIZE_MAX / 2) return no_memory(r);
            unsigned char *data = realloc(s->data, capacity *= 2);
            if (!data) return no_memory(r);
            s->data = data;
        }
        int n = c < 0x80 ? 0 : c < 0x800 ? 1 : c < 0x10000 ? 2 : 3;
        static const int lead[] = {0, 0xc0, 0xe0, 0xf0};
        s->data[s->bytes++] = (unsigned char)(lead[n] | (c >> (6 * n)));
        while (n > 0) s->data[s->bytes++] = (unsigned char)(0x80 | ((c >> (6 * --n)) & 63));
        ++s->len;
    }
    advance(r);
    s->data[s->bytes] = 0;
    return true;
}

static bool read_value(Reader *r, int type, Value *out);

static bool read_enum(Reader *r, const Type *t, Value *out) {
    Value member = {0};
    bool valid = read_text(r, P_STRING, &member);
    size_t i = 0;
    if (valid) {
        while (i < t->count && strcmp(t->names[i], (const char *)member.obj->data)) ++i;
        if (i < t->count) *out = scalar((int64_t)i);
    }
    release(member);
    return valid && i < t->count;
}

static int element_type(const Type *t, size_t i) {
    if (t->kind == K_TUPLE || t->kind == K_RECORD) return t->fields[i];
    return t->kind == K_PAIR && i ? t->b : t->a;
}

static bool read_list(Reader *r, int type, Value *out) {
    const Type *t = &types[type];
    if (!accept(r, '[')) return false;
    *out = object(type);
    Object *xs = out->obj;
    if (!xs) return no_memory(r);
    size_t capacity = 0;
    bool integers = packed(type);
    bool octets = byte_type(type);
    bool keyed = t->kind == K_DICT || t->kind == K_SET;
    size_t limit = t->kind == K_PAIR ? 2 :
                   (t->kind == K_ARRAY || t->kind == K_TUPLE) ? t->count : INT32_MAX;
    while (!accept(r, ']')) {
        size_t i = xs->len;
        if (i == limit || (i && !accept(r, ','))) return false;
        if (i == capacity) {
            capacity = capacity ? capacity * 2 : 4;
            if (capacity > limit) capacity = limit;
            size_t width = octets ? 1 : integers ? sizeof(int32_t) : sizeof(Value);
            if (capacity > SIZE_MAX / width) return no_memory(r);
            void *previous = octets ? (void *)xs->octets :
                             integers ? (void *)xs->ints : (void *)xs->items;
            void *items = realloc(previous, capacity * width);
            if (!items) return no_memory(r);
            if (octets) xs->octets = items;
            else if (integers) xs->ints = items;
            else xs->items = items;
        }
        if (integers || octets) {
            Value value = {0};
            whitespace(r);
            if (!number(r, &types[t->a], &value)) return invalid_at(r, NULL, i);
            put_item(xs, xs->len++, value);
        } else {
            xs->items[xs->len++] = scalar(0);
            int element = element_type(t, i);
            if (!read_value(r, element, &xs->items[i])) return invalid_at(r, NULL, i);
            if (keyed && position(xs, entry_key(xs, xs->items[i])) != i)
                return invalid_at(r, NULL, i);
        }
    }
    return t->kind == K_VEC || keyed || octets || xs->len == limit;
}

/* Only out-of-order fields need buffering. Find the enclosing delimiter,
   then let the ordinary typed reader validate every saved byte. */
static bool save_field(Reader *r, char **saved) {
    size_t capacity = 0, len = 0, depth = 0;
    bool quoted = false, escaped = false;
    for (;;) {
        int c = r->c;
        if (c == EOF || !c) return false;
        if (quoted) {
            if (escaped) escaped = false;
            else if (c == '\\') escaped = true;
            else if (c == '"') quoted = false;
        } else if (!depth && (c == ',' || c == '}')) {
            if (!len) return false;
            (*saved)[len] = 0;
            return true;
        } else if (c == '"') quoted = true;
        else if (c == '[' || c == '{') ++depth;
        else if (c == ']' || c == '}') {
            if (!depth) return false;
            --depth;
        }
        if (len + 1 >= capacity) {
            if (capacity > SIZE_MAX / 2) return no_memory(r);
            capacity = capacity ? capacity * 2 : 32;
            char *data = realloc(*saved, capacity);
            if (!data) return no_memory(r);
            *saved = data;
        }
        (*saved)[len++] = (char)c;
        advance(r);
    }
}

static bool read_record(Reader *r, int type, Value *out) {
    const Type *t = &types[type];
    if (!accept(r, '{')) return false;
    *out = sequence(type, t->count);
    if (!out->obj) return no_memory(r);
    char **saved = calloc(t->count, sizeof(*saved));
    if (!saved) return no_memory(r);
    size_t next = 0;
    bool valid = true;
    for (size_t i = 0; i < t->count && valid; ++i) {
        Value key = scalar(0);
        valid = (!i || accept(r, ',')) && read_text(r, P_STRING, &key) && accept(r, ':');
        size_t j = next;
        if (valid) {
            while (j < t->count && strcmp(t->names[j], (char *)key.obj->data)) ++j;
            valid = j < t->count && !saved[j];
        }
        release(key);
        if (!valid) break;
        if (j != next) {
            valid = save_field(r, &saved[j]);
            continue;
        }
        do {
            Reader field;
            if (saved[next]) field = reader(saved[next]);
            valid = read_value(saved[next] ? &field : r, t->fields[next], &out->obj->items[next]);
            if (saved[next]) {
                whitespace(&field);
                valid = valid && field.c == EOF;
                r->oom = field.oom;
                r->bad = field.bad;
            }
            if (!valid) invalid_at(r, t->names[next], 0);
            ++next;
        } while (valid && next < t->count && saved[next]);
    }
    for (size_t i = 0; i < t->count; ++i) free(saved[i]);
    free(saved);
    return valid && next == t->count && accept(r, '}');
}

static bool read_variant(Reader *r, int type, Value *out) {
    bool opt = types[type].kind == K_OPT;
    Value key = scalar(0);
    bool valid = accept(r, '{') && read_text(r, P_STRING, &key) && accept(r, ':');
    bool left = valid && !strcmp((char *)key.obj->data, opt ? "some" : "ok");
    bool right = valid && !strcmp((char *)key.obj->data, opt ? "none" : "err");
    release(key);
    if (!left && !right) return false;
    bool empty = opt && right;
    *out = sequence(type, empty ? 0 : 1);
    if (!out->obj) return no_memory(r);
    out->n = right;
    whitespace(r);
    valid = empty ? word(r, "true") :
        read_value(r, left ? types[type].a : types[type].b, out->obj->items);
    if (!valid && !empty)
        return invalid_at(r, opt ? "some" : left ? "ok" : "err", 0);
    return valid && accept(r, '}');
}

static bool read_value(Reader *r, int type, Value *out) {
    whitespace(r);
    switch (types[type].kind) {
        case K_BOOL:
            out->n = r->c == 't';
            return word(r, out->n ? "true" : "false");
        case K_INT: case K_RANGE: case K_I64: case K_U8: case K_U32: case K_U64:
            return number(r, &types[type], out);
        case K_F32: case K_F64: return read_real(r, types[type].kind, out);
        case K_STR: return read_text(r, type, out);
        case K_ENUM: return read_enum(r, &types[type], out);
        case K_TUPLE: case K_DICT: case K_SET:
        case K_ARRAY: case K_VEC: case K_PAIR: case K_BYTES: return read_list(r, type, out);
        case K_RECORD: return read_record(r, type, out);
        case K_OPT: case K_RES: return read_variant(r, type, out);
    }
    abort();
}

static bool read_args(Reader *r, Value *args, size_t count, const int *signature) {
    if (!accept(r, '[')) return false;
    for (size_t i = 0; i < count; ++i) {
        if ((i && !accept(r, ',')) || !read_value(r, signature[i], &args[i]))
            return invalid_at(r, NULL, i);
    }
    if (!accept(r, ']')) return false;
    whitespace(r);
    return r->c == EOF && (r->source || !ferror(stdin));
}

static void print_text(FILE *stream, const unsigned char *p) {
    fputc('"', stream);
    for (; *p; ++p) {
        switch (*p) {
            case '"': fputs("\\\"", stream); break;
            case '\\': fputs("\\\\", stream); break;
            case '\n': fputs("\\n", stream); break;
            case '\r': fputs("\\r", stream); break;
            case '\t': fputs("\\t", stream); break;
            default: fputc(*p, stream);
        }
    }
    fputc('"', stream);
}

/* Use enough decimal digits to recover the exact value in a binary64 JSON
   reader, including widened binary32 results. */
static void print_real(FILE *stream, double x) {
    char text[48];
    int places, binary_exponent;
    bool power_of_two = frexp(fabs(x), &binary_exponent) == 0.5;
    for (places = 0; places <= 16; ++places) {
        snprintf(text, sizeof(text), "%.*e", places, x);
        double parsed = strtod(text, NULL);
        if (parsed == x) break;
        /* At powers of two the gap above the magnitude can be twice as
           large as the gap below. The adjacent decimal may round back even
           when the nearest decimal with this many digits does not. */
        if (power_of_two && fabs(parsed) < fabs(x)) {
            char *first = text + (x < 0);
            char *p = strchr(text, 'e');
            while (p > first) {
                --p;
                if (*p == '.') continue;
                if (*p != '9') { ++*p; break; }
                *p = '0';
            }
            if (strtod(text, NULL) == x) break;
        }
    }
    int exponent = atoi(strchr(text, 'e') + 1);
    if (exponent < -4 || exponent >= 16) fputs(text, stream);
    else fprintf(stream, "%.*f", places > exponent ? places - exponent : 1, x);
}

static void print_value(FILE *stream, Value v, int type) {
    const Type *t = &types[type];
    Object *obj = v.obj;
    switch (t->kind) {
        case K_BOOL: fputs(v.n ? "true" : "false", stream); break;
        case K_RANGE: case K_INT: case K_I64: fprintf(stream, "%" PRId64, v.n); break;
        case K_U8: case K_U32: case K_U64: fprintf(stream, "%" PRIu64, v.u); break;
        case K_F32: case K_F64: print_real(stream, v.f); break;
        case K_STR: print_text(stream, obj->data); break;
        case K_ENUM: print_text(stream, (const unsigned char *)t->names[v.n]); break;
        case K_RES: case K_OPT:
            if (t->kind == K_OPT && v.n) {
                fputs("{\"none\":true}", stream);
                break;
            }
            fputs(t->kind == K_OPT ? "{\"some\":" : v.n ? "{\"err\":" : "{\"ok\":", stream);
            print_value(stream, obj->items[0], v.n ? t->b : t->a);
            fputc('}', stream);
            break;
        default:
            fputc(t->kind == K_RECORD ? '{' : '[', stream);
            for (size_t i = 0; i < obj->len; ++i) {
                if (i) fputc(',', stream);
                int child = element_type(t, i);
                if (t->kind == K_RECORD)
                    fprintf(stream, "\"%s\":", t->names[i]);
                print_value(stream, item_at(obj, i), child);
            }
            fputc(t->kind == K_RECORD ? '}' : ']', stream);
    }
}

static int io_failure(void) {
    fputs("{\"v\":1,\"phase\":\"tool\",\"code\":\"E_IO\",\"file\":\"\","
          "\"line\":0,\"col\":0,\"start\":0,\"end\":0}\n", stderr);
    return 70;
}

static int finish_output(void) {
    return fflush(stdout) == EOF || ferror(stdout) ? io_failure() : 0;
}

static int report(Outcome result) {
    fprintf(stderr, "%s\n", result.diagnostic);
    return strcmp(result.code, "E_RESOURCE") ? 3 : 70;
}

#if P_TEST
static void print_outcome(Outcome result, int type) {
    if (result.code) {
        fprintf(stderr, "{\"error\":\"%s\"}", result.code);
    } else {
        fputs("{\"value\":", stderr);
        print_value(stderr, result.value, type);
        fputc('}', stderr);
    }
}

static bool matches(Outcome got, Outcome expected) {
    return expected.code ? got.code && !strcmp(got.code, expected.code)
                         : !got.code && equal(got.value, expected.value);
}

static void mismatch(Outcome got, Outcome expected, int type, const char *prefix) {
    fputs(prefix, stderr);
    fputs(",\"exp\":", stderr);
    print_outcome(expected, type);
    fputs(",\"got\":", stderr);
    print_outcome(got, type);
    fputs("}\n", stderr);
}
#else
static int input_failure(Reader *r, const char *resource_error) {
    int status = 3;
    if (ferror(stdin)) status = io_failure();
    else if (r->oom) {
        fprintf(stderr, "%s\n", resource_error);
        status = 70;
    } else {
        fputs("{\"v\":1,\"phase\":\"input\",\"code\":\"E_INPUT\",\"file\":\"\","
              "\"line\":0,\"col\":0,\"start\":0,\"end\":0", stderr);
        if (r->bad) {
            fputs(",\"path\":\"", stderr);
            for (InputPath *p = r->bad; p; p = p->next) {
                if (p->name) fprintf(stderr, "/%s", p->name);
                else fprintf(stderr, "/%zu", p->index);
            }
            fputc('"', stderr);
        }
        fputs("}\n", stderr);
    }
    while (r->bad) {
        InputPath *next = r->bad->next;
        free(r->bad);
        r->bad = next;
    }
    return status;
}
#endif
