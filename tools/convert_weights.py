"""Packs realesr-general-x4v3.pth into src/realesr_x4v3.bin, ready for the GPU.

usage: python3 -I tools/convert_weights.py <file.pth> <out.bin>

Needs numpy only. The .pth is a pickle, so it is read with an unpickler that
can build float tensors and nothing else.

Layout: 34 layers x 16 output groups (the last layer has 12), one std140
uniform block per group at a fixed stride:
    mat4 w[inGroups * 9];  vec4 bias;  vec4 slope;
"""
import collections
import pickle
import sys
import zipfile

import numpy as np

FEATURES, LAYERS, STRIDE = 64, 34, 9472


def load_state(path):
    archive = zipfile.ZipFile(path)
    prefix = archive.namelist()[0].split("/")[0]

    class FloatStorage:
        pass

    def rebuild(storage, offset, size, stride, *_):
        count = int(np.prod(size))
        expected = tuple(int(np.prod(size[i + 1:])) for i in range(len(size)))
        assert tuple(stride) == expected, "unexpected tensor layout"
        return storage[offset:offset + count].reshape(size).copy()

    class Reader(pickle.Unpickler):
        def find_class(self, module, name):
            if (module, name) == ("collections", "OrderedDict"):
                return collections.OrderedDict
            if (module, name) == ("torch", "FloatStorage"):
                return FloatStorage
            if (module, name) == ("torch._utils", "_rebuild_tensor_v2"):
                return rebuild
            raise pickle.UnpicklingError("refused: %s.%s" % (module, name))

        def persistent_load(self, pid):
            kind, storage_type, key, _device, count = pid
            assert kind == "storage" and storage_type is FloatStorage and str(key).isdigit()
            data = np.frombuffer(archive.read("%s/data/%s" % (prefix, key)), "<f4")
            assert len(data) == count
            return data

    with archive.open(prefix + "/data.pkl") as handle:
        state = Reader(handle).load()
    return state.get("params_ema", state.get("params", state))


def layers(state):
    """[(weight[out, in, 3, 3], bias[out], slope[out] or None)]"""
    assert len(state) == 33 * 3 + 2, "not the 32-convolution compact model"
    result = []
    for index in range(LAYERS):
        weight = state["body.%d.weight" % (2 * index)]
        bias = state["body.%d.bias" % (2 * index)]
        slope = state["body.%d.weight" % (2 * index + 1)] if index < LAYERS - 1 else None
        assert weight.shape == (48 if index == LAYERS - 1 else FEATURES,
                                3 if index == 0 else FEATURES, 3, 3)
        result.append((weight, bias, slope))
    return result


def pack(net):
    chunks = []
    for index, (weight, bias, slope) in enumerate(net):
        outputs, inputs = weight.shape[:2]
        if inputs == 3:                                 # RGB, the fourth channel is zero
            weight = np.concatenate([weight, np.zeros((outputs, 1, 3, 3), "<f4")], axis=1)
            inputs = 4
        for group in range(outputs // 4):
            block = weight[group * 4:group * 4 + 4].reshape(4, inputs // 4, 4, 9)
            # (row, k, column, tap) -> (k, tap, column, row): column-major mat4s
            matrices = block.transpose(1, 3, 2, 0)
            tail = np.ones(4, "<f4") if slope is None else slope[group * 4:group * 4 + 4]
            data = np.concatenate([matrices.ravel(), bias[group * 4:group * 4 + 4], tail])
            raw = data.astype("<f4").tobytes()
            chunks.append(raw + b"\0" * (STRIDE - len(raw)))
    return b"".join(chunks)


if __name__ == "__main__":
    blob = pack(layers(load_state(sys.argv[1])))
    with open(sys.argv[2], "wb") as out:
        out.write(blob)
    print(len(blob), "bytes")
