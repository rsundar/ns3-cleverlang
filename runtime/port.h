#ifndef NS3_EVENTS_PORT_H
#define NS3_EVENTS_PORT_H

#include <stdbool.h>
#include <stdint.h>

typedef struct ns3_port ns3_port;
typedef void (*ns3_action)(ns3_port *, uint64_t tick, uint32_t context, uint32_t label, void *payload);

typedef struct {
    uint32_t context, label;
    uint64_t delay;
    ns3_action invoke;
    void *payload;
    void (*release)(void *);
} ns3_request;

typedef enum { NS3_DEFAULT, NS3_REALTIME, NS3_HARD_LIMIT } ns3_mode;
typedef enum { NS3_CLOSED, NS3_MISSED_LIMIT, NS3_EXHAUSTED, NS3_BUSY } ns3_result;

// One tick is one nanosecond. Run once on the owner thread. Publishers can
// start before run. A successful submit transfers payload ownership until
// release, called exactly once after delivery or discard when supplied.
ns3_port *ns3_create(ns3_mode mode, uint64_t jitter_limit);
// Optional before run. Reserve binding storage now and hint the initial
// CleverLang buffer sizes at startup. The native heap budget still applies.
bool ns3_reserve(ns3_port *port, uint32_t peak_pending);
ns3_result ns3_run(ns3_port *port);
// A worker publishes into a single mailbox. If the owner later runs out of
// binding storage, run returns NS3_EXHAUSTED and free releases the request.
bool ns3_submit(ns3_port *port, ns3_request request);
void ns3_pause(ns3_port *port);
void ns3_resume(ns3_port *port);
void ns3_close(ns3_port *port);
// Call after closing and joining all users. A committed callback may finish
// during close. A callback may submit on its own port without blocking.
void ns3_free(ns3_port *port);

#endif
