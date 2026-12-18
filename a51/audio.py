"""PS2 ADPCM decoding and WAV building."""
import struct
import numpy as np
from . import formats as F

C1 = np.array([0, 60, 115, 98, 122]) / 64.0
C2 = np.array([0, 0, -52, -55, -60]) / 64.0


def _responses():
    L, U, V = np.zeros((5, 28, 28)), np.zeros((5, 28)), np.zeros((5, 28))
    for f in range(5):
        def run(x, s1, s2):
            out = []
            for v in x:
                y = v + s1 * C1[f] + s2 * C2[f]
                s1, s2 = y, s1
                out.append(y)
            return out
        for j in range(28):
            L[f, :, j] = run(np.eye(28)[j], 0, 0)
        U[f], V[f] = run(np.zeros(28), 1, 0), run(np.zeros(28), 0, 1)
    return L, U, V


_L, _U, _V = _responses()


def adpcm(raw, n):
    """-> int16[n]. Each 28-sample block is linear in its input and the two previous samples, so blocks are
    decoded together and only the two carried samples are walked one block at a time."""
    nb = min(len(raw) // 16, (n + 27) // 28)
    out = np.zeros(n, np.int16)
    if not nb:
        return out
    a = np.frombuffer(raw, np.uint8, nb * 16).reshape(-1, 16)
    sh, f = np.minimum(a[:, 0] & 15, 12).astype(int), np.minimum(a[:, 0] >> 4, 4).astype(int)
    x = np.empty((nb, 28))
    x[:, 0::2], x[:, 1::2] = a[:, 2:] & 15, a[:, 2:] >> 4
    x[x > 7] -= 16
    x *= (4096.0 / (1 << sh))[:, None]
    for k in range(5):
        m = f == k
        if k and m.any():
            x[m] = x[m] @ _L[k].T
    y26, y27 = x[:, 26].tolist(), x[:, 27].tolist()
    u26, u27, v26, v27 = (q[f].tolist() for q in (_U[:, 26], _U[:, 27], _V[:, 26], _V[:, 27]))
    s1 = s2 = 0.0
    A, B = [], []
    for i in range(nb):
        A.append(s1)
        B.append(s2)
        s1, s2 = y27[i] + u27[i] * s1 + v27[i] * s2, y26[i] + u26[i] * s1 + v26[i] * s2
        s1 = 32767.0 if s1 > 32767 else -32768.0 if s1 < -32768 else s1
        s2 = 32767.0 if s2 > 32767 else -32768.0 if s2 < -32768 else s2
    x += np.array(A)[:, None] * _U[f] + np.array(B)[:, None] * _V[f]
    y = np.clip(x, -32768, 32767).astype(np.int16).ravel()[:n]
    out[:len(y)] = y
    return out


def decode(data, k):
    """-> (meta, int16[n, channels])"""
    q = F.audiopkg(data)[k]
    if q["inter"]:
        raw = data[q["offs"][0]:q["offs"][0] + q["size"]]
        B = 32768
        ch = [b"".join(raw[o:o + B] for o in range(c * B, len(raw), 2 * B)) for c in (0, 1)]
    else:
        ch = [data[o:o + q["size"]] for o in q["offs"]]
    return q, np.stack([adpcm(c, q["n"]) for c in ch], 1)


def wav(pcm, rate):
    c = pcm.shape[1]
    b = pcm.astype("<i2").tobytes()
    return b"RIFF" + struct.pack("<I", 36 + len(b)) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, c, rate, rate * c * 2, c * 2, 16) + b"data" + struct.pack("<I", len(b)) + b
