// Adapter for the public pthread library. No access to scheduler internals.
// Rank records successful submission order within this closed workload.
#include "../../runtime/port.h"
#include <assert.h>
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

extern bool dstVerify(uint32_t profile, uint32_t seed, bool native);
enum { PACKETS = 32, EVENTS = 3 * PACKETS, FIELDS = 8 };

typedef struct {
    uint64_t start, flight, service;
    uint32_t dest, payload;
} packet;

typedef struct {
    uint32_t label, rank, payload;
    bool invoked, released;
} binding;

static struct {
    packet inputs[PACKETS];
    binding actions[EVENTS];
    uint32_t slots[3], count, submitted, delivered, released;
    uint64_t rows[EVENTS][FIELDS];
} run;

static uint32_t profile, seed;
static const char *mutation;

void dst_input(uint64_t start, uint64_t flight, uint64_t service, uint32_t dest, uint32_t payload) {
    assert(run.count < PACKETS && dest < 3);
    run.inputs[run.count++] = (packet){start, flight, service, dest, payload};
}

static void release(void *payload) {
    binding *b = payload;
    assert(b->invoked && !b->released);
    b->released = true;
    run.released++;
}

static void callback(ns3_port *, uint64_t, uint32_t, uint32_t, void *);

static void submit(ns3_port *p, uint32_t label, uint32_t context, uint64_t delay) {
    assert(run.submitted < EVENTS && label / 3 < run.count);
    binding *b = &run.actions[run.submitted];
    *b = (binding){label, run.submitted, run.inputs[label / 3].payload, false, false};
    // Alter the actual submission after the handler computes its target.
    // This changes which packet wins the slot in the unmodified runtime.
    if (mutation && !strcmp(mutation, "delay") && label == 1) ++delay;
    bool ok = ns3_submit(p, (ns3_request){context, label, delay, callback, b, release});
    assert(ok);
    run.submitted++;
}

static void bootstrap(ns3_port *p, uint64_t tick, uint32_t context, uint32_t label, void *payload) {
    assert(!tick && !context && !label && !payload && run.count);
    for (uint32_t i = 0; i < run.count; ++i) submit(p, 3 * i, 3 + i, run.inputs[i].start);
}

static void callback(ns3_port *p, uint64_t tick, uint32_t context, uint32_t label, void *payload) {
    binding *b = payload;
    assert(b->label == label && !b->invoked && !b->released && run.delivered < run.submitted);
    b->invoked = true;
    uint32_t id = label / 3;
    packet input = run.inputs[id];
    uint32_t *slot = &run.slots[input.dest];
    uint32_t prior = *slot;
    uint64_t child = UINT64_MAX;
    switch (label % 3) {
    case 0:
        child = tick + input.flight;
        submit(p, label + 1, input.dest, input.flight);
        break;
    case 1:
        if (!prior) {
            *slot = id + 1;
            child = tick + input.service;
            submit(p, label + 1, input.dest, input.service);
        }
        break;
    case 2:
        assert(prior == id + 1);
        *slot = 0;
        break;
    }
    uint64_t row[FIELDS] = {tick, label, b->rank, context, b->payload, prior, *slot, child};
    memcpy(run.rows[run.delivered++], row, sizeof row);
    if (run.delivered == run.submitted) ns3_close(p);
}

#ifndef DST_PORT_MODE
#define DST_PORT_MODE NS3_DEFAULT
#endif

uint64_t dst_execute(void) {
    ns3_port *p = ns3_create(DST_PORT_MODE, 0);
    assert(p);
    bool accepted = ns3_submit(p, (ns3_request){.invoke = bootstrap});
    assert(accepted);
    ns3_result result = ns3_run(p);
    assert(result == NS3_CLOSED);
    ns3_free(p);
    assert(run.delivered == run.submitted && run.released == run.submitted);
    if (mutation && !strcmp(mutation, "delay")) return run.delivered;
    // Corrupt genuine observations only after running the real runtime.
    if (mutation) {
        assert(profile == 0 && run.delivered == 5);
        if (!strcmp(mutation, "swap")) {
            uint64_t tmp[FIELDS];
            memcpy(tmp, run.rows[2], sizeof tmp);
            memcpy(run.rows[2], run.rows[3], sizeof tmp);
            memcpy(run.rows[3], tmp, sizeof tmp);
        } else if (!strcmp(mutation, "truncate")) return 4;
        else if (!strcmp(mutation, "duplicate")) memcpy(run.rows[5], run.rows[4], sizeof run.rows[4]);
        else {
            assert(strlen(mutation) == 1 && *mutation >= '0' && *mutation <= '7');
            run.rows[2][*mutation - '0'] ^= 1;
        }
    }
    return run.delivered + (mutation && !strcmp(mutation, "duplicate"));
}

uint64_t dst_read(uint64_t index, uint32_t field) {
    assert(index < EVENTS && field < FIELDS);
    assert(field == 0 || field == 7 || run.rows[index][field] <= UINT32_MAX);
    return run.rows[index][field];
}

void dst_write(uint64_t tick, uint32_t label, uint32_t rank, uint32_t context,
               uint32_t payload, uint32_t prior, uint32_t after, uint64_t child) {
    printf("%" PRIu64 " %u %u %u %u %u %u %" PRIu64 "\n",
           tick, label, rank, context, payload, prior, after, child);
}

void dst_fail(uint32_t reason, uint64_t index, uint64_t expected, uint64_t actual) {
    fprintf(stderr, "profile=%u seed=%u reason=%u index=%" PRIu64
                    " expected=%" PRIu64 " actual=%" PRIu64 "\n",
            profile, seed, reason, index, expected, actual);
}

int main(int argc, char **argv) {
    if (argc != 2 && argc != 3) return 2;
    bool native = !strcmp(argv[1], "native");
    if (!native && strcmp(argv[1], "serial")) return 2;
    if (argc == 3) mutation = argv[2];
    while (scanf("%" SCNu32 " %" SCNu32, &profile, &seed) == 2) {
        memset(&run, 0, sizeof run);
        printf("profile=%u seed=%u\n", profile, seed);
        if (!dstVerify(profile, seed, native)) {
            fprintf(stderr, "verification failed in %s profile=%u seed=%u\n", argv[1], profile, seed);
            return 1;
        }
    }
    return ferror(stdin) || ferror(stdout);
}
