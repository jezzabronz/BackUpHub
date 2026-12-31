"""Started by rsync in place of ssh. Joins rsync's pipes to the socket given as the first argument."""
import os
import socket
import sys
import threading

# rsync hands these over in non-blocking mode, where a busy moment looks like an error.
os.set_blocking(0, True)
os.set_blocking(1, True)
s = socket.socket(socket.AF_UNIX)
s.connect(sys.argv[1])


def outgoing():
    try:
        while data := os.read(0, 65536):
            s.sendall(data)
        s.shutdown(socket.SHUT_WR)
    except OSError:
        pass


threading.Thread(target=outgoing, daemon=True).start()
try:
    while data := s.recv(65536):
        while data:
            data = data[os.write(1, data):]
except OSError:
    pass
os._exit(0)
