"""The small subset of protobuf wire encoding used by Antigravity CLI histories."""


def _varint(value):
    out = bytearray()
    while value >= 128:
        out.append(128 | (value & 127))
        value >>= 7
    out.append(value)
    return bytes(out)


def field(number, value):
    if isinstance(value, int):
        if value < 0:
            raise ValueError("Negative protobuf integer")
        return _varint(number << 3) + _varint(value)
    if isinstance(value, str):
        value = value.encode("utf-8")
    return _varint(number << 3 | 2) + _varint(len(value)) + value


def _read_int(buf, pos):
    value = 0
    for shift in range(0, 70, 7):
        if pos == len(buf):
            break
        byte = buf[pos]
        pos += 1
        if shift == 63 and byte > 1:
            break
        value |= (byte & 127) << shift
        if byte < 128:
            return value, pos
    raise ValueError("Invalid Antigravity protobuf integer")


def fields(buf):
    """Yield tags lazily. Discard unknown fields without decoding their contents."""
    pos = 0
    while pos < len(buf):
        key, pos = _read_int(buf, pos)
        number, wire = key >> 3, key & 7
        if not 0 < number < 2**29 or wire not in (0, 1, 2, 5):
            raise ValueError("Unsupported Antigravity protobuf tag")
        if wire == 0:
            value, pos = _read_int(buf, pos)
        else:
            if wire == 2:
                size, pos = _read_int(buf, pos)
            else:
                size = 8 if wire == 1 else 4
            end = pos + size
            if end > len(buf):
                raise ValueError("Truncated Antigravity protobuf field")
            value, pos = buf[pos:end], end
        yield number, value


def value_at(buf, *path):
    for key in path:
        if not isinstance(buf, bytes):
            raise ValueError("Invalid Antigravity protobuf message")
        buf = next((value for number, value in fields(buf) if number == key), None)
        if buf is None:
            break
    return buf
