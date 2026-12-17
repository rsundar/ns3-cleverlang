#ifndef __APPLE__
#define _POSIX_C_SOURCE 200809L
#endif
#include "port.h"
#include <errno.h>
#include <pthread.h>
#include <stdlib.h>
#include <time.h>

// Scalar ABI of driver.clvr compiled with --caps=host.
extern uint32_t ns3Decide(bool, bool, bool, bool, uint64_t, uint64_t, uint64_t);
extern uint64_t ns3Capacity(uint32_t);
extern uint64_t ns3Target(uint64_t, uint64_t);
extern uint32_t ns3Drive(uint64_t, bool, uint64_t, uint32_t);
enum { CLOSED, TAKE, DISPATCH, PARK, TIMED };
#define NONE UINT32_MAX
#define NS_PER_SEC UINT64_C(1000000000)

typedef struct {
    ns3_request request;
    uint32_t next;
} binding;

struct ns3_port {
    pthread_mutex_t mutex;
    pthread_cond_t readable, writable;
    ns3_mode mode;
    pthread_t owner;
    bool running, paused, closed, last_local;
    uint64_t origin, now, limit;
    binding *actions;
    uint32_t size, capacity, free_head, reserve;
    // A worker publishes by value. Only the owner touches actions while
    // running, so heap removal can overlap fetching the selected binding.
    ns3_request mailbox;
    uint32_t local_head, local_tail;
    // The grant label is an index, independent of the user-facing label.
    uint64_t grant_tick;
    uint32_t grant_label;
};

static void checked(int error) {
    if (error) abort();
}

static inline uint64_t monotonic_ns(void) {
    struct timespec ts;
    checked(clock_gettime(CLOCK_MONOTONIC, &ts));
    return (uint64_t)ts.tv_sec * NS_PER_SEC + (uint64_t)ts.tv_nsec;
}

// The virtual host also runs publishers on the owner thread and yields
// blocked decisions to its controller. These hooks vanish in production.
#ifndef PORT_IS_OWNER
#define PORT_IS_OWNER(p) pthread_equal(pthread_self(), (p)->owner)
#endif
#ifndef PORT_YIELD
#define PORT_YIELD false
#endif
#ifndef PORT_CLOCK
#define PORT_CLOCK() monotonic_ns()
#endif
#ifndef PORT_HOOK
#define PORT_HOOK(p, point) ((void)0)
#endif
#ifndef PORT_FAULT
#define PORT_FAULT(name) false
#endif

ns3_port *ns3_create(ns3_mode mode, uint64_t limit) {
    if (mode != NS3_DEFAULT && mode != NS3_REALTIME && mode != NS3_HARD_LIMIT) return NULL;
    ns3_port *p = calloc(1, sizeof(*p));
    if (!p) return NULL;
    checked(pthread_mutex_init(&p->mutex, NULL));
    pthread_condattr_t attr;
    checked(pthread_condattr_init(&attr));
#ifndef __APPLE__
    checked(pthread_condattr_setclock(&attr, CLOCK_MONOTONIC));
#endif
    checked(pthread_cond_init(&p->readable, &attr));
    checked(pthread_condattr_destroy(&attr));
    checked(pthread_cond_init(&p->writable, NULL));
    p->mode = mode;
    p->limit = limit;
    p->free_head = p->local_head = p->local_tail = NONE;
    return p;
}

static bool grow(ns3_port *p, uint32_t capacity) {
    binding *actions = realloc(p->actions, (size_t)capacity * sizeof(binding));
    if (!actions) return false;
    p->actions = actions;
    p->capacity = capacity;
    return true;
}

bool ns3_reserve(ns3_port *p, uint32_t count) {
    checked(pthread_mutex_lock(&p->mutex));
    bool ok = !p->running && !p->closed && ns3Capacity(count) != 0 &&
              (count <= p->capacity || grow(p, count));
    if (ok && count > p->reserve) p->reserve = count;
    checked(pthread_mutex_unlock(&p->mutex));
    return ok;
}

