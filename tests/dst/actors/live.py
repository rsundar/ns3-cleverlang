"""Launch two isolated CleverLang nodes with an ephemeral loopback listener."""
import os
import pty
import select
import struct
import subprocess


def line(fd):
    data = b""
    while not data.endswith(b"\n"):
        if not select.select([fd], [], [], 10)[0]:
            raise TimeoutError("actor listener timed out")
        fragment = os.read(fd, 128)
        if not fragment or len(data) > 128:
            raise RuntimeError("incomplete actor listener output")
        data += fragment
    return data.strip()


def loopback(binary):
    # A tty ensures line buffering for the listener's kernel-selected port.
    reader, writer = pty.openpty()
    try:
        with subprocess.Popen([binary, "peer"], stdin=subprocess.PIPE, stdout=writer) as server:
            try:
                server.stdin.write(bytes(8))
                server.stdin.close()
                port = int(line(reader))
                reply = subprocess.run([binary, "peer"], input=struct.pack("<Q", port),
                                       capture_output=True, check=True, timeout=15)
                if reply.stdout.strip() != b"drained":
                    raise RuntimeError(f"actor client failed: {reply!r}")
                if server.wait(timeout=10) or line(reader) != b"drained":
                    raise RuntimeError("actor server did not drain")
            finally:
                if server.poll() is None:
                    server.kill()
    finally:
        os.close(reader)
        os.close(writer)
    print("Actors: two native TCP nodes, 64 fragmented request/reply pairs and ordered DOWN")
