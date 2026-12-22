import re


def rgb(value):
    if not re.fullmatch("#[a-fA-F0-9]{6}", value):
        raise ValueError("Expected a six-digit jersey hex color")
    return tuple(bytes.fromhex(value[1:]))


def luminance(channels):
    def linear(c):
        s = c / 255
        return s / 12.92 if s <= 0.04045 else ((s + 0.055) / 1.055) ** 2.4

    return sum(
        weight * linear(c) for weight, c in zip((0.2126, 0.7152, 0.0722), channels)
    )


def backdrop(value):
    # Leave headroom for the knit highlights and secondary text.
    source = rgb(value)
    for step in range(100, -1, -1):
        mixed = bytes(
            round(c * step / 100 + t * (1 - step / 100))
            for c, t in zip(source, (12, 24, 43))
        )
        if luminance(mixed) <= 0.115:
            return "#" + mixed.hex()
