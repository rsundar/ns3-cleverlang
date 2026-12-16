// This consumer links the production archive, without the replay hooks.
#include "../../runtime/port.h"
#include <assert.h>
#include <pthread.h>

typedef struct {
    ns3_port *port;
    pthread_mutex_t lock;
    pthread_cond_t condition;
    bool in_callback, full;
    unsigned delivered, released;
    bool delayed;
} Example;

static void release(void *data) { ((Example *)data)->released++; }

static void receive(ns3_port *port, uint64_t tick, uint32_t context, uint32_t label, void *data) {
    Example *example = data;
    assert(context == 7 && label == ++example->delivered);
    if (label == 2) assert(tick == (example->delayed ? 18 : 15));
    if (label == 3) {
        assert(tick == (example->delayed ? 30 : 18));
        ns3_close(port);
    }
}

static void *sender(void *data) {
    Example *example = data;
    pthread_mutex_lock(&example->lock);
    while (!example->in_callback) pthread_cond_wait(&example->condition, &example->lock);
    assert(ns3_submit(example->port, (ns3_request){7, example->delayed ? 2 : 3, 3, receive, data, release}));
    example->full = true;
    pthread_cond_signal(&example->condition);
    pthread_mutex_unlock(&example->lock);
    return NULL;
}

static void begin(ns3_port *port, uint64_t tick, uint32_t context, uint32_t label, void *data) {
    Example *example = data;
    assert(!ns3_reserve(port, 32));
    assert(tick == 15 && context == 6 && label == ++example->delivered);
    pthread_mutex_lock(&example->lock);
    example->in_callback = true;
    pthread_cond_signal(&example->condition);
    while (!example->full) pthread_cond_wait(&example->condition, &example->lock);
    pthread_mutex_unlock(&example->lock);
    // A synchronous send into the occupied mailbox here would deadlock.
    assert(ns3_submit(port, (ns3_request){7, example->delayed ? 3 : 2, example->delayed ? 15 : 0, receive, data, release}));
}

static void exercise(bool delayed) {
    Example example = {.delayed = delayed, .port = ns3_create(NS3_DEFAULT, 0),
                       .lock = PTHREAD_MUTEX_INITIALIZER,
                       .condition = PTHREAD_COND_INITIALIZER};
    assert(example.port);
    assert(!ns3_reserve(example.port, UINT32_MAX));
    assert(ns3_reserve(example.port, 1));
    assert(ns3_submit(example.port, (ns3_request){6, 1, 15, begin, &example, release}));
    // Exercise growth after publication, and growth during nested delivery.
    if (delayed) assert(ns3_reserve(example.port, 16));
    pthread_t producer;
    assert(pthread_create(&producer, NULL, sender, &example) == 0);
    assert(ns3_run(example.port) == NS3_CLOSED);
    assert(pthread_join(producer, NULL) == 0);
    assert(!ns3_reserve(example.port, 1));
    ns3_free(example.port);
    assert(example.delivered == 3 && example.released == 3);
    pthread_cond_destroy(&example.condition);
    pthread_mutex_destroy(&example.lock);
}

// Force growth, mixed heap and FIFO deliveries, then close with live
// bindings. Every registration owns a distinct payload, including discards.
enum { BATCH = 2048 };
typedef struct { unsigned label, calls, releases; } Item;
static Item items[BATCH];
static unsigned count;
static uint64_t last_tick;
static uint32_t last_label;

static void release_item(void *payload) {
    Item *item = payload;
    assert(++item->releases == 1);
}

static void batch_receive(ns3_port *port, uint64_t tick, uint32_t context,
                          uint32_t label, void *payload) {
    Item *item = payload;
    assert(item == &items[label] && item->label == label);
    assert(!item->releases && ++item->calls == 1);
    assert(context == (UINT32_MAX - label) && tick == (label * 37u) % 41u);
    assert(!count || tick > last_tick || (tick == last_tick && label > last_label));
    last_tick = tick;
    last_label = label;
    if (++count == BATCH / 2) ns3_close(port);
}

static void batch_seed(ns3_port *port, uint64_t tick, uint32_t context,
                       uint32_t label, void *payload) {
    (void)tick; (void)context; (void)label; (void)payload;
    for (unsigned i = 0; i < BATCH; ++i) {
        items[i].label = i;
        assert(ns3_submit(port, (ns3_request){UINT32_MAX - i, i, (i * 37u) % 41u,
                                              batch_receive, &items[i], release_item}));
    }
}

static void batch(void) {
    ns3_port *p = ns3_create(NS3_DEFAULT, 0);
    assert(p && ns3_submit(p, (ns3_request){0, 0, 0, batch_seed, NULL, NULL}));
    assert(ns3_run(p) == NS3_CLOSED && count == BATCH / 2);
    ns3_free(p);
    for (unsigned i = 0; i < BATCH; ++i) assert(items[i].releases == 1);
}

int main(void) {
    batch();
    exercise(false);
    exercise(true);
    return 0;
}
