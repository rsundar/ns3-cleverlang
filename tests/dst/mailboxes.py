"""The simulator-specific adapter for the standalone actor conformance runner."""
from conformance.check import pack, ROW
from conformance.host import execute
from conformance.oracle import A, B, ARM, IDLE, MAX, MOVE, OK, SEND, SPAWN, STEP


def check_mailboxes(tmp, reference):
    """Replay the serial corpus as actor traffic. Only the serial engine
    chooses dispatch order. A pending child must have a matching emission.
    """
    tape = bytearray()
    checks = []
    batches = reference.split(b"profile=")[1:]
    for batch in batches:
        key, *lines = batch.splitlines()
        records = [tuple(map(int, line.split())) for line in lines]
        destinations = {label // 3: ctx for _, label, _, ctx, *_ in records if label % 3 == 1}
        tape.extend(pack((0, 0, 64)))
        for side, count, base in ((1, len(destinations), A), (2, 3, B)):
            for i in range(count):
                tape.extend(pack((SPAWN, side)))
                checks.append((key, -1, (base + i,)))
        for tick, label, _, context, payload, before, after, child in records:
            packet, phase = divmod(label, 3)
            dest = destinations[packet]
            owner = B + dest
            if phase:
                if context != dest or tick >= 1 << 32:
                    raise RuntimeError(f"invalid destination or tick {key} {label}")
                sender = A + packet if phase == 1 else owner
                tape.extend(pack((ARM, 2, owner, label, MAX)))
                checks.append((key, label, (OK,)))
                tape.extend(pack((STEP, 2)))
                checks.append((key, label, (OK, 1, sender, owner, label,
                                            (tick << 32) | payload, 0)))
            if child != MAX:
                if child >= 1 << 32 or phase == 2:
                    raise RuntimeError(f"invalid child {key} {label}")
                side, src = (1, A + packet) if phase == 0 else (2, owner)
                tape.extend(pack((SEND, side, src, owner, label + 1, (child << 32) | payload)))
                checks.append((key, label, (OK,)))
                if side == 1:
                    tape.extend(pack((MOVE, 1)))
                    checks.append((key, label, (OK,)))
        # Capture the state before the next reset so no residual mail can hide.
        tape.extend(pack((STEP, 2)))
        checks.append((key, -2, (IDLE,)))
    raw = execute(tmp / "actor-node", tape)
    if len(raw) != len(checks) * ROW.size:
        raise RuntimeError("incomplete serial mailbox replay")
    for (key, label, expected), got in zip(checks, ROW.iter_unpack(raw)):
        if got[:len(expected)] != expected or (label == -2 and any(got[i] for i in (8, 9, 16, 17))):
            raise RuntimeError(f"actor mailbox {key!r} label={label} expected {expected}, got {got}")
    print(f"Actors: {len(batches)} serial workloads, {len(checks)} mailbox operations matched and drained")
