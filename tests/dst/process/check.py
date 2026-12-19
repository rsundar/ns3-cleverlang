"""Separate CleverLang processes on IPv4 loopback. Python supervises and measures only."""
from contextlib import contextmanager
from dataclasses import dataclass, replace
import hashlib
import json
import os
from pathlib import Path
import select
import socket
import statistics
import struct
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
CONFIG = struct.Struct("<13Q")
WIRE = struct.Struct("<14Q")
STAMPED = struct.Struct("<16Q")
SUMMARY = struct.Struct("<8Q")
CONTROL = 0x4E53335000000001
RUN, EPOCH = 71237, 3
HELLO, HEAD, GRANT, OBS, SEAL, COMMIT, RANK, STOP, DONE = range(10, 19)
JOIN, HEADS, SEALS, ROUTES, SETTLED, DRAINED = range(20, 26)
EMPTY = 2**64 - 1


@dataclass(frozen=True)
class Case:
    width: int = 2
    family: int = 0
    seed: int = 3
    mapping: int = 19
    chunk: int = 112
    timeout: int = 5000
    trace: bool = True
    budget: int = 4096
    tree: bool = False

    @property
    def span(self):
        return max(2, (self.width+1)//2) if self.tree else 1

    @property
    def managers(self):
        return (self.width+self.span-1)//self.span if self.tree else 0

    def config(self, worker=None, port=0, manager=None):
        role = 3 if manager is not None else 1 if worker is not None else 2 if self.tree else 0
        return CONFIG.pack(role, self.width, manager if manager is not None else worker or 0, self.seed,
                           self.mapping, RUN, EPOCH, self.chunk, self.timeout,
                           self.trace, port, self.family, self.budget)


class Node:
    def __init__(self, binary, config):
        self.output = tempfile.TemporaryFile()
        self.child = subprocess.Popen([binary], stdin=subprocess.PIPE, stdout=self.output,
                                      stderr=subprocess.PIPE)
        self.child.stdin.write(config)
        self.child.stdin.close()

    def port(self):
        if not select.select([self.child.stderr], [], [], 5)[0]:
            raise TimeoutError("Listener did not report its port")
        line = self.child.stderr.readline()
        if not line.strip().isdigit():
            raise RuntimeError(f"Listener failed {line!r}")
        return int(line)

    def finish(self, deadline, killed=False):
        while True:
            pid, status, usage = os.wait4(self.child.pid, os.WNOHANG)
            if pid:
                self.child.returncode = os.waitstatus_to_exitcode(status)
                break
            if time.monotonic() >= deadline:
                raise TimeoutError(f"Process {self.child.pid} failed to stop")
            time.sleep(0.002)
        errors = self.child.stderr.read()
        if killed:
            if self.child.returncode != -9:
                raise RuntimeError("Injected process loss missed the live worker")
            return
        if self.child.returncode or errors:
            raise RuntimeError(f"Node exit {self.child.returncode} {errors[:1200]!r}")
        self.output.seek(0)
        raw = self.output.read()
        if len(raw) < SUMMARY.size or (len(raw)-SUMMARY.size) % STAMPED.size:
            raise RuntimeError(f"Truncated node report ({len(raw)} bytes)")
        self.frames = raw[:-SUMMARY.size]
        (self.ok, self.events, self.rounds, self.sent, self.received,
         self.blocked, self.ns, self.phase) = SUMMARY.unpack(raw[-SUMMARY.size:])
        self.peak = usage.ru_maxrss * (1 if sys.platform == 'darwin' else 1024)

    def close(self):
        if self.child.poll() is None:
            self.child.kill()
            self.child.wait()
        self.child.stderr.close()
        self.output.close()


@contextmanager
def group(binary):
    nodes = []

    def spawn(config):
        node = Node(binary, config)
        nodes.append(node)
        return node
    try:
        yield spawn
    finally:
        for node in nodes:
            node.close()


def check_frames(nodes, case):
    observations = {}
    for index, node in enumerate(nodes):
        if len(node.frames)//STAMPED.size * WIRE.size != node.sent:
            raise RuntimeError("Incomplete transmit trace")
        calls = 0
        previous = 0
        for moment, channel, *frame in STAMPED.iter_unpack(node.frames):
            if moment < previous or channel >= case.width or (index and channel != index-1):
                raise RuntimeError("Invalid process trace timestamp or connection")
            previous = moment
            version, kind, run, epoch, wave, owner = frame[:6]
            if ((run, epoch) != (RUN, EPOCH) or wave > node.rounds or
                    version not in (1, CONTROL) or owner >= case.width):
                raise RuntimeError(f"Invalid frame {frame}")
            if index and owner != index-1:
                raise RuntimeError(f"Unexpected sender {frame}")
            if version == CONTROL and kind == OBS:
                rank = frame[6]
                if not index or rank in observations:
                    raise RuntimeError(f"Duplicate or fabricated callback {frame}")
                observations[rank] = (wave, *frame[7:])
                calls += 1
        if index and calls != node.events:
            raise RuntimeError("Worker trace does not cover its callbacks")
    if set(observations) != set(range(nodes[0].events)):
        raise RuntimeError("Missing registration in global callback history")
    return observations


def check_managers(case, managers, workers):
    for g, node in enumerate(managers):
        start = g*case.span
        end = min(start+case.span, case.width)
        roster = (1 << end) - (1 << start)
        if node.events != sum(w.events for w in workers[start:end]):
            raise RuntimeError("Subtree callback count mismatch")
        if not case.trace:
            continue
        if len(node.frames)//STAMPED.size * WIRE.size != node.sent:
            raise RuntimeError("Incomplete manager trace")
        heads, seals, stops = [], [], []
        for _, channel, version, kind, run, epoch, wave, owner, mask, *_ in STAMPED.iter_unpack(node.frames):
            if (run, epoch) != (RUN, EPOCH) or wave > node.rounds:
                raise RuntimeError("Wrong manager session")
            if version == CONTROL and kind in (HEADS, SEALS, DRAINED):
                if channel != g or owner != g or mask != roster:
                    raise RuntimeError("Wrong group identity or incomplete roster")
                {HEADS: heads, SEALS: seals, DRAINED: stops}[kind].append(wave)
        if heads != list(range(node.rounds+1)) or seals != heads[:-1] or stops != [node.rounds]:
            raise RuntimeError("Missing or repeated group barrier")


def simulate(binary, case, record=None):
    start = time.monotonic()
    with group(binary) as spawn:
        coordinator = spawn(case.config())
        port = coordinator.port()
        managers = [spawn(case.config(port=port, manager=g)) for g in range(case.managers)]
        ports = [m.port() for m in managers]
        # Connection order differs from logical owner order.
        workers = [spawn(case.config(i, ports[i//case.span] if managers else port))
                   for i in reversed(range(case.width))][::-1]
        nodes = [coordinator, *workers, *managers]
        for node in nodes:
            node.finish(start + 30)
        if any(n.ok != 1 or n.phase != 3 or n.rounds != coordinator.rounds for n in nodes):
            raise RuntimeError(f"{case} failed to drain " +
                               str([(n.ok, n.rounds, n.phase, n.events) for n in nodes]))
        if (sum(w.events for w in workers) != coordinator.events or
                sum(n.sent for n in nodes) != sum(n.received for n in nodes) or
                (not managers and sum(w.sent for w in workers) != coordinator.received)):
            raise RuntimeError(f"{case} lost traffic or callback")
        check_managers(case, managers, workers)
        histories = check_frames([coordinator, *workers], case) if case.trace else {}
        result = dict(case=vars(case), events=coordinator.events, waves=coordinator.rounds,
                      traffic=sum(n.sent for n in nodes), root_bytes=coordinator.sent+coordinator.received,
                      send_waits=sum(n.blocked for n in nodes), elapsed_ns=coordinator.ns,
                      rss_bytes=[n.peak for n in nodes], callbacks=[w.events for w in workers],
                      pids=[n.child.pid for n in nodes])
        if record:
            record.mkdir(parents=True, exist_ok=False)
            (record/"summary.json").write_text(json.dumps(result, indent=2)+"\n")
            for index, node in enumerate(nodes):
                name = trace_name(index, case.width)
                (record/(name+".bin")).write_bytes(node.frames)
        return histories, result


def trace_name(index, width):
    if index > width:
        return f"manager-{index-width-1}"
    return "coordinator" if index == 0 else f"worker-{index-1}"


def campaign(binary, record=None):
    runs = events = waves = traffic = 0
    for family, seed in [(0, s) for s in (*range(8), 2**32-1)] + [(1, 1), (2, 2), (3, 0)]:
        baseline = None
        for width in (1, 2, 3, 4, 5, 6, 7, 8):
            case = Case(width, family, seed, (width * 731) ^ 77,
                        7 if family == 2 else (11 if family == 1 else 112))
            path = record if family == 0 and seed == 3 and width == 4 else None
            history, stats = simulate(binary, case, path)
            if baseline is None:
                baseline = history
            if baseline != history:
                raise RuntimeError(f"Placement changed the callback history {case}")
            tree = replace(case, tree=True)
            aggregated, summary = simulate(binary, tree, path/"tree" if path else None)
            if history != aggregated or any(stats[k] != summary[k] for k in ("waves", "callbacks", "events")):
                raise RuntimeError(f"Hierarchy changed the execution {case}")
            runs += 1
            events += stats["events"]
            waves += stats["waves"]
            traffic += stats["traffic"]
    _, burst = simulate(binary, Case(2, 4, chunk=112))
    _, grouped = simulate(binary, Case(2, 4, tree=True))
    if burst["callbacks"] != [2048, 2048] or grouped["callbacks"] != burst["callbacks"]:
        raise RuntimeError(f"Wrong burst placement {burst}")
    print(f"{binary.name} {runs} flat/tree placement pairs, {events} callbacks, {waves} waves, "
          f"{traffic} flat TCP payload bytes plus a {burst['events']}-callback burst", flush=True)


def message(kind, *values, owner=0, epoch=EPOCH, wave=0):
    return WIRE.pack(CONTROL, kind, RUN, epoch, wave, owner, *values, *([0]*(8-len(values))))


def read_frame(sock):
    data = bytearray()
    while len(data) < WIRE.size:
        part = sock.recv(WIRE.size-len(data))
        if not part:
            raise RuntimeError(f"Unexpected EOF at {len(data)}")
        data.extend(part)
    return bytes(data)


def failed(node, seconds=5):
    node.finish(time.monotonic()+seconds)
    if node.ok or node.phase == 3:
        raise RuntimeError("Incomplete session reported success")


@contextmanager
def listener():
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1024)
        s.settimeout(4)
        s.bind(("127.0.0.1", 0))
        s.listen(1)
        yield s


def faults(binary):
    # Other than the explicit process loss cases, every endpoint must
    # return a well-formed failed report without a signal or sanitizer error.
    case = Case(1, 2, timeout=500)
    hello = message(HELLO, 1, 1, case.budget)
    for violation in ("eof", "short", "epoch", "round", "head", "seal", "timeout"):
        with group(binary) as spawn:
            coordinator = spawn(case.config())
            with socket.create_connection(("127.0.0.1", coordinator.port()), 3) as peer:
                if violation == "eof":
                    peer.shutdown(socket.SHUT_WR)
                elif violation == "short":
                    peer.sendall(hello[:47])
                    peer.shutdown(socket.SHUT_WR)
                elif violation == "epoch":
                    peer.sendall(message(HELLO, 1, 1, case.budget, epoch=EPOCH+1))
                elif violation == "round":
                    peer.sendall(hello + message(HEAD, 0, 0, 1, wave=1))
                elif violation == "head":
                    peer.sendall(hello + message(HEAD, EMPTY, 0, 1))
                elif violation == "seal":
                    peer.sendall(hello + message(HEAD, 0, 0, 1))
                    if read_frame(peer) != message(GRANT, 0, 1):
                        raise RuntimeError("Wrong first wave")
                    peer.sendall(message(SEAL, 0, 0, 0))
                else:
                    peer.sendall(hello[:1])
                failed(coordinator)

    # An empty reduction alone cannot certify the shutdown handshake.
    with group(binary) as spawn:
        coordinator = spawn(Case(1, 3, timeout=500).config())
        with socket.create_connection(("127.0.0.1", coordinator.port()), 3) as peer:
            peer.sendall(message(HELLO, 1, 0, 4096) + message(HEAD, EMPTY, 0, 0))
            if read_frame(peer) != message(STOP, 0, 0):
                raise RuntimeError("Missing stop request")
            peer.shutdown(socket.SHUT_WR)
            failed(coordinator)

    # Delay the final HEAD in a real session behind a TCP relay. Once
    # both workers are present the proxy has an exact process-loss cut.
    for victim in ("owner", "coordinator"):
        case = Case(2, 2, timeout=3000)
        with group(binary) as spawn, listener() as gate:
            coordinator = spawn(case.config())
            port = coordinator.port()
            other = spawn(case.config(1, port))
            owner = spawn(case.config(0, gate.getsockname()[1]))
            with gate.accept()[0] as inward, socket.create_connection(("127.0.0.1", port), 3) as outward:
                inward.settimeout(3)
                outward.sendall(read_frame(inward))
                head = read_frame(inward)
                if victim == "owner":
                    outward.sendall(head)
                    if read_frame(outward) != message(GRANT, 0, 1):
                        raise RuntimeError("Lost process before grant")
                    owner.child.kill()
                    owner.finish(time.monotonic()+3, killed=True)
                else:
                    coordinator.child.kill()
                    coordinator.finish(time.monotonic()+3, killed=True)
            failed(other)
            failed(coordinator if victim == "owner" else owner)

    # Worker 0 actually executes the first callback and sends the children.
    # Worker 1 is a scripted peer that withholds or corrupts the receipt.
    for defect in ("bad-ack", "no-ack"):
        case = Case(2, 2, timeout=800)
        with group(binary) as spawn:
            coordinator = spawn(case.config())
            port = coordinator.port()
            worker = spawn(case.config(0, port))
            with socket.create_connection(("127.0.0.1", port), 3) as peer:
                peer.sendall(message(HELLO, 2, 1, case.budget, owner=1) +
                             message(HEAD, EMPTY, 0, 1, owner=1))
                if read_frame(peer) != message(GRANT, 0, 1, owner=1):
                    raise RuntimeError("Missing grant")
                peer.sendall(message(SEAL, 0, 0, 0, owner=1))
                m = WIRE.unpack(read_frame(peer))
                if m[:7] != (1, 2, RUN, EPOCH, 0, 0, 1) or m[7] not in (1, 2):
                    raise RuntimeError(f"Unexpected manifest {m}")
                for i in range(m[7]):
                    data = WIRE.unpack(read_frame(peer))
                    if data[:8] != (1, 1, RUN, EPOCH, 0, 0, 1, i+1):
                        raise RuntimeError(f"Unexpected record {data}")
                if defect == "bad-ack":
                    peer.sendall(WIRE.pack(1, 3, RUN, EPOCH, 0, 1, 0, m[7]+1, *([0]*6)))
                else:
                    peer.shutdown(socket.SHUT_WR)
                failed(coordinator)
                if coordinator.rounds:
                    raise RuntimeError("Wave committed without a valid receipt")
            failed(worker)

    # Stop reading after granting a 32768-event burst. A stalled receiver
    # must exert real TCP backpressure and the writer must time out.
    with group(binary) as spawn, listener() as gate:
        worker = spawn(Case(2, 6, timeout=800, budget=65536, trace=False).config(0, gate.getsockname()[1]))
        with gate.accept()[0] as conn:
            conn.settimeout(3)
            read_frame(conn)
            if read_frame(conn) != message(HEAD, 0, 0, 32768):
                raise RuntimeError("Missing burst head")
            conn.sendall(message(GRANT, 0, 32768))
            failed(worker)
            if not worker.blocked or not worker.sent:
                raise RuntimeError(f"Send buffer not saturated after {worker.sent} bytes and {worker.events} events")
    print(f"{binary.name} 13 disconnect, framing, deadline, process loss, receipt and pressure checks passed",
          flush=True)


def pipeline_checks(binary):
    # Owner 0 emits to owner 1 first and back to itself second. Hold the
    # first receipt until the second route has arrived. Both streams must
    # advance, but even a valid second receipt cannot open the barrier.
    case = Case(2, 2, mapping=19, timeout=2000)
    with group(binary) as spawn:
        root = spawn(case.config())
        addr = ("127.0.0.1", root.port())
        with socket.create_connection(addr, 3) as a, socket.create_connection(addr, 3) as b:
            for owner, conn in enumerate((a, b)):
                conn.sendall(message(HELLO, 2, 1, 4096, owner=owner) +
                             message(HEAD, EMPTY if owner else 0, 0, 1, owner=owner))
            for owner, conn in enumerate((a, b)):
                if read_frame(conn) != message(GRANT, 0, 1, owner=owner):
                    raise RuntimeError("Unexpected grant before two-route cut")
            first = WIRE.pack(1, 1, RUN, EPOCH, 0, 0, 1, 1, 0, 0, 2, 1, 1, 3)
            second = WIRE.pack(1, 1, RUN, EPOCH, 0, 0, 0, 1, 0, 1, 0, 2, 2, 5)
            a.sendall(message(OBS, 0, 0, 1, EMPTY, 1, 2, 0, 0) + first + second + message(SEAL, 0, 1, 2))
            b.sendall(message(SEAL, 0, 0, 0, owner=1))
            for dst, conn, expected in ((1, b, first), (0, a, second)):
                manifest = WIRE.pack(1, 2, RUN, EPOCH, 0, 0, dst, 1, *([0]*6))
                if read_frame(conn) != manifest or read_frame(conn) != expected:
                    raise RuntimeError(f"Incorrect route to owner {dst}")
            a.sendall(WIRE.pack(1, 3, RUN, EPOCH, 0, 0, 0, 1, *([0]*6)))
            # The first stream now supplies only part of a receipt.
            b.sendall(WIRE.pack(1, 3, RUN, EPOCH, 0, 1, 0, 1, *([0]*6))[:-1])
            b.shutdown(socket.SHUT_WR)
            failed(root)
            if root.rounds or any(frame[2:4] == (CONTROL, COMMIT) for frame in STAMPED.iter_unpack(root.frames)):
                raise RuntimeError("Missing receipt permitted commit")

    # Send a whole frame followed by an incomplete one in one write.
    # No bytes from the partial frame can count as a complete HEAD.
    with group(binary) as spawn:
        root = spawn(Case(1, 2, timeout=1000).config())
        with socket.create_connection(("127.0.0.1", root.port()), 3) as peer:
            peer.sendall(message(HELLO, 1, 1, 4096) + message(HEAD, 0, 0, 1)[:73])
            peer.shutdown(socket.SHUT_WR)
            failed(root)
            if root.sent:
                raise RuntimeError("Granted with a truncated buffered HEAD")
    print(f"{binary.name} concurrent routes, out-of-order receipt and partial buffered frame passed")


def tree_faults(binary):
    # A valid minimum alone cannot authorize a grant. Mutate every word
    # of the aggregate, including the two padding witnesses.
    case = Case(2, 2, timeout=1500, tree=True)
    join = message(JOIN, 2, 1, 4096)
    heads = message(HEADS, 3, 0, 0, 1, 0, EMPTY, EMPTY, EMPTY)
    for word in range(14):
        with group(binary) as spawn:
            root = spawn(case.config())
            with socket.create_connection(("127.0.0.1", root.port()), 3) as manager:
                bad = list(WIRE.unpack(heads))
                bad[word] ^= 1
                manager.sendall(join + WIRE.pack(*bad))
                manager.shutdown(socket.SHUT_WR)
                failed(root)
                if root.sent:
                    raise RuntimeError(f"Grant after corrupted group head word {word}")

    # Drive a real root across a two-route wave. A complete summary
    # cannot substitute for either individual receipt and vice versa.
    for defect in ("old-seal", "partial-seal", "missing-ack", "duplicate-ack",
                   "partial-mask", "old-settlement", "no-settlement"):
        with group(binary) as spawn:
            root = spawn(case.config())
            with socket.create_connection(("127.0.0.1", root.port()), 3) as manager:
                manager.sendall(join + heads)
                if read_frame(manager) != message(GRANT, 0, 1):
                    raise RuntimeError("Missing group grant")
                first = WIRE.pack(1, 1, RUN, EPOCH, 0, 0, 1, 1, 0, 0, 2, 1, 1, 3)
                second = WIRE.pack(1, 1, RUN, EPOCH, 0, 0, 0, 1, 0, 1, 0, 2, 2, 5)
                seal = message(SEALS, 1 if defect == "partial-seal" else 3, 1, 2,
                               epoch=EPOCH-1 if defect == "old-seal" else EPOCH)
                manager.sendall(message(OBS, 0, 0, 1, EMPTY, 1, 2, 0, 0) + first + second + seal)
                if not defect.endswith("seal"):
                    for dst, expected in ((1, first), (0, second)):
                        manifest = WIRE.pack(1, 2, RUN, EPOCH, 0, 0, dst, 1, *([0]*6))
                        if read_frame(manager) != manifest or read_frame(manager) != expected:
                            raise RuntimeError("Lost or reordered route")
                    if read_frame(manager) != message(ROUTES, 3, 2, 0):
                        raise RuntimeError("Wrong route certificate")
                    one, two = [WIRE.pack(1, 3, RUN, EPOCH, 0, src, 0, 1, *([0]*6)) for src in (1, 0)]
                    if defect == "duplicate-ack":
                        two = one
                    if defect == "missing-ack":
                        two = b""
                    end = message(SETTLED, 1 if defect == "partial-mask" else 3, 2, 0,
                                  wave=1 if defect == "old-settlement" else 0)
                    manager.sendall(one + two + (b"" if defect == "no-settlement" else end))
                manager.shutdown(socket.SHUT_WR)
                failed(root)
                if root.rounds or any(f[2:4] == (CONTROL, COMMIT) for f in STAMPED.iter_unpack(root.frames)):
                    raise RuntimeError(f"Early group commit after {defect}")
                if defect.endswith("seal") and root.sent != WIRE.size:
                    raise RuntimeError("Relayed before the last seal")

    # Empty input still requires all downstream shutdown confirmations.
    empty = Case(2, 3, timeout=1500, tree=True)
    for defect in ("lost-manager", "lost-leaf", "repeated-leaf"):
        with group(binary) as spawn:
            root = spawn(empty.config())
            branch = spawn(empty.config(port=root.port(), manager=0))
            address = ("127.0.0.1", branch.port())
            with socket.create_connection(address, 3) as a, socket.create_connection(address, 3) as b:
                for i, conn in enumerate((a, b)):
                    owner = 0 if defect == "repeated-leaf" else i
                    conn.sendall(message(HELLO, 2, 0, 4096, owner=owner) +
                                 message(HEAD, EMPTY, 0, 0, owner=owner))
                if defect != "repeated-leaf":
                    for i, conn in enumerate((a, b)):
                        if read_frame(conn) != message(STOP, 0, 0, owner=i):
                            raise RuntimeError("Failed to reach group shutdown")
                    if defect == "lost-manager":
                        branch.child.kill()
                        branch.finish(time.monotonic()+3, killed=True)
                    else:
                        a.sendall(message(DONE, 0, 0, 0))
                        b.shutdown(socket.SHUT_WR)
                        failed(branch)
                else:
                    failed(branch)
                failed(root)
    print(f"{binary.name} 24 hierarchy corruption, missing receipt, membership and shutdown checks passed",
          flush=True)


def check_graph(tmp, clever):
    graph = tmp/"group-graph"
    subprocess.run([clever, "c", HERE/"graph/main.clvr", "--exe", "-o", graph], cwd=ROOT, check=True)
    # For k leaves a branch has 2**k delivery subsets and one forwarded
    # state. Edges are the subset lattice plus one forwarding edge.
    states = edges = ends = 0
    for n in range(1, 9):
        width = Case(n, tree=True).span
        sizes = [min(width, n-i) for i in range(0, n, width)]
        count, transitions = 1, 0
        for k in sizes:
            transitions = transitions*(2**k+1) + count*(k*2**(k-1)+1)
            count *= 2**k+1
        states += count*3**n
        edges += transitions*3**n
        ends += 3**n
    result = subprocess.check_output([graph], text=True, timeout=90)
    if list(map(int, result.split())) != [states, edges, ends]:
        raise RuntimeError(f"Incomplete hierarchy state graph {result!r}")
    print(f"Group graph: {states} states, {edges} edges, {ends} unique terminal decisions")


def benchmark(binary, repetitions=5, family=5, tree=False):
    expected_waves = 24 if family == 5 else 3
    print(f"tree={tree} balanced workload with {3072//expected_waves} callbacks per wave")
    # The coordinator times only the live protocol, including shutdown,
    # independently of Python, compilation, process startup and oracle checks.
    print("workers,events,median_ms,events_per_sec,relative_to_one,peak_rss_sum_MiB,tcp_bytes,root_bytes")
    for width in (1, 2, 4, 8):
        samples = []
        for i in range(1+repetitions):
            _, result = simulate(binary, Case(width, family, trace=False, tree=tree))
            if result["callbacks"] != [3072//width] * width or result["waves"] != expected_waves:
                raise RuntimeError(f"Unexpected benchmark distribution {result}")
            if i:
                samples.append(result)
        ns = statistics.median(s["elapsed_ns"] for s in samples)
        if width == 1:
            baseline = ns
        memory = statistics.median(sum(s["rss_bytes"]) for s in samples)/2**20
        print(f"{width},3072,{ns/1e6:.3f},{3072e9/ns:.0f},{baseline/ns:.3f},"
              f"{memory:.2f},{samples[0]['traffic']},{samples[0]['root_bytes']}", flush=True)


def provenance(clever):
    digest = hashlib.sha256()
    for package in ("cluster", "causal", "distributed", "actors/src", "runtime",
                    "src", "acceptance/causal", "tests/dst/causal", "tests/dst/process",
                    "acceptance/dst"):
        for f in sorted((ROOT/package).rglob("*")):
            if f.is_file() and f.suffix in (".clvr", ".toml", ".py"):
                digest.update(f.relative_to(ROOT).as_posix().encode() + b"\0")
                digest.update(hashlib.sha256(f.read_bytes()).digest())
    return {"format": 1, "source_sha256": digest.hexdigest(),
            "clever": subprocess.check_output([clever, "--version"], text=True).strip()}


def seal_record(path, clever):
    report = path/"summary.json"
    summary = json.loads(report.read_text())
    summary.update(provenance(clever))
    summary["traces"] = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                         for p in sorted(path.glob("*.bin"))}
    report.write_text(json.dumps(summary, indent=2)+"\n")


def replay_processes(binary, clever, path, tmp):
    saved = json.loads((path/"summary.json").read_text())
    if any(saved.get(k) != v for k, v in provenance(clever).items()):
        raise RuntimeError("Process trace version, source or toolchain differs")
    case = Case(**saved["case"])
    if case != Case(4, 0, 3, (4 * 731) ^ 77, tree=case.tree):
        raise RuntimeError("Unexpected process trace configuration")
    destination = tmp/("observed-tree" if case.tree else "observed")
    _, actual = simulate(binary, case, destination)
    for key in ("events", "waves", "traffic", "root_bytes", "callbacks"):
        if saved[key] != actual[key]:
            raise RuntimeError(f"Replay changed {key}: {saved[key]} vs {actual[key]}")
    total = 0
    for current in sorted(destination.glob("*.bin")):
        original = (path/current.name).read_bytes()
        if hashlib.sha256(original).hexdigest() != saved["traces"][current.name]:
            raise RuntimeError(f"Damaged trace {current.name}")
        new = current.read_bytes()
        if len(original) != len(new):
            raise RuntimeError(f"Replay changed frame count for {current.name}")
        for i, (a, b) in enumerate(zip(STAMPED.iter_unpack(original), STAMPED.iter_unpack(new))):
            # Compare the channel and all bytes of the message. Only the
            # monotonic time of the actual OS write is allowed to differ.
            if a[1:] != b[1:]:
                raise RuntimeError(f"{current.name} frame {i}: expected {a[1:]}, got {b[1:]}")
            total += 1
    print(f"Replayed {total} frames across {case.width+1+case.managers} processes")
    if not case.tree:
        replay_processes(binary, clever, path/"tree", tmp)


def check_processes(tmp, clever, prove, record=None, bench=False, replay=None, profile=False):
    if not bench and not profile and replay is None:
        prove(tmp, "tests/dst/process/laws.clvr", 7)
        prove(tmp, "tests/dst/process/reduction.clvr", 10)
        check_graph(tmp, clever)
    binary = tmp/"process-node"
    subprocess.run([clever, "c", HERE/"main.clvr", "--exe", "-o", binary], cwd=ROOT, check=True)
    if replay is not None:
        replay_processes(binary, clever, replay, tmp)
        return
    if profile:
        from .profile_tcp import profile as measure
        measure(tmp, str(binary)+".c", simulate, Case)
        return
    if bench:
        benchmark(binary)
        benchmark(binary, family=7)
        benchmark(binary, tree=True)
        benchmark(binary, family=7, tree=True)
        return
    campaign(binary, record)
    if record:
        seal_record(record/"tree", clever)
        seal_record(record, clever)
        replay_processes(binary, clever, record, tmp)
    faults(binary)
    pipeline_checks(binary)
    tree_faults(binary)
    instrumented = tmp/"process-asan"
    subprocess.run(["clang", "-std=c11", "-O1", "-pthread", "-fsanitize=address,undefined",
                    "-fno-sanitize-recover=all", str(binary)+".c", "-o", instrumented],
                   cwd=ROOT, check=True)
    campaign(instrumented)
    faults(instrumented)
    pipeline_checks(instrumented)
    tree_faults(instrumented)
