#!/usr/bin/env python3
"""Fake ESP32 with an OpenPrintTag reader, to test the MINI firmware without the hardware.

Start:  python3 fake_reader.py          (port 80; the firmware always uses port 80)

The printer sends POST /api/v1/nfc every second. This program answers like the real reader, with the
same DSDL messages as over CAN. The state (also the consumed weight) is kept in fake_reader.json.
See README.md for the test steps.
"""
import argparse
import json
import pathlib
import socketserver
import struct
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler

STATE = pathlib.Path(__file__).with_name("fake_reader.json")

# The two fake spools. Numbers = fields of the OpenPrintTag main section.
SPOOLS = {
    "1": {
        "name": "Prusament PLA Test Orange, 1000 g",
        "uid": "e004010801020304",
        "main": {
            8: 0,  # material_class FFF
            9: 0,  # material_type PLA
            10: "PLA Test Orange",
            11: "Prusament",
            52: "PLA",
            16: 1000,  # nominal_netto_full_weight, g
            17: 1012,  # actual_netto_full_weight, g
            53: 335000,  # nominal_full_length, mm
            54: 339000,  # actual_full_length, mm
            18: 193,  # empty_container_weight, g
            19: bytes([0xFA, 0x68, 0x31]),  # primary_color
            29: 1.24,  # density
            30: 1.75,  # filament_diameter
            34: 205, 35: 225, 36: 170,  # nozzle min/max/preheat
            37: 40, 38: 60,  # bed min/max
        },
    },
    "2": {
        "name": "Testbrand PETG Blue, 500 g",
        "uid": "e004010805060708",
        "main": {
            8: 0, 9: 1, 10: "PETG Test Blue", 11: "Testbrand", 52: "PETG",
            16: 500, 53: 163000,
            19: bytes([0x1E, 0x5A, 0xC8]),
            29: 1.27, 30: 1.75,
            34: 230, 35: 250, 36: 170, 37: 70, 38: 90,
        },
    },
}
FIELD_NAMES = {
    1: {0: "instance_uuid", 1: "package_uuid", 2: "material_uuid", 3: "brand_uuid", 4: "gtin", 8: "material_class",
        9: "material_type", 10: "material_name", 11: "brand_name", 16: "nominal_netto_full_weight",
        17: "actual_netto_full_weight", 18: "empty_container_weight", 19: "primary_color", 28: "tags", 29: "density",
        30: "filament_diameter", 31: "hardness_shore_a", 32: "hardness_shore_d", 34: "min_print_temperature",
        35: "max_print_temperature", 36: "preheat_temperature", 37: "min_bed_temperature", 38: "max_bed_temperature",
        39: "min_chamber_temperature", 40: "max_chamber_temperature", 41: "chamber_temperature",
        52: "material_abbreviation", 53: "nominal_full_length", 54: "actual_full_length"},
    2: {0: "consumed_weight"},
}

# prusa3d.nfc.util.ReaderError
NOT_PRESENT, WRONG_TYPE, WRITE_PROTECTED, OTHER, NOT_IMPLEMENTED, RADIO_DISABLED, NO_ERROR = 0, 1, 2, 6, 7, 8, 255


def encode_value(value, value_type):
    """prusa3d.nfc.util.Value for the requested ValueType, or None if the type does not fit."""
    is_int = isinstance(value, int)
    if value_type == 1 and is_int:
        return struct.pack("<Bi", 1, value)
    if value_type == 2 and is_int:
        return struct.pack("<Bq", 2, value)
    if value_type == 3 and isinstance(value, (int, float)):
        return struct.pack("<Bf", 3, value)
    if value_type == 5 and isinstance(value, str):
        data = value.encode()
        return bytes([4, len(data)]) + data
    if value_type == 6 and isinstance(value, bytes):
        return bytes([5, len(value)]) + value
    if value_type == 7 and isinstance(value, list):
        return bytes([6, len(value)]) + struct.pack(f"<{len(value)}H", *value)
    return None


def log(text):
    print(time.strftime("%H:%M:%S ") + text, flush=True)