static uint32_t bind_action(ns3_port *p, ns3_request request) {
    uint32_t index = p->free_head;
    if (index != NONE) {
        p->free_head = p->actions[index].next;
    } else {
        if (p->size == p->capacity) {
            if (PORT_FAULT(BIND_FAILURE) || p->capacity == NONE) return NONE;
            uint32_t cap = p->capacity == 0 ? 16 :
                (p->capacity > NONE / 2 ? NONE : p->capacity * 2);
            if (!grow(p, cap)) return NONE;
        }
        index = p->size++;
    }
    p->actions[index] = (binding){request, NONE};
    return index;
}

bool ns3_submit(ns3_port *p, ns3_request request) {
    if (!request.invoke) return false;
    checked(pthread_mutex_lock(&p->mutex));
    bool local = p->running && PORT_IS_OWNER(p);
    while (!local && p->mailbox.invoke && !p->closed) {
        if (PORT_YIELD) {
            checked(pthread_mutex_unlock(&p->mutex));
            return false;
        }
        PORT_HOOK(p, SENDER_WAIT);
        checked(pthread_cond_wait(&p->writable, &p->mutex));
    }
    if (p->closed) {
        checked(pthread_mutex_unlock(&p->mutex));
        return false;
    }
    // A dispatch commits its tick under this same lock before any later publish.
    uint64_t base = p->now;
    if (!local && p->running && p->mode != NS3_DEFAULT) base = PORT_CLOCK() - p->origin;
    uint64_t target = ns3Target(base, request.delay);
    // Only an external default-mode submission is relative to admission.
    // Every other delay can be replaced by its absolute target immediately.
    if (local || p->mode != NS3_DEFAULT) request.delay = target;
    bool accepted = target != UINT64_MAX;
    if (accepted && local) {
        uint32_t index = bind_action(p, request);
        accepted = index != NONE;
        if (accepted) {
            if (p->local_tail == NONE) p->local_head = index;
            else p->actions[p->local_tail].next = index;
            p->local_tail = index;
        }
    } else if (accepted) {
        p->mailbox = request;
        if (!PORT_FAULT(DROP_SIGNAL)) checked(pthread_cond_signal(&p->readable));
    }
    checked(pthread_mutex_unlock(&p->mutex));
    return accepted;
}

static void set_paused(ns3_port *p, bool paused) {
    checked(pthread_mutex_lock(&p->mutex));
    p->paused = paused;
    checked(pthread_cond_signal(&p->readable));
    checked(pthread_mutex_unlock(&p->mutex));
}

void ns3_pause(ns3_port *p) { set_paused(p, true); }
void ns3_resume(ns3_port *p) { set_paused(p, false); }

void ns3_close(ns3_port *p) {
    checked(pthread_mutex_lock(&p->mutex));
    p->closed = true;
    if (!PORT_FAULT(STRAND_OWNER)) checked(pthread_cond_broadcast(&p->readable));
    if (!PORT_FAULT(STRAND_SENDER)) checked(pthread_cond_broadcast(&p->writable));
    checked(pthread_mutex_unlock(&p->mutex));
}

static void wait_until(ns3_port *p, uint64_t tick) {
    uint64_t deadline = p->origin + tick;
#ifdef __APPLE__
    uint64_t now = PORT_CLOCK();
    if (now >= deadline) return;
    deadline -= now;
#endif
    struct timespec ts = {(time_t)(deadline / NS_PER_SEC), (long)(deadline % NS_PER_SEC)};
#ifdef __APPLE__
    int rc = pthread_cond_timedwait_relative_np(&p->readable, &p->mutex, &ts);
#else
    int rc = pthread_cond_timedwait(&p->readable, &p->mutex, &ts);
#endif
    if (rc != ETIMEDOUT) checked(rc);
}

static ns3_port *from_id(uint64_t id) { return (ns3_port *)(uintptr_t)id; }

