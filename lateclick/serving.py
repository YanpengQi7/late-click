"""How the small servers of this package start and end as commands."""
import os
import sys


def serve(make, host, port):
    """Makes the server, prints its port and serves until Ctrl+C. If the port cannot be used: one line and exit code 1."""
    try:
        try:
            server = make()
        except (OSError, OverflowError) as e:  # OverflowError: a port above 65535
            sys.exit("late-click: cannot listen on %s:%d: %s" % (host, port, os.strerror(e.errno) if getattr(e, "errno", None) else e))
        print(server.server_address[1], flush=True)
        server.serve_forever()
    except KeyboardInterrupt:  # it can come right after the port was printed, before serve_forever() has begun
        sys.exit(130)
