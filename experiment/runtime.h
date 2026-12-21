/* Values are kept in int64_t so a binary operation on two i32 values
   never overflows C's signed integer type before the range check. */
#include <errno.h>
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static _Noreturn void fail(const char *code, int line) {
    fprintf(stderr, "{\"code\":\"%s\",\"line\":%d}\n", code, line);
    exit(1);
}

static void check_test(int64_t got, int64_t expected, int boolean, int line) {
    if (got == expected) return;
    fprintf(stderr, "{\"code\":\"E_TEST\",\"line\":%d,", line);
    if (boolean)
        fprintf(stderr, "\"exp\":%s,\"got\":%s}\n",
                expected ? "true" : "false", got ? "true" : "false");
    else
        fprintf(stderr, "\"exp\":%" PRId64 ",\"got\":%" PRId64 "}\n", expected, got);
    exit(1);
}

static int64_t checked(int64_t x) {
    if (x < INT32_MIN || x > INT32_MAX) fail("E_ARITH", 0);
    return x;
}

static int64_t divide(int64_t x, int64_t y) {
    if (!y) fail("E_ARITH", 0);
    return checked(x / y);
}

static int64_t low(int64_t x, int64_t y) { return x < y ? x : y; }
static int64_t high(int64_t x, int64_t y) { return x > y ? x : y; }

static int64_t read_arg(const char *text, int boolean) {
    if (boolean) {
        if (!strcmp(text, "true")) return 1;
        if (!strcmp(text, "false")) return 0;
        fail("E_ARG", 0);
    }
    char *end;
    errno = 0;
    intmax_t n = strtoimax(text, &end, 10);
    if (errno || end == text || *end || n < INT32_MIN || n > INT32_MAX)
        fail("E_ARG", 0);
    return n;
}
