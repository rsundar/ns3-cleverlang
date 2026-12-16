#include <inttypes.h>
#include <stdio.h>

extern uint64_t traceDigest(uint32_t seed);

int main(void) {
    for (uint32_t seed = 0; seed < 100; ++seed) {
        printf("seed=%" PRIu32 " digest=%" PRIx64 "\n", seed, traceDigest(seed));
    }
    return 0;
}
