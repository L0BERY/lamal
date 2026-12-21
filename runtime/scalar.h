/* Embedded in each translation unit. All scalar operands fit in int32_t,
   so even their product fits in int64_t before the range check. */
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef struct {
    int64_t value;
    const char *code;
    const char *diagnostic;
} Outcome;

static void print_value(FILE *stream, int64_t value, int boolean) {
    if (boolean) fputs(value ? "true" : "false", stream);
    else fprintf(stream, "%" PRId64, value);
}

#if P_TEST
static void print_outcome(Outcome result, int boolean) {
    if (result.code) {
        fprintf(stderr, "{\"error\":\"%s\"}", result.code);
    } else {
        fputs("{\"value\":", stderr);
        print_value(stderr, result.value, boolean);
        fputc('}', stderr);
    }
}

static int matches(Outcome got, Outcome expected, int boolean, const char *prefix) {
    if (expected.code ? got.code && !strcmp(got.code, expected.code)
                      : !got.code && got.value == expected.value) return 1;
    fputs(prefix, stderr);
    fputs(",\"exp\":", stderr);
    print_outcome(expected, boolean);
    fputs(",\"got\":", stderr);
    print_outcome(got, boolean);
    fputs("}\n", stderr);
    return 0;
}
#else
/* The only accepted input is an array of exactly N scalar literals.
   One character of lookahead suffices. Do not rely on process locale. */
static int skip_space(int c) {
    while (c == ' ' || c == '\n' || c == '\r' || c == '\t') c = getchar();
    return c;
}

static int read_scalar(int *next, int boolean, int64_t *out) {
    int c = *next;
    if (boolean) {
        *out = c == 't';
        const char *word = *out ? "true" : "false";
        while (*word) {
            if (c != *word++) return 0;
            c = getchar();
        }
    } else {
        int negative = c == '-';
        if (negative) c = getchar();
        if (c < '0' || c > '9' || (negative && c == '0')) return 0;
        int64_t value = 0;
        if (c == '0') {
            c = getchar();
        } else {
            do {
                value = value * 10 + (c - '0');
                if (value > (int64_t)INT32_MAX + negative) return 0;
                c = getchar();
            } while (c >= '0' && c <= '9');
        }
        *out = negative ? -value : value;
    }
    *next = skip_space(c);
    return 1;
}

static int read_args(int64_t *args, const char *types, size_t *bad) {
    if (skip_space(getchar()) != '[') return 0;
    int c = skip_space(getchar());
    for (size_t i = 0; types[i]; ++i) {
        *bad = i;
        if (i) {
            if (c != ',') return 0;
            c = skip_space(getchar());
        }
        if (!read_scalar(&c, types[i] == 'b', &args[i])) return 0;
    }
    *bad = SIZE_MAX;
    return c == ']' && skip_space(getchar()) == EOF && !ferror(stdin);
}

static int input_failure(size_t bad) {
    fputs("{\"v\":1,\"phase\":\"input\",\"code\":\"E_INPUT\",\"file\":\"\","
          "\"line\":0,\"col\":0,\"start\":0,\"end\":0", stderr);
    if (bad != SIZE_MAX) fprintf(stderr, ",\"path\":\"/%zu\"", bad);
    fputs("}\n", stderr);
    return 3;
}
#endif
