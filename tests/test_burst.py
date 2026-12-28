"""Many requests at once: their connections wait in line instead of being turned away."""
import socket

import app


def test_a_burst_of_connections_waits_in_line():
    srv = app.Server(("127.0.0.1", 0), app.Handler)          # it takes none of them yet
    held = []
    try:
        for _ in range(40):
            held.append(socket.create_connection(srv.server_address, 0.4))
    except OSError:
        pass
    finally:
        for s in held:
            s.close()
        srv.server_close()
    assert len(held) == 40
