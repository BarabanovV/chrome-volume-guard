import array
import ctypes as c
import math
import os
from pathlib import Path

PA_SAMPLE_FLOAT32LE = 5
PA_STREAM_PLAYBACK = 1


class SampleSpec(c.Structure):
    _fields_ = [('format', c.c_int), ('rate', c.c_uint32), ('channels', c.c_uint8)]


class BufferAttr(c.Structure):
    _fields_ = [(name, c.c_uint32) for name in ('maxlength', 'tlength', 'prebuf', 'minreq', 'fragsize')]


def play():
    root = Path.cwd()
    if (root.parent != Path('/tmp') or not root.name.startswith('pw-test-')
            or os.environ.get('PULSE_SERVER') != f'unix:{root}/run/pulse/native'):
        raise RuntimeError('Run the isolated lab instead')
    lib = c.CDLL('libpulse-simple.so.0')
    lib.pa_simple_new.restype = c.c_void_p
    lib.pa_simple_new.argtypes = [c.c_char_p, c.c_char_p, c.c_int, c.c_char_p, c.c_char_p,
                                  c.POINTER(SampleSpec), c.c_void_p, c.POINTER(BufferAttr), c.POINTER(c.c_int)]
    lib.pa_simple_write.argtypes = [c.c_void_p, c.c_char_p, c.c_size_t, c.POINTER(c.c_int)]
    lib.pa_simple_free.argtypes = [c.c_void_p]
    lib.pa_simple_free.restype = None
    samples = array.array('f', (0.125 * math.sin(math.tau * (i // 2) / 48) for i in range(96)))
    chunk = samples.tobytes() * 10
    spec = SampleSpec(PA_SAMPLE_FLOAT32LE, 48000, 2)
    attr = BufferAttr(-1, 4 * len(chunk), -1, -1, -1)
    err = c.c_int()
    stream = lib.pa_simple_new(os.environ['PULSE_SERVER'].encode(), b'GainLab', PA_STREAM_PLAYBACK,
                               b'DuckingLab', b'Tone', c.byref(spec), None, c.byref(attr), c.byref(err))
    if not stream:
        raise RuntimeError(f'pa_simple_new failed: {err.value}')
    try:
        while lib.pa_simple_write(stream, chunk, len(chunk), c.byref(err)) == 0:
            pass
        raise RuntimeError(f'pa_simple_write failed: {err.value}')
    finally:
        lib.pa_simple_free(stream)


if __name__ == '__main__':
    play()
