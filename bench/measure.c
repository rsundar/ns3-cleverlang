#ifndef __APPLE__
#define _POSIX_C_SOURCE 200809L
#endif
#include "../runtime/port.h"
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/resource.h>
#include <time.h>

extern uint64_t eventBench(uint32_t count, uint32_t window, uint32_t mode, bool reserve);

typedef struct {
    uint32_t count, window, next, delivered, digest;
} workload;

static void submit(ns3_port *, workload *);

static void receive(ns3_port *port, uint64_t tick, uint32_t context, uint32_t label, void *ptr) {
    workload *w = ptr;
    if (context != label) abort();
    w->digest = w->digest * 65599u + label + (uint32_t)tick;
    if (++w->delivered == w->count) ns3_close(port);
    else if (w->next < w->count) submit(port, w);
}

static void submit(ns3_port *port, workload *w) {
    uint32_t i = w->next++;
    uint64_t delay = (i * 2654435761u) % 1000003u;
    if (!ns3_submit(port, (ns3_request){i, i, delay, receive, w, NULL})) abort();
}

static void seed(ns3_port *port, uint64_t tick, uint32_t context, uint32_t label, void *ptr) {
    (void)tick; (void)context; (void)label;
    workload *w = ptr;
    while (w->next < w->window) submit(port, w);
}

static uint64_t native(uint32_t count, uint32_t window, bool reserve) {
    workload w = {.count = count, .window = window};
    ns3_port *p = ns3_create(NS3_DEFAULT, 0);
    if (!p || (reserve && !ns3_reserve(p, window))) abort();
    if (!ns3_submit(p, (ns3_request){0, 0, 0, seed, &w, NULL})) abort();
    if (ns3_run(p) != NS3_CLOSED) abort();
    ns3_free(p);
    return ((uint64_t)w.delivered << 32) | w.digest;
}

static uint64_t nanos(void) {
    struct timespec t;
    if (clock_gettime(CLOCK_MONOTONIC, &t)) abort();
    return (uint64_t)t.tv_sec * 1000000000 + t.tv_nsec;
}

int main(int argc, char **argv) {
    if (argc != 5) return 2;
    uint32_t n = strtoul(argv[1], NULL, 10);
    uint32_t window = strtoul(argv[2], NULL, 10);
    uint32_t mode = strtoul(argv[3], NULL, 10);
    bool reserve = atoi(argv[4]) != 0;
    if (!window || window > n || mode > 4) return 2;
    uint64_t start = nanos();
    uint64_t result = mode == 4 ? native(n, window, reserve) : eventBench(n, window, mode, reserve);
    uint64_t elapsed = nanos() - start;
    struct rusage usage;
    if (getrusage(RUSAGE_SELF, &usage)) abort();
    uint64_t rss = usage.ru_maxrss;
#ifndef __APPLE__
    rss *= 1024;
#endif
    printf("%" PRIu64 " %" PRIu64 " %" PRIu64 "\n", elapsed, rss, result);
}