class Reader:
    def __init__(self):
        self.lock = threading.RLock()
        self.session = None  # session number of the printer; another number = the printer restarted
        self.radio = False
        self.on_reader = None  # spool that is "on the reader" now
        self.known = None  # [tag id, spool] as reported to the printer, until forget_tag
        self.lost_sent = False
        self.next_tag = 0
        self.next_event = 0
        self.consumed = {}
        self.queue = []  # [(event id, bytes)]; the first one is repeated until it is accepted
        self.last_request = None
        self.last_contact = 0.0
        self.online = False
        try:
            saved = json.loads(STATE.read_text())
        except (OSError, ValueError):
            return
        for key in ("session", "radio", "on_reader", "known", "lost_sent", "next_tag", "next_event", "consumed"):
            setattr(self, key, saved.get(key, getattr(self, key)))
        self.queue = [(n, bytes.fromhex(data)) for n, data in saved.get("queue", [])]

    def save(self):
        keys = ("session", "radio", "on_reader", "known", "lost_sent", "next_tag", "next_event", "consumed")
        state = {k: getattr(self, k) for k in keys}
        state["queue"] = [(n, data.hex()) for n, data in self.queue]
        STATE.write_text(json.dumps(state, indent=1))

    def push(self, data):
        self.next_event = self.next_event % 0xFFFF + 1
        self.queue.append((self.next_event, struct.pack("<H", self.next_event) + data))

    def update_tag(self):
        """Reports a new or a lost tag. A new one only after the printer forgot the previous one."""
        if not self.radio:
            return
        if self.known is None and self.on_reader:
            self.next_tag = (self.next_tag + 1) % 256
            self.known, self.lost_sent = [self.next_tag, self.on_reader], False
            spool = SPOOLS[self.on_reader]
            self.push(bytes([1, self.next_tag, 0]) + bytes.fromhex(spool["uid"]))
            log(f"-> tag {self.next_tag} detected: {spool['name']}")
        elif self.known and not self.lost_sent and self.known[1] != self.on_reader:
            self.lost_sent = True
            self.push(bytes([2, self.known[0]]))
            log(f"-> tag {self.known[0]} lost")

    def place(self, spool):
        with self.lock:
            self.on_reader = spool
            log(f"on the reader: {SPOOLS[spool]['name']}" if spool else "on the reader: nothing")
            if not self.radio:
                log("   (the printer has not enabled the reader yet)")
            self.update_tag()
            self.save()

    def tag_error(self, tag):
        if not self.radio:
            return RADIO_DISABLED
        if not self.known or self.known[0] != tag or self.known[1] != self.on_reader:
            return OTHER
        return None

    def read_field(self, body):
        tag, section, field, value_type = struct.unpack_from("<BBHB", body)
        name = FIELD_NAMES.get(section, {}).get(field, f"section {section} field {field}")
        error = self.tag_error(tag)
        if error is None:
            spool = self.known[1]
            value = SPOOLS[spool]["main"].get(field) if section == 1 else None
            if section == 2 and field == 0:
                value = self.consumed.get(spool)
            if value is None:
                error = NOT_PRESENT
            else:
                encoded = encode_value(value, value_type)
                if encoded is None:
                    error = WRONG_TYPE
                else:
                    log(f"   read {name} = {value.hex() if isinstance(value, bytes) else value}")
                    return bytes([1, 0]) + encoded
        log(f"   read {name}: " + ("not on the tag" if error == NOT_PRESENT else f"error {error}"))
        return bytes([1, 1, error])

    def write_field(self, body):
        tag, section, field, kind = struct.unpack_from("<BBHB", body)
        error = self.tag_error(tag)
        if error is None and (section, field, kind) != (2, 0, 3):
            error = WRITE_PROTECTED if section != 2 else NOT_IMPLEMENTED
        if error is not None:
            log(f"   write section {section} field {field}: error {error}")
            return bytes([2, error])
        value = struct.unpack_from("<f", body, 5)[0]
        self.consumed[self.known[1]] = value
        log(f"   WRITE consumed_weight = {value:.3f} g")
        return bytes([2, NO_ERROR])

    def request(self, data):
        request_id, kind = struct.unpack_from("<HB", data)
        body = data[3:]
        result = bytes([0])  # empty result
        if kind == 0:
            result = self.read_field(body)
        elif kind == 1:
            result = self.write_field(body)
        elif kind == 2:  # reset_state
            log("   reset")
            self.queue.clear()
            self.known = None
        elif kind == 4:  # forget_tag
            log(f"   forget tag {body[0]}")
            if self.known and self.known[0] == body[0]:
                self.known = None
        elif kind in (10, 11):
            self.radio = kind == 10
            log(f"   reader {'on' if self.radio else 'off'}")
            if not self.radio:
                self.known = None
        elif kind == 13:  # get_tag_uid
            error = self.tag_error(body[0])
            uid = bytes([0]) + bytes.fromhex(SPOOLS[self.known[1]]["uid"]) if error is None else bytes([1, error])
            result = bytes([8]) + uid
        elif kind in (5, 6, 7, 8, 9):
            log(f"   request {kind} is not supported by the fake reader")
            result = {5: bytes([3, 1]), 6: bytes([5]), 7: bytes([4, 1]), 8: bytes([6]), 9: bytes([7])}[kind]
            result += bytes([NOT_IMPLEMENTED])
        self.push(struct.pack("<BH", 0, request_id) + result)
        self.update_tag()

    def exchange(self, body):
        with self.lock:
            session, accept_size = struct.unpack_from("<IB", body)
            accept, request = body[5:5 + accept_size], body[5 + accept_size:]
            if len(accept) != accept_size:
                raise ValueError("message too short")
            if session != self.session:
                log(f"printer (re)start, session {session:08x}")
                self.session, self.radio, self.known, self.last_request = session, False, None, None
                self.queue.clear()
            if accept and self.queue and self.queue[0][0] == struct.unpack("<H", accept)[0]:
                self.queue.pop(0)
            # Same request again = our answer got lost; do not execute it twice
            if request and request != self.last_request:
                self.last_request = request
                self.request(request)
            self.update_tag()
            if accept or request:
                self.save()
            return self.queue[0][1] if self.queue else b""

    def contact(self, address):
        self.last_contact = time.monotonic()
        if not self.online:
            self.online = True
            log(f"printer connected: {address}")

    def watch(self):
        while True:
            time.sleep(1)
            if self.online and time.monotonic() - self.last_contact > 6:
                self.online = False
                log("nothing from the printer for 6 s")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 30
    reader = None

    def log_message(self, *args):
        pass

    def reply(self, status, body):
        # Send head and body in one go
        head = (f"HTTP/1.1 {status}\r\nContent-Type: application/octet-stream\r\n"
                f"Content-Length: {len(body)}\r\nConnection: keep-alive\r\n\r\n")
        self.wfile.write(head.encode() + body)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        if self.path != "/api/v1/nfc":
            log(f"unknown path {self.path}")
            return self.reply("404 Not Found", b"")
        try:
            answer = self.reader.exchange(body)
        except (struct.error, ValueError, IndexError) as error:
            log(f"unreadable message ({error}): {body.hex()}")
            return self.reply("400 Bad Request", b"")
        self.reader.contact(self.client_address[0])
        self.reply("200 OK", answer)

    def do_GET(self):
        self.reply("200 OK", b"fake reader is running\n")


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], OSError):
            super().handle_error(request, client_address)


HELP = "1 = PLA spool on the reader, 2 = PETG spool, 0 = remove the spool, s = status, q = quit"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=80)
    args = parser.parse_args()
    reader = Handler.reader = Reader()
    server = Server(("0.0.0.0", args.port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    threading.Thread(target=reader.watch, daemon=True).start()
    log(f"fake reader listens on port {args.port}")
    print(HELP, flush=True)
    try:
        for line in sys.stdin:
            key = line.strip().lower()
            if key in SPOOLS or key == "0":
                reader.place(key if key != "0" else None)
            elif key == "s":
                spool = SPOOLS[reader.on_reader]["name"] if reader.on_reader else "nothing"
                log(f"printer {'connected' if reader.online else 'not connected'}, reader "
                    f"{'on' if reader.radio else 'off'}, on the reader: {spool}, consumed: "
                    + (", ".join(f"spool {k}: {v:.3f} g" for k, v in reader.consumed.items()) or "nothing yet"))
            elif key == "q":
                return
            elif key:
                print(HELP, flush=True)
        threading.Event().wait()  # no keyboard: keep running
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
