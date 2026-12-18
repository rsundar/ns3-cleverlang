// Batch I/O only. All decisions, clocks, dispatch and checking run in CleverLang.
#include <inttypes.h>
#include <stdio.h>
#include <string.h>

extern uint64_t recoveryReplay(void);
extern uint64_t runFault(uint32_t, uint32_t, uint64_t, uint32_t, uint32_t,
                         uint32_t, uint64_t, uint64_t, uint64_t);

static int verbose;
static uint64_t digest, summary[6], clock_at_end;

void fault_note(uint64_t now, uint64_t round, uint64_t tick, uint64_t op,
                uint64_t a, uint64_t b, uint64_t c) {
    uint64_t row[] = {now, round, tick, op, a, b, c};
    for (int i = 0; i < 7; i++) {
        digest = (digest ^ row[i]) * UINT64_C(1099511628211);
        if (verbose) printf("%" PRIu64 "%c", row[i], i == 6 ? '\n' : ' ');
    }
    if (op == 50 || op == 51) {
        clock_at_end = now;
        memcpy(summary + (op - 50) * 3, row + 4, 3 * sizeof(uint64_t));
    }
}

int main(int argc, char **argv) {
    if (argc == 2 && strcmp(argv[1], "graph") == 0) {
        printf("%" PRIu64 "\n", recoveryReplay());
        return 0;
    }
    verbose = argc == 2 && strcmp(argv[1], "trace") == 0;
    uint32_t profile, seed, placement, schedule, faults;
    uint64_t width, flags, mutant, limit;
    int n;
    while ((n = scanf("%" SCNu32 "%" SCNu32 "%" SCNu64 "%" SCNu32 "%" SCNu32
                      "%" SCNu32 "%" SCNu64 "%" SCNu64 "%" SCNu64,
                      &profile, &seed, &width, &placement, &schedule, &faults,
                      &flags, &mutant, &limit)) == 9) {
        digest = UINT64_C(14695981039346656037);
        memset(summary, 0, sizeof(summary));
        clock_at_end = 0;
        uint64_t result = runFault(profile, seed, width, placement, schedule,
                                   faults, flags, mutant, limit);
        printf("end %" PRIu64 " %" PRIu64 " %" PRIu64, result, digest, clock_at_end);
        for (int i = 0; i < 6; i++) printf(" %" PRIu64, summary[i]);
        putchar('\n');
    }
    return n == EOF ? 0 : 2;
}
