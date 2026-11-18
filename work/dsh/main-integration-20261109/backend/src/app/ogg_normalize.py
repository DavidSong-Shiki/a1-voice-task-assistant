"""Normalize the trailing empty EOS page emitted by DingTalk native recording."""


def normalize_trailing_empty_eos(data: bytes) -> bytes:
    """Return malformed or unaffected Ogg data unchanged."""
    pages = []
    offset = 0
    while offset < len(data):
        if (offset + 27 > len(data) or data[offset:offset + 4] != b'OggS'
                or data[offset + 4] != 0):
            return data
        header_end = offset + 27 + data[offset + 26]
        if header_end > len(data):
            return data
        payload_size = sum(data[offset + 27:header_end])
        end = header_end + payload_size
        if end > len(data):
            return data
        pages.append((offset, end, payload_size))
        offset = end

    if len(pages) < 2:
        return data
    last, _, payload_size = pages[-1]
    previous, previous_end, _ = pages[-2]
    if (not data[last + 5] & 4 or payload_size != 0
            or data[previous + 5] & 4
            or data[previous + 14:previous + 18] != data[last + 14:last + 18]):
        return data

    page = bytearray(data[previous:previous_end])
    page[5] |= 4
    page[6:14] = data[last + 6:last + 14]
    page[22:26] = b'\x00' * 4
    crc = 0
    for byte in page:
        crc ^= byte << 24
        for _ in range(8):
            crc = ((crc << 1) ^ (0x04c11db7 if crc & 0x80000000 else 0)) & 0xffffffff
    page[22:26] = crc.to_bytes(4, 'little')
    return data[:previous] + bytes(page)
