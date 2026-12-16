// One engine per process. Link the same ns-3 core and RNG in every case.
#include "ns3/core-module.h"
extern "C" {
#include "../runtime/port.h"
void runClever(uint32_t population, uint32_t replacements);
}

#include <chrono>
#include <cstdlib>
#include <iostream>
#include <string>
#include <sys/resource.h>

using namespace ns3;
using Clock = std::chrono::steady_clock;

enum class Pattern { Exponential, Shuffled, Tied };
static Pattern pattern;
static Ptr<ExponentialRandomVariable> source;
static uint32_t population, replacements, nextLabel, delivered, target;
static uint64_t digest, lastTick;
static Clock::time_point beginRun, endRun;

// Keep these calls out of line for all engines, including the C++ callbacks.
extern "C" __attribute__((noinline)) uint64_t bench_delay(uint32_t label)
{
    if (pattern == Pattern::Exponential) return static_cast<uint64_t>(source->GetValue());
    if (pattern == Pattern::Tied) return 1;
    return (label * 2654435761u) % 1000003u;
}

extern "C" void bench_begin()
{
    beginRun = Clock::now();
}

extern "C" __attribute__((noinline)) void bench_observe(uint64_t tick, uint32_t label)
{
    if (tick < lastTick || delivered >= target) std::abort();
    lastTick = tick;
    digest = (digest * 65599 + tick) * 65599 + label;
    if (++delivered == target) endRun = Clock::now();
}

static void dispatch(uint32_t label)
{
    bench_observe(Simulator::Now().GetNanoSeconds(), label);
    if (replacements == 0) return;
    if (delivered == target) {
        Simulator::Stop();
        return;
    }
    const auto next = nextLabel++;
    Simulator::Schedule(NanoSeconds(bench_delay(next)), &dispatch, next);
}

static void runUpstream(const std::string& name)
{
    ObjectFactory factory("ns3::" + name + "Scheduler");
    if (name == "Calendar") factory.Set("Reverse", BooleanValue(true));
    Simulator::SetScheduler(factory);
    for (uint32_t i = 0; i < population; ++i) {
        Simulator::Schedule(NanoSeconds(bench_delay(i)), &dispatch, i);
    }
    bench_begin();
    Simulator::Run();
    Simulator::Destroy();
}

static void submit(ns3_port* p, uint32_t label);

static void receive(ns3_port* p, uint64_t tick, uint32_t, uint32_t label, void*)
{
    bench_observe(tick, label);
    if (delivered == target) ns3_close(p);
    else if (replacements) submit(p, nextLabel++);
}

static void submit(ns3_port* p, uint32_t label)
{
    if (!ns3_submit(p, {0, label, bench_delay(label), receive, nullptr, nullptr})) std::abort();
}

static void markStart(ns3_port*, uint64_t, uint32_t, uint32_t, void*)
{
    bench_begin();
}

static void seed(ns3_port* p, uint64_t, uint32_t, uint32_t, void*)
{
    // Owner-local requests are all admitted before the next dispatch. A
    // zero-tick marker registered first precedes even the zero-delay events.
    if (!ns3_submit(p, {0, 0, 0, markStart, nullptr, nullptr})) std::abort();
    for (uint32_t i = 0; i < population; ++i) submit(p, i);
}

static void runPort()
{
    auto* p = ns3_create(NS3_DEFAULT, 0);
    if (!p || !ns3_submit(p, {0, 0, 0, seed, nullptr, nullptr})) std::abort();
    if (ns3_run(p) != NS3_CLOSED) std::abort();
    ns3_free(p);
}

static auto nanos(Clock::duration d)
{
    return std::chrono::duration_cast<std::chrono::nanoseconds>(d).count();
}

int main(int argc, char** argv)
{
    if (argc != 6) return 2;
    const std::string engine = argv[1], shape = argv[2];
    population = std::stoul(argv[3]);
    replacements = std::stoul(argv[4]);
    if (!population || uint64_t(population) + replacements > UINT32_MAX - 6) return 2;
    if (shape == "expo") pattern = Pattern::Exponential;
    else if (shape == "shuffle") pattern = Pattern::Shuffled;
    else if (shape == "tied") pattern = Pattern::Tied;
    else return 2;
    source = CreateObject<ExponentialRandomVariable>();
    source->SetAttribute("Mean", DoubleValue(100));
    source->SetStream(std::stoll(argv[5]));
    target = replacements ? replacements + 1 : population;
    nextLabel = population;
    const auto start = Clock::now();
    if (engine == "Clever") runClever(population, replacements);
    else if (engine == "Port") runPort();
    else runUpstream(engine);
    const auto finish = Clock::now();
    if (delivered != target || beginRun < start || endRun < beginRun) return 1;
    struct rusage usage;
    if (getrusage(RUSAGE_SELF, &usage)) return 1;
    uint64_t rss = usage.ru_maxrss;
#ifndef __APPLE__
    rss *= 1024;
#endif
    std::cout << nanos(beginRun - start) << ' ' << nanos(endRun - beginRun) << ' '
              << nanos(finish - start) << ' ' << rss << ' ' << delivered << ' '
              << lastTick << ' ' << digest << '\n';
}
