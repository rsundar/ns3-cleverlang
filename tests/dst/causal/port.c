// Test bridge to the public pthread runtime. Only the generated program
// drives submission. Expected observations are consulted after execution.
#include "../../../runtime/port.h"
#include <assert.h>
#include <inttypes.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

extern uint64_t stress(uint32_t, uint64_t, uint64_t);
extern uint64_t portValue(uint64_t, uint64_t, uint64_t, uint64_t);
extern bool portGuard(uint64_t, uint64_t, uint64_t, uint64_t);

enum { LIMIT = 4096, LABELS = 64, EDGES = 128 };
typedef struct { uint64_t ctx, scale, bias; } rule;
typedef struct { uint64_t src, dst, delay, offset, guard, arg; } edge;
typedef struct { uint64_t tick, label, payload; } root;
typedef struct { uint64_t value, previous, visits; } cell;
typedef struct {
    uint64_t parent, ordinal, tick, label, payload, previous, visit, prior,
             value, children, context, depth;
} row;
typedef struct { row event; bool invoked, released; } binding;

static struct {
    rule rules[LABELS];
    edge edges[EDGES];
    root roots[LABELS];
    cell cells[LABELS];
    row expected[LIMIT];
    binding actual[LIMIT];
    uint64_t roots_n, edges_n, expected_n, submitted, delivered, released;
    uint64_t last_tick, last_rank, digest, summary[9];
} state;
static uint32_t seed;
static uint64_t mode, mutant;
static bool trace;

void fault_note(uint64_t x, uint64_t y, uint64_t z, uint64_t op,
                uint64_t a, uint64_t b, uint64_t c) {
    uint64_t fields[] = {x, y, z, op, a, b, c};
    for (size_t i = 0; i < 7; ++i) {
        // The transport selector is the only intentional difference
        // between the two replays of schedule 1.
        if (op != 51 || i != 2)
            state.digest = (state.digest ^ fields[i]) * UINT64_C(1099511628211);
        if (trace) printf("%" PRIu64 "%c", fields[i], i == 6 ? '\n' : ' ');
    }
    switch (op) {
    case 60:
        assert(x < LABELS);
        state.cells[x] = (cell){a, UINT64_MAX, 0};
        break;
    case 61:
        assert(x < LABELS && a < LABELS);
        state.rules[x] = (rule){a, b, c};
        break;
    case 62:
        assert(state.edges_n < EDGES && x < LABELS && y < LABELS);
        state.edges[state.edges_n++] = (edge){x, y, z, a, b, c};
        break;
    case 63:
        assert(x == state.roots_n && x < LABELS && b < LABELS);
        state.roots[state.roots_n++] = (root){a, b, c};
        break;
    case 64:
        assert(x == state.expected_n && x < LIMIT);
        state.expected[state.expected_n++] = (row){
            .parent=y, .ordinal=z, .tick=a, .label=b, .payload=c};
        break;
    case 65:
        assert(x < state.expected_n);
        state.expected[x].previous = y;
        state.expected[x].visit = z;
        state.expected[x].prior = a;
        state.expected[x].value = b;
        state.expected[x].children = c;
        break;
    case 66:
        assert(x < state.expected_n);
        state.expected[x].context = y;
        state.expected[x].depth = z;
        break;
    case 50:
        state.summary[0] = x; state.summary[1] = y; state.summary[2] = z;
        state.summary[3] = a; state.summary[4] = b; state.summary[5] = c;
        break;
    case 51:
        state.summary[6] = x; state.summary[7] = y; state.summary[8] = z;
        break;
    }
}

static void release(void *arg) {
    binding *item = arg;
    assert(item->invoked && !item->released);
    item->released = true;
    ++state.released;
}

static void invoke(ns3_port *, uint64_t, uint32_t, uint32_t, void *);

