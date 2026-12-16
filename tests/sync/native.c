// Compile the real host with deterministic barriers and optional fault injection.
// The ordinary build of port.c compiles these hooks away.
#include "../../runtime/port.h"
#include <assert.h>
#include <stdatomic.h>
#include <stdio.h>
#include <string.h>

enum point { BEFORE_CHECK, OWNER_WAIT, SENDER_WAIT };
enum failure { NORMAL, SKIP_RECHECK, DROP_SIGNAL, STRAND_SENDER, STRAND_OWNER, BIND_FAILURE };
static enum failure fault;
static bool fake_time;
static _Atomic uint64_t clock_ns;
static void barrier(ns3_port *, enum point);
#define PORT_HOOK(p, where) barrier(p, where)
#define PORT_FAULT(which) (fault == (which))
#define PORT_CLOCK() (fake_time ? atomic_load(&clock_ns) : monotonic_ns())
#include "../../runtime/port.c"

static pthread_cond_t observed = PTHREAD_COND_INITIALIZER;
static unsigned waits, senders;
static bool gate, arming, released;
static unsigned calls, releases;
static ns3_result result;

static void barrier(ns3_port *p, enum point where) {
    if (where == OWNER_WAIT) ++waits;
    if (where == SENDER_WAIT) ++senders;
    if (where == BEFORE_CHECK && gate && !released) {
        arming = true;
        checked(pthread_cond_broadcast(&observed));
        while (!released) checked(pthread_cond_wait(&observed, &p->mutex));
    }
    checked(pthread_cond_broadcast(&observed));
}

static void wait_for(ns3_port *p, unsigned count) {
    checked(pthread_mutex_lock(&p->mutex));
    while (waits < count) checked(pthread_cond_wait(&observed, &p->mutex));
    checked(pthread_mutex_unlock(&p->mutex));
}

static void advance_clock(ns3_port *p, uint64_t tick) {
    checked(pthread_mutex_lock(&p->mutex));
    atomic_store(&clock_ns, tick);
    checked(pthread_cond_signal(&p->readable));
    checked(pthread_mutex_unlock(&p->mutex));
}

static void *owner(void *p) {
    result = ns3_run(p);
    return NULL;
}

static void release_payload(void *payload) {
    assert(payload == &releases);
    releases++;
}

static void reply(ns3_port *p, uint64_t tick, uint32_t context, uint32_t label, void *payload) {
    assert(label == 2 && context == 8 && tick == 20 && payload == &releases);
    assert(++calls == 2);
    ns3_close(p);
}

static void first(ns3_port *p, uint64_t tick, uint32_t context, uint32_t label, void *payload) {
    assert(label == 1 && context == 7 && tick == 20 && payload == &releases);
    assert(++calls == 1);
    assert(ns3_run(p) == NS3_BUSY);
    assert(ns3_submit(p, (ns3_request){8, 2, 0, reply, payload, release_payload}));
}

static ns3_request request(uint64_t delay) {
    return (ns3_request){7, 1, delay, first, &releases, release_payload};
}

static void *blocked_sender(void *p) {
    assert(!ns3_submit(p, request(20)));
    return NULL;
}

static void forced(const char *name) {
    ns3_port *p = ns3_create(NS3_DEFAULT, 0);
    pthread_t thread;
    bool blocked = !strcmp(name, "126");
    bool closing = !strcmp(name, "336");
    bool pause = !strcmp(name, "pause");
    gate = !strcmp(name, "313");
    if (blocked) {
        assert(ns3_submit(p, request(20)));
        checked(pthread_create(&thread, NULL, blocked_sender, p));
        checked(pthread_mutex_lock(&p->mutex));
        while (!senders) checked(pthread_cond_wait(&observed, &p->mutex));
        checked(pthread_mutex_unlock(&p->mutex));
        ns3_close(p);
    } else {
        if (pause) ns3_pause(p);
        checked(pthread_create(&thread, NULL, owner, p));
        checked(pthread_mutex_lock(&p->mutex));
        while (gate ? !arming : !waits) checked(pthread_cond_wait(&observed, &p->mutex));
        checked(pthread_mutex_unlock(&p->mutex));
        if (closing) ns3_close(p);
        else assert(ns3_submit(p, request(20)));
        if (gate) {
            checked(pthread_mutex_lock(&p->mutex));
            released = true;
            checked(pthread_cond_broadcast(&observed));
            checked(pthread_mutex_unlock(&p->mutex));
        }
        if (pause) {
            wait_for(p, 2);
            ns3_resume(p);
        }
    }
    fprintf(stderr, "replay %s reached join\n", name);
    checked(pthread_join(thread, NULL));
    assert(!ns3_submit(p, request(20)));
    ns3_free(p);
    assert(result == NS3_CLOSED);
    assert(calls == (blocked || closing ? 0 : 2));
    assert(releases == (blocked ? 1 : calls));
}

