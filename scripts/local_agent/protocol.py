"""Bounded UTF-8 NDJSON; chunk boundaries have no semantic meaning."""
import json

MAX_FRAME = 1024 * 1024


def encode(value):
    data = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',',':')).encode('utf-8') + b'\n'
    if len(data) > MAX_FRAME:
        raise ValueError('Nachricht zu groß; große Ergebnisse als Datei übertragen.')
    return data


def reject_constant(value):
    raise ValueError('Nicht-endliche Zahlen sind kein gültiges NDJSON.')


class Decoder:
    def __init__(self):
        self.pending = bytearray()

    def feed(self, data):
        # Process incrementally: a batch of legal frames can exceed MAX_FRAME.
        output = []
        for part in data.splitlines(keepends=True):
            self.pending.extend(part)
            if len(self.pending) > MAX_FRAME:
                raise ValueError('NDJSON-Nachricht überschreitet das Limit.')
            if self.pending.endswith(b'\n'):
                raw = bytes(self.pending[:-1]); self.pending.clear()
                value = json.loads(raw.decode('utf-8'), parse_constant=reject_constant)
                if not isinstance(value,dict) or (type(value.get('version')) is not int or value.get('version') != 1):
                    raise ValueError('Ungültige Protokollversion.')
                output.append(value)
        return output