static void submit(ns3_port *p, uint64_t parent, uint64_t ordinal, uint64_t delay,
                   uint64_t label, uint64_t payload) {
    assert(state.submitted < LIMIT && label < LABELS);
    binding *item = &state.actual[state.submitted++];
    item->event = (row){.parent=parent, .ordinal=ordinal, .payload=payload};
    ns3_request request = {state.rules[label].ctx, label, delay, invoke, item, release};
    if (!ns3_submit(p, request)) abort();
}

static void invoke(ns3_port *p, uint64_t tick, uint32_t context, uint32_t label, void *arg) {
    binding *item = arg;
    uint64_t rank = item - state.actual;
    assert(!item->invoked && !item->released && label < LABELS && context < LABELS);
    assert(!state.delivered || tick > state.last_tick ||
           (tick == state.last_tick && rank > state.last_rank));
    state.last_tick = tick;
    state.last_rank = rank;
    item->invoked = true;
    row *r = &item->event;
    cell *local = &state.cells[context];
    rule rule_at = state.rules[label];
    r->tick = tick; r->context = context; r->label = label;
    r->previous = local->previous;
    r->visit = ++local->visits;
    r->prior = local->value;
    local->previous = rank;
    local->value = r->value = portValue(r->prior, rule_at.scale, rule_at.bias, r->payload);
    if (r->parent != UINT64_MAX && state.actual[r->parent].event.tick == tick)
        r->depth = state.actual[r->parent].event.depth + 1;
    for (uint64_t i = 0; i < state.edges_n; ++i) {
        edge e = state.edges[i];
        if (e.src == label && portGuard(e.guard, e.arg, r->value, r->visit))
            submit(p, rank, r->children++, e.delay, e.dst, r->value + e.offset);
    }
    if (++state.delivered == state.submitted) ns3_close(p);
}

static void bootstrap(ns3_port *p, uint64_t tick, uint32_t ctx, uint32_t label, void *arg) {
    assert(!tick && !ctx && !label && !arg && state.roots_n);
    for (uint64_t i = 0; i < state.roots_n; ++i) {
        root r = state.roots[i];
        if (mutant == 11 && !i) r.payload ^= 1;
        submit(p, UINT64_MAX, i, r.tick, r.label, r.payload);
    }
}

static void *owner(void *port) {
    if (ns3_run(port) != NS3_CLOSED) abort();
    return NULL;
}

static bool native_run(void) {
    ns3_port *p = ns3_create(NS3_DEFAULT, 0);
    pthread_t thread;
    if (!p || pthread_create(&thread, NULL, owner, p) ||
        !ns3_submit(p, (ns3_request){.invoke=bootstrap}) || pthread_join(thread, NULL)) abort();
    ns3_free(p);
    if (state.delivered != state.expected_n || state.submitted != state.delivered ||
        state.released != state.delivered) return false;
    for (uint64_t i = 0; i < state.delivered; ++i) {
        if (memcmp(&state.expected[i], &state.actual[i].event, sizeof(row))) {
            if (mutant != 11) fprintf(stderr, "Native mismatch at rank %" PRIu64 "\n", i);
            return false;
        }
    }
    return true;
}

int main(int argc, char **argv) {
    trace = argc == 2 && !strcmp(argv[1], "trace");
    int fields;
    while ((fields = scanf("%" SCNu32 " %" SCNu64 " %" SCNu64, &seed, &mode, &mutant)) == 3) {
        memset(&state, 0, sizeof state);
        state.digest = UINT64_C(14695981039346656037);
        uint64_t status = stress(seed, mode, mutant);
        if (!status && !native_run()) status = 13;
        printf("end %" PRIu32 " %" PRIu64 " %" PRIu64 " %" PRIu64 " %" PRIu64,
               seed, mode, mutant, status, state.digest);
        for (size_t i = 0; i < 9; ++i) printf(" %" PRIu64, state.summary[i]);
        putchar('\n');
        fflush(stdout);
    }
    return fields == EOF ? 0 : 2;
}
