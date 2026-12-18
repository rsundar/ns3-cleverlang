#include <stdint.h>
#include <stdbool.h>
#include <inttypes.h>
#include <stdio.h>

extern uint64_t recoveredGraphs(void);
extern uint64_t sweep(bool);
extern uint64_t shortPaths(void);
extern uint64_t loopRuns(void);
extern uint64_t deep(void);
extern uint64_t controls(void);

// Phase 4's recorder is optional. Recovery decisions and assertions live in CleverLang.
void fault_note(uint64_t a, uint64_t b, uint64_t c, uint64_t d,
                uint64_t e, uint64_t f, uint64_t g) {
    (void)a; (void)b; (void)c; (void)d; (void)e; (void)f; (void)g;
}

int main(void) {
    printf("controls=%" PRIu64 "\n", controls());
    printf("recovery=%" PRIu64 "\n", recoveredGraphs());
    printf("static=%" PRIu64 "\n", sweep(false));
    printf("guarded=%" PRIu64 "\n", sweep(true));
    printf("paths=%" PRIu64 "\n", shortPaths());
    printf("feedback_join=%" PRIu64 "\n", loopRuns());
    printf("long_events=%" PRIu64 "\n", deep());
    return 0;
}