static void earlier_head(bool hard) {
    fake_time = true;
    ns3_port *p = ns3_create(hard ? NS3_HARD_LIMIT : NS3_REALTIME, 2);
    assert(!ns3_submit(p, request(UINT64_MAX)));
    // This far-future entry must be released on close without delivery.
    assert(ns3_submit(p, request(100 * NS_PER_SEC)));
    pthread_t thread;
    checked(pthread_create(&thread, NULL, owner, p));
    wait_for(p, 1);
    atomic_store(&clock_ns, 10);
    assert(ns3_submit(p, request(10)));
    wait_for(p, 2);
    advance_clock(p, hard ? 23 : 20);
    checked(pthread_join(thread, NULL));
    assert(result == (hard ? NS3_MISSED_LIMIT : NS3_CLOSED));
    ns3_free(p);
    assert(calls == (hard ? 0 : 2));
    assert(releases == (hard ? 2 : 3));
}

static void elapsed(ns3_port *p, uint64_t tick, uint32_t context, uint32_t label, void *payload) {
    (void)context; (void)label; (void)payload;
    assert(tick == 2000000 && ++calls == 1);
    ns3_close(p);
}

static void timed_wait(void) {
    ns3_port *p = ns3_create(NS3_REALTIME, 0);
    assert(ns3_submit(p, (ns3_request){0, 0, 2000000, elapsed, NULL, NULL}));
    uint64_t start = monotonic_ns();
    assert(ns3_run(p) == NS3_CLOSED);
    assert(monotonic_ns() - start >= 2000000 && calls == 1);
    ns3_free(p);
}

enum { PER_SENDER = 128, MAX_SENDERS = 20 };
static unsigned last[MAX_SENDERS], total;
static uint64_t previous;

static void receive(ns3_port *p, uint64_t tick, uint32_t context, uint32_t label, void *payload) {
    (void)payload;
    assert(context < MAX_SENDERS && label == ++last[context]);
    assert(tick == previous + label);
    previous = tick;
    if (++calls == total) ns3_close(p);
}

typedef struct { ns3_port *port; unsigned id; } Sender;
static void *producer(void *arg) {
    Sender *sender = arg;
    for (unsigned i = 1; i <= PER_SENDER; ++i)
        assert(ns3_submit(sender->port, (ns3_request){sender->id, i, i, receive, NULL, NULL}));
    return NULL;
}

static void stress(unsigned count) {
    ns3_port *p = ns3_create(NS3_DEFAULT, 0);
    pthread_t threads[MAX_SENDERS], runner;
    Sender ids[MAX_SENDERS];
    assert(count <= MAX_SENDERS);
    total = count * PER_SENDER;
    checked(pthread_create(&runner, NULL, owner, p));
    wait_for(p, 1);
    if (!count) ns3_close(p);
    for (unsigned i = 0; i < count; ++i) {
        ids[i] = (Sender){p, i};
        checked(pthread_create(&threads[i], NULL, producer, &ids[i]));
    }
    checked(pthread_join(runner, NULL));
    for (unsigned i = 0; i < count; ++i) {
        checked(pthread_join(threads[i], NULL));
        assert(last[i] == PER_SENDER);
    }
    assert(calls == total && result == NS3_CLOSED);
    ns3_free(p);
}

#ifdef CHECK_RACE
static void *unsafe_writer(void *arg) {
    ns3_port *p = arg;
    p->mailbox.label = 7;
    return NULL;
}
static void unsafe_publication(void) {
    ns3_port *p = ns3_create(NS3_DEFAULT, 0);
    assert(ns3_submit(p, request(20)));
    pthread_t writer;
    checked(pthread_create(&writer, NULL, unsafe_writer, p));
    fprintf(stderr, "unordered read %u\n", p->mailbox.label);
    checked(pthread_join(writer, NULL));
    ns3_free(p);
}
#endif

int main(int argc, char **argv) {
    assert(argc == 2 || argc == 3);
    const char *name = argv[1];
    if (!strcmp(name, "stress")) {
        assert(argc == 3);
        stress((unsigned)strtoul(argv[2], NULL, 10));
        return 0;
    }
    if (!strcmp(name, "earlier")) { earlier_head(false); return 0; }
    if (!strcmp(name, "hard")) { earlier_head(true); return 0; }
    if (!strcmp(name, "exhausted")) {
        ns3_port *p = ns3_create(NS3_DEFAULT, 0);
        assert(ns3_submit(p, request(20)));
        fault = BIND_FAILURE;
        assert(ns3_run(p) == NS3_EXHAUSTED);
        assert(!calls && !releases);
        ns3_free(p);
        assert(releases == 1);
        return 0;
    }
    if (!strcmp(name, "timed")) { timed_wait(); return 0; }
#ifdef CHECK_RACE
    if (!strcmp(name, "unsafe")) { unsafe_publication(); return 0; }
#endif
    assert(!strcmp(name, "313") || !strcmp(name, "331") || !strcmp(name, "126") ||
           !strcmp(name, "336") || !strcmp(name, "pause"));
    if (argc == 3) {
        assert(!strcmp(argv[2], "fault"));
        if (!strcmp(name, "313")) fault = SKIP_RECHECK;
        if (!strcmp(name, "331")) fault = DROP_SIGNAL;
        if (!strcmp(name, "126")) fault = STRAND_SENDER;
        if (!strcmp(name, "336")) fault = STRAND_OWNER;
    }
    forced(name);
    return 0;
}
