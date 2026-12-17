// Single-owner test process. A script is an ordered list of absolute host
// ticks and inputs. Only the controller can change the virtual clock.
// A pipe stall, a preemption or a debugger stop consumes no virtual time.
#ifndef __APPLE__
#define _POSIX_C_SOURCE 200809L
#endif
#include <assert.h>
#include <inttypes.h>
#include <stdio.h>
#include <string.h>
#include "../../../runtime/port.h"

static uint64_t virtual_ns, previous_registered, previous_processed, previous_now;
static bool publisher, injected_failure;
#define PORT_CLOCK() virtual_ns
#define PORT_IS_OWNER(p) (!publisher)
#define PORT_YIELD true
#define PORT_FAULT(name) (injected_failure && !strcmp(#name, "BIND_FAILURE"))
// Bind the public ns3_run lifecycle to the controller's bounded loop.
// The actual hostStep, mutex decision, binding and callback paths are shared.
#define ns3Drive dstDrive
#include "../../../runtime/port.c"

#ifdef DST_CORPUS
// The Phase 1 adapter creates a fresh port per case. Advance only when
// the worker requested a timed wait. Default runs never advance host time.
void dst_prepare(uint64_t id) { (void)id; }
#else
enum { POLL, PAUSE, RESUME, CLOSE, FAIL_BIND };
enum { SKIP, ACCEPT, FULL, REJECT };
enum { MAX_STEPS = 4096 };
typedef struct {
    uint32_t label;
    uint64_t child;
    bool called, released;
} event;
static event events[2 * MAX_STEPS + 1];
static uint32_t step_count, publication, delivered, releases, accepted;
static void release(void *payload) {
    event *e = payload;
    assert(!e->released);
    e->released = true;
    ++releases;
}
static void invoke(ns3_port *p, uint64_t tick, uint32_t context, uint32_t label, void *payload) {
    event *e = payload;
    assert(!e->called && !e->released && e->label == label && tick == p->now);
    assert(context == label + 100 && !delivered);
    delivered = label;
    e->called = true;
    if (e->child != UINT64_MAX) {
        uint32_t uid = label + MAX_STEPS;
        assert(uid <= 2 * MAX_STEPS);
        event *child = &events[uid];
        *child = (event){uid, UINT64_MAX, false, false};
        bool ok = ns3_submit(p, (ns3_request){uid + 100, uid, e->child, invoke, child, release});
        if (ok) ++accepted;
        else assert(e->child > INT64_MAX - tick);
    }
}

static void invalid(const char *reason) {
    fprintf(stderr, "invalid step %u: %s\n", step_count, reason);
    exit(2);
}

void dst_prepare(uint64_t id) {
    ns3_port *p = from_id(id);
    uint64_t tick, delay, child;
    unsigned control;
    ++step_count;
    if (scanf("%" SCNu64 "%u%" SCNu64 "%" SCNu64, &tick, &control, &delay, &child) != 4)
        invalid("incomplete script");
    if (tick < virtual_ns || tick > INT64_MAX) invalid("virtual time");
    virtual_ns = tick;
    if (control == PAUSE) ns3_pause(p);
    else if (control == RESUME) ns3_resume(p);
    else if (control == CLOSE) ns3_close(p);
    else if (control != POLL && control != FAIL_BIND) invalid("control");
    injected_failure = control == FAIL_BIND;
    publication = SKIP;
    delivered = 0;
    if (delay != UINT64_MAX) {
        // A publisher must yield instead of waiting on a full mailbox.
        bool full = !p->closed && p->mailbox.invoke;
        event *e = &events[step_count];
        *e = (event){step_count, child, false, false};
        publisher = true;
        bool ok = ns3_submit(p, (ns3_request){step_count + 100, step_count, delay, invoke, e, release});
        publisher = false;
        assert(!full || !ok);
        publication = ok ? ACCEPT : full ? FULL : REJECT;
        if (ok) ++accepted;
    } else if (child != UINT64_MAX) invalid("child without parent");
}
#endif

void dst_observe(uint64_t id, uint32_t choice, uint64_t now, uint64_t registered,
                 uint64_t processed, bool admitted, uint64_t head, uint32_t uid) {
    ns3_port *p = from_id(id);
    assert(registered == previous_registered + (choice == TAKE));
    assert(processed == previous_processed + (choice == DISPATCH));
    assert(registered >= processed && (registered == processed) == (head == UINT64_MAX));
    assert((uid == 0) == (head == UINT64_MAX));
    assert(now >= previous_now && head >= now);
    assert(choice == DISPATCH ? now == p->now : now == previous_now);
    assert(choice != TIMED || (head != UINT64_MAX && head > virtual_ns));
    assert(choice != DISPATCH || p->mode == NS3_DEFAULT || now <= virtual_ns);
    previous_registered = registered;
    previous_processed = processed;
    previous_now = now;
#ifdef DST_CORPUS
    (void)admitted;
    assert(choice != PARK);
    if (choice == TIMED) virtual_ns = head;
    if (choice == CLOSED) virtual_ns = previous_registered = previous_processed = previous_now = 0;
#else
    printf("%" PRIu64 " %u %u %" PRIu64 " %" PRIu64 " %" PRIu64
           " %u %" PRIu64 " %u %u %u %u %u\n",
           virtual_ns, publication, choice, now, registered, processed, admitted, head, uid,
           delivered, accepted, releases, (unsigned)(p->mailbox.invoke != NULL));
#endif
}

#ifndef DST_CORPUS
int main(void) {
    unsigned mode;
    uint64_t limit;
    while (scanf("%u%" SCNu64, &mode, &limit) == 2) {
        if (mode > NS3_HARD_LIMIT) invalid("mode");
        step_count = releases = accepted = 0;
        virtual_ns = previous_registered = previous_processed = previous_now = 0;
        ns3_port *p = ns3_create((ns3_mode)mode, limit);
        assert(p);
        ns3_result result = ns3_run(p);
        if (result == NS3_BUSY) invalid("poll budget");
        ns3_free(p);
        assert(releases == accepted);
        printf("end %u %u\n", result, releases);
    }
    return ferror(stdin) || ferror(stdout) || !feof(stdin);
}
#endif
