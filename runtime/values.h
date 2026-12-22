/* C11 support for native lamal values. Each slot and each container element owns
   one reference. Helpers borrow arguments and return an owned value. */
#include <inttypes.h>
#include <float.h>
#include <math.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

_Static_assert(FLT_RADIX == 2 && FLT_MANT_DIG == 24 && DBL_MANT_DIG == 53 &&
               FLT_MAX_EXP == 128 && DBL_MAX_EXP == 1024 && FLT_EVAL_METHOD == 0,
               "lamal requires native binary32 and binary64 arithmetic");

enum Kind { K_INT, K_I64, K_U8, K_U32, K_U64, K_F32, K_F64, K_BOOL, K_RANGE, K_STR, K_BYTES,
            K_OPT, K_RES, K_PAIR, K_RECORD, K_ARRAY, K_VEC, K_TUPLE, K_ENUM, K_DICT, K_SET };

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
typedef struct {
    union { int64_t n; uint64_t u; double f; };
    Object *obj;
} Value;
struct Object {
    size_t refs, len, bytes;
    int type;
    Value *items;
    int32_t *ints;
    uint8_t *octets;
    unsigned char *data;
};

typedef struct {
    Value value;
    const char *code;
    const char *diagnostic;
} Outcome;

static Value scalar(int64_t n) { return (Value){.n = n}; }
static Value unsigned_scalar(uint64_t u) { return (Value){.u = u}; }
static Value real_scalar(double f) { return (Value){.f = f == 0 ? 0.0 : f}; }

static bool is_unsigned(enum Kind k) {
    return k == K_U8 || k == K_U32 || k == K_U64;
}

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
    free(obj->ints);
    free(obj->octets);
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
    return (Value){.obj = p};
}

static bool packed(int type);
static bool byte_type(int type);

static Value item_at(const Object *xs, size_t i) {
    if (xs->octets) return unsigned_scalar(xs->octets[i]);
    return xs->ints ? scalar(xs->ints[i]) : xs->items[i];
}

/* Initialize one fresh slot, transferring ownership to the container. */
static void put_item(Object *xs, size_t i, Value owned) {
    if (xs->octets) xs->octets[i] = (uint8_t)owned.u;
    else if (xs->ints) xs->ints[i] = (int32_t)owned.n;
    else xs->items[i] = owned;
}

static Value sequence(int type, size_t count) {
    if (count > INT32_MAX || count > SIZE_MAX / sizeof(Value)) return scalar(0);
    Value v = object(type);
    if (!v.obj) return v;
    if (count && byte_type(type)) {
        v.obj->octets = malloc(count);
        if (!v.obj->octets) { release(v); return scalar(0); }
    } else if (count && packed(type)) {
        v.obj->ints = malloc(count * sizeof(int32_t));
        if (!v.obj->ints) { release(v); return scalar(0); }
    } else if (count && !(v.obj->items = calloc(count, sizeof(Value)))) {
        release(v);
        return scalar(0);
    }
    v.obj->len = count;
    return v;
}

static Value byte_value(int type, const char *data, size_t count) {
    Value v = sequence(type, count);
    if (v.obj && count) memcpy(v.obj->octets, data, count);
    return v;
}

static Value copy_sequence(int type, const Object *source) {
    Value v = sequence(type, source->len);
    if (!v.obj) return v;
    if (source->ints && v.obj->ints)
        memcpy(v.obj->ints, source->ints, source->len * sizeof(int32_t));
    else for (size_t i = 0; i < source->len; ++i)
        put_item(v.obj, i, retain(item_at(source, i)));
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

static enum Kind kind_of(int type);
static bool equal(Value x, Value y);

static Value entry_key(const Object *xs, Value entry) {
    return kind_of(xs->type) == K_DICT ? entry.obj->items[0] : entry;
}

/* The logical length is also the insertion position for a missing key. */
static size_t position(const Object *xs, Value key) {
    for (size_t i = 0; i < xs->len; ++i)
        if (equal(entry_key(xs, xs->items[i]), key)) return i;
    return xs->len;
}

/* Only for literals with preallocated storage and no aliases. */
static void add_entry(Object *xs, Value entry) {
    size_t i = position(xs, entry_key(xs, entry));
    if (i == xs->len) xs->items[xs->len++] = retain(entry);
    else if (kind_of(xs->type) == K_DICT) move_to(&xs->items[i], retain(entry));
}

/* NULL removes an entry. Operations on existing values never mutate them. */
static Value change_entry(Value x, size_t i, const Value *entry) {
    Object *xs = x.obj;
    bool found = i < xs->len;
    if ((!entry && !found) || (entry && found && kind_of(xs->type) == K_SET))
        return retain(x);
    size_t count = entry ? xs->len + !found : xs->len - 1;
    Value result = sequence(xs->type, count);
    if (!result.obj) return result;
    for (size_t j = 0; j < count; ++j) {
        Value item = entry && j == i ? *entry : xs->items[j + (!entry && j >= i)];
        result.obj->items[j] = retain(item);
    }
    return result;
}

static bool equal(Value x, Value y) {
    if (x.n != y.n) return false;
    Object *a = x.obj, *b = y.obj;
    if (a == b) return true;
    if (!a || !b || a->type != b->type || a->len != b->len) return false;
    if (a->octets && a->len) return !memcmp(a->octets, b->octets, a->len);
    if (a->ints && a->len) return !memcmp(a->ints, b->ints, a->len * sizeof(int32_t));
    if (a->data) return a->bytes == b->bytes && !memcmp(a->data, b->data, a->bytes);
    enum Kind kind = kind_of(a->type);
    if (kind == K_SET || kind == K_DICT) {
        for (size_t i = 0; i < a->len; ++i) {
            size_t j = position(b, entry_key(a, a->items[i]));
            if (j == b->len) return false;
            if (kind == K_DICT && !equal(a->items[i].obj->items[1], b->items[j].obj->items[1]))
                return false;
        }
        return true;
    }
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
    if (!a->data) {
        Value selected = item_at(a, (size_t)index);
        return variant(opt_type, 0, &selected);
    }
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
    if (v.obj->octets) {
        if (a->len) memcpy(v.obj->octets, a->octets, a->len);
        if (push) v.obj->octets[a->len] = (uint8_t)y.u;
        else if (b->len) memcpy(v.obj->octets + a->len, b->octets, b->len);
        return v;
    }
    if (v.obj->ints) {
        if (a->len) memcpy(v.obj->ints, a->ints, a->len * sizeof(int32_t));
        if (push) v.obj->ints[a->len] = (int32_t)y.n;
        else if (b->len) memcpy(v.obj->ints + a->len, b->ints, b->len * sizeof(int32_t));
        return v;
    }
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
        Value items[] = {item_at(x.obj, i), item_at(y.obj, i)};
        v.obj->items[i] = group(pair_type, 2, items);
        if (!v.obj->items[i].obj) { release(v); return scalar(0); }
    }
    return v;
}

