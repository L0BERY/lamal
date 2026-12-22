/* Time the same native entry point as the CLI after input validation. */
#include <time.h>
static Outcome timed_compute(size_t entry, const Value *args) {
    struct timespec start, end;
    clock_gettime(CLOCK_MONOTONIC, &start);
    Outcome output = compute(entry, args);
    clock_gettime(CLOCK_MONOTONIC, &end);
    fprintf(stderr, "%" PRId64 "\n", (int64_t)(end.tv_sec-start.tv_sec)*1000000000
            + (int64_t)end.tv_nsec - (int64_t)start.tv_nsec);
    return output;
}
#define compute timed_compute
