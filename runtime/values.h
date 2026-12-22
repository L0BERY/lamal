/* C11 support for native lamal values. Each slot and each container element owns
   one reference. Helpers borrow arguments and return an owned value. */
#include <inttypes.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum Kind { K_INT, K_BOOL, K_RANGE, K_STR, K_OPT, K_RES, K_PAIR, K_RECORD, K_ARRAY, K_VEC };

typedef struct {
    enum Kind kind;
    int a, b;
    int64_t lo, hi;
    size_t count;
    const char *const *names;
    const int *fields;
} Type;

/* Generated descriptor table follows this header. */
typedef struct Object Object;
typedef struct { int64_t n; Object *obj; } Value;
struct Object {
    size_t refs, len, bytes;
    int type;
    Value *items;
    unsigned char *data;
};

typedef struct {
    Value value;
    const char *code;
    const char *diagnostic;
} Outcome;

static Value scalar(int64_t n) { return (Value){n, NULL}; }

static Value retain(Value v) {
    if (v.obj) ++v.obj->refs;
    return v;
}

static void release(Value v) {
    Object *obj = v.obj;
    if (!obj || --obj->refs) return;
    if (obj->items) {
        for (size_t i = 0; i < obj->len; ++i) release(obj->items[i]);
        free(obj->items);
    }
    free(obj->data);
    free(obj);
}

static void move_to(Value *slot, Value owned) {
    release(*slot);
    *slot = owned;
}

static Value object(int type) {
    Object *p = calloc(1, sizeof(*p));
    if (p) {
        p->type = type;
        p->refs = 1;
    }
    return (Value){0, p};
}

static Value sequence(int type, size_t count) {
    if (count > INT32_MAX || count > SIZE_MAX / sizeof(Value)) return scalar(0);
    Value v = object(type);
    if (!v.obj) return v;
    if (count && !(v.obj->items = calloc(count, sizeof(Value)))) {
        release(v);
        return scalar(0);
    }
    v.obj->len = count;
    return v;
}

static Value group(int type, size_t count, const Value *items) {
    Value v = sequence(type, count);
    if (v.obj)
        for (size_t i = 0; i < count; ++i) v.obj->items[i] = retain(items[i]);
    return v;
}

/* side 0 is some/ok, side 1 is none/err. Only none has no payload. */
static Value variant(int type, int side, const Value *payload) {
    Value v = group(type, payload ? 1 : 0, payload);
    v.n = side;
    return v;
}

static bool equal(Value x, Value y) {
    if (x.n != y.n) return false;
    Object *a = x.obj, *b = y.obj;
    if (a == b) return true;
    if (!a || !b || a->type != b->type || a->len != b->len) return false;
    if (a->data) return a->bytes == b->bytes && !memcmp(a->data, b->data, a->bytes);
    for (size_t i = 0; i < a->len; ++i)
        if (!equal(a->items[i], b->items[i])) return false;
    return true;
}

static Value text_value(int type, const unsigned char *bytes, size_t size, size_t len) {
    if (size == SIZE_MAX || len > INT32_MAX) return scalar(0);
    Value v = object(type);
    if (!v.obj) return v;
    unsigned char *data = malloc(size + 1);
    if (!data) { release(v); return scalar(0); }
    if (bytes && size) memcpy(data, bytes, size);
    data[size] = 0;
    v.obj->data = data;
    v.obj->bytes = size;
    v.obj->len = len;
    return v;
}

static Value at_index(int opt_type, Value xs, int64_t index) {
    Object *a = xs.obj;
    if (index < 0 || (uint64_t)index >= a->len) return variant(opt_type, 1, NULL);
    if (!a->data) return variant(opt_type, 0, &a->items[index]);
    /* Stored UTF-8 is valid, so continuation bytes delimit one scalar. */
    size_t start = 0, end = 0;
    for (int64_t i = 0; i <= index; ++i) {
        start = end++;
        while ((a->data[end] & 0xc0) == 0x80) ++end;
    }
    Value ch = text_value(a->type, a->data + start, end - start, 1);
    if (!ch.obj) return scalar(0);
    Value result = variant(opt_type, 0, &ch);
    release(ch);
    return result;
}

static Value combine(int type, Value x, Value y, bool push) {
    Object *a = x.obj, *b = y.obj;
    size_t n = a->len + (push ? 1 : b->len);
    if (a->data) {
        if (b->bytes > SIZE_MAX - a->bytes) return scalar(0);
        Value v = text_value(type, NULL, a->bytes + b->bytes, n);
        if (v.obj) {
            memcpy(v.obj->data, a->data, a->bytes);
            memcpy(v.obj->data + a->bytes, b->data, b->bytes);
        }
        return v;
    }
    Value v = sequence(type, n);
    if (!v.obj) return v;
    for (size_t i = 0; i < a->len; ++i) v.obj->items[i] = retain(a->items[i]);
    if (push) v.obj->items[a->len] = retain(y);
    else for (size_t i = 0; i < b->len; ++i) v.obj->items[a->len+i] = retain(b->items[i]);
    return v;
}

static Value zip_values(int type, int pair_type, Value x, Value y) {
    size_t n = x.obj->len < y.obj->len ? x.obj->len : y.obj->len;
    Value v = sequence(type, n);
    if (!v.obj) return v;
    for (size_t i = 0; i < n; ++i) {
        Value items[] = {x.obj->items[i], y.obj->items[i]};
        v.obj->items[i] = group(pair_type, 2, items);
        if (!v.obj->items[i].obj) { release(v); return scalar(0); }
    }
    return v;
}

static int ascending(const void *a, const void *b) {
    int64_t x = ((const Value *)a)->n, y = ((const Value *)b)->n;
    return (x > y) - (x < y);
}