static int ascending(const void *a, const void *b) {
    int64_t x = ((const Value *)a)->n, y = ((const Value *)b)->n;
    return (x > y) - (x < y);
}

static int ascending_unsigned(const void *a, const void *b) {
    uint64_t x = ((const Value *)a)->u, y = ((const Value *)b)->u;
    return (x > y) - (x < y);
}

static int ascending_real(const void *a, const void *b) {
    double x = ((const Value *)a)->f, y = ((const Value *)b)->f;
    return (x > y) - (x < y);
}

static int ascending_int(const void *a, const void *b) {
    int32_t x = *(const int32_t *)a, y = *(const int32_t *)b;
    return (x > y) - (x < y);
}

/* The caller owns a fresh copy. A failed scratch allocation leaves it intact. */
static bool sort_numbers(Object *xs, enum Kind kind) {
    size_t n = xs->len;
    if (n < 2) return true;
    if (!xs->ints) {
        qsort(xs->items, n, sizeof(Value), kind == K_F32 || kind == K_F64 ? ascending_real :
              is_unsigned(kind) ? ascending_unsigned : ascending);
        return true;
    }
    int32_t *a = xs->ints;
    if (n < 256) {
        qsort(a, n, sizeof(int32_t), ascending_int);
        return true;
    }
    int32_t lo = a[0], hi = a[0];
    for (size_t i = 1; i < n; ++i) {
        if (a[i] < lo) lo = a[i];
        if (a[i] > hi) hi = a[i];
    }
    int64_t span = (int64_t)hi - lo + 1;
    if (span <= 65536 && (size_t)span <= n) {
        uint32_t *counts = calloc((size_t)span, sizeof(*counts));
        if (!counts) return false;
        for (size_t i = 0; i < n; ++i) ++counts[a[i] - lo];
        size_t pos = 0;
        for (int32_t i = 0; i < span; ++i)
            for (uint32_t j = 0; j < counts[i]; ++j) a[pos++] = lo + i;
        free(counts);
        return true;
    }
    /* Four stable byte passes. Flip the sign bit to order signed integers. */
    int32_t *tmp = malloc(n * sizeof(*tmp));
    if (!tmp) return false;
    for (unsigned shift = 0; shift < 32; shift += 8) {
        size_t next[256] = {0};
        unsigned sign = shift == 24 ? 128 : 0;
        for (size_t i = 0; i < n; ++i) ++next[(((uint32_t)a[i] >> shift) & 255) ^ sign];
        size_t pos = 0;
        for (size_t i = 0; i < 256; ++i) {
            size_t count = next[i];
            next[i] = pos;
            pos += count;
        }
        for (size_t i = 0; i < n; ++i)
            tmp[next[(((uint32_t)a[i] >> shift) & 255) ^ sign]++] = a[i];
        int32_t *swap = a;
        a = tmp;
        tmp = swap;
    }
    free(tmp);
    return true;
}

static bool accumulate(Value *total, Value item, enum Kind kind) {
    if (kind == K_F32 || kind == K_F64) {
        double sum = kind == K_F32 ? (float)total->f + (float)item.f : total->f + item.f;
        if (!isfinite(sum)) return false;
        *total = real_scalar(sum);
        return true;
    }
    if (is_unsigned(kind)) {
        if (__builtin_add_overflow(total->u, item.u, &total->u)) return false;
        if (kind == K_U8) return total->u <= UINT8_MAX;
        if (kind == K_U32) return total->u <= UINT32_MAX;
        return true;
    }
    if (__builtin_add_overflow(total->n, item.n, &total->n)) return false;
    return kind == K_I64 || (total->n >= INT32_MIN && total->n <= INT32_MAX);
}

static bool checked_sum(const Object *xs, enum Kind kind, Value *out) {
    if (xs->ints) {
        int32_t total = 0;
        for (size_t i = 0; i < xs->len; ++i)
            if (__builtin_add_overflow(total, xs->ints[i], &total)) return false;
        *out = scalar(total);
        return true;
    }
    *out = kind == K_F32 || kind == K_F64 ? real_scalar(0) :
           is_unsigned(kind) ? unsigned_scalar(0) : scalar(0);
    for (size_t i = 0; i < xs->len; ++i)
        if (!accumulate(out, xs->items[i], kind)) return false;
    return true;
}