uint32_t ns3_wait_next(uint64_t id, uint64_t head, uint32_t head_index,
                       uint64_t now, bool admitted) {
    ns3_port *p = from_id(id);
    checked(pthread_mutex_lock(&p->mutex));
    uint32_t choice;
    for (;;) {
        PORT_HOOK(p, BEFORE_CHECK);
        uint64_t wall = p->mode == NS3_DEFAULT ? now : PORT_CLOCK() - p->origin;
        bool local = p->local_head != NONE;
        uint64_t incoming = local ? p->actions[p->local_head].request.delay :
                            p->mailbox.invoke ? p->mailbox.delay : UINT64_MAX;
        choice = ns3Decide(p->closed, p->paused, p->mode != NS3_DEFAULT,
                           admitted && !local && !p->last_local, head, incoming, wall);
        if (PORT_FAULT(SKIP_RECHECK)) choice = PARK;
        if (choice == CLOSED) break;
        if (choice == TAKE) {
            // Owner-local callbacks belong to the preceding dispatch. The
            // waiting producer still gets its own admission before the next pop.
            p->last_local = local;
            p->grant_tick = !local && p->mode == NS3_DEFAULT ? ns3Target(now, incoming) : incoming;
            if (local) {
                p->grant_label = p->local_head;
                p->local_head = p->actions[p->local_head].next;
                if (p->local_head == NONE) p->local_tail = NONE;
            } else {
                p->grant_label = bind_action(p, p->mailbox);
                if (p->grant_label == NONE) {
                    // Preserve the accepted payload for cleanup on exhaustion.
                    p->grant_tick = UINT64_MAX;
                    break;
                }
                p->mailbox.invoke = NULL;
                checked(pthread_cond_signal(&p->writable));
            }
            break;
        }
        if (choice == DISPATCH) {
            // Fetch the callback while the owner restores heap order. The
            // table cannot move before delivery, even if a worker publishes.
            __builtin_prefetch(&p->actions[head_index], 1, 1);
            p->now = head;
            break;
        }
        if (PORT_YIELD) break;
        PORT_HOOK(p, OWNER_WAIT);
        if (choice == TIMED) wait_until(p, head);
        else checked(pthread_cond_wait(&p->readable, &p->mutex));
    }
    checked(pthread_mutex_unlock(&p->mutex));
    return choice;
}

uint64_t ns3_final_clock(uint64_t id) { return PORT_CLOCK() - from_id(id)->origin; }
uint64_t ns3_grant_tick(uint64_t id) { return from_id(id)->grant_tick; }
uint32_t ns3_grant_label(uint64_t id) { return from_id(id)->grant_label; }

void ns3_deliver(uint64_t id, uint64_t tick, uint32_t index) {
    ns3_port *p = from_id(id);
    binding *action = &p->actions[index];
    // Copy before releasing the slot. Nested submission may reuse it or
    // grow the array, and no pointer into the table survives the callback.
    ns3_request request = action->request;
    action->request.invoke = NULL;
    action->next = p->free_head;
    p->free_head = index;
    request.invoke(p, tick, request.context, request.label, request.payload);
    if (request.release) request.release(request.payload);
}

ns3_result ns3_run(ns3_port *p) {
    checked(pthread_mutex_lock(&p->mutex));
    if (p->running || p->closed) {
        ns3_result result = p->running ? NS3_BUSY : NS3_CLOSED;
        checked(pthread_mutex_unlock(&p->mutex));
        return result;
    }
    p->owner = pthread_self();
    p->origin = PORT_CLOCK();
    p->running = true;
    checked(pthread_mutex_unlock(&p->mutex));
    ns3_result result = ns3Drive((uintptr_t)p, p->mode == NS3_HARD_LIMIT, p->limit, p->reserve);
    ns3_close(p);
    checked(pthread_mutex_lock(&p->mutex));
    p->running = false;
    checked(pthread_mutex_unlock(&p->mutex));
    return result;
}

void ns3_free(ns3_port *p) {
    if (!p) return;
    ns3_close(p);
    if (p->mailbox.invoke && p->mailbox.release) p->mailbox.release(p->mailbox.payload);
    for (uint32_t i = 0; i < p->size; ++i) {
        ns3_request request = p->actions[i].request;
        if (request.invoke && request.release) request.release(request.payload);
    }
    free(p->actions);
    checked(pthread_cond_destroy(&p->readable));
    checked(pthread_cond_destroy(&p->writable));
    checked(pthread_mutex_destroy(&p->mutex));
    free(p);
}
