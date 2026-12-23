"""Turns a text into 384 numbers, so that texts with a like meaning lie close
together. The model (all-MiniLM-L6-v2) runs here, on the CPU. Nothing is sent
anywhere. The Dockerfile puts its two files in place.
"""

import os
import re
from pathlib import Path

import numpy as np

os.environ["ORT_DISABLE_TELEMETRY"] = "1"  # must come before the import: it reports to Microsoft by default
import onnxruntime  # noqa: E402
from tokenizers import Tokenizer  # noqa: E402

FOLDER = Path(os.environ.get("TEXT_MODEL", "/models/all-MiniLM-L6-v2"))
SIZE = 384
MAX_TOKENS = 256  # what the model was trained for. Longer texts are cut.


class TextModel:
    def __init__(self, folder: Path = FOLDER):
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = 1  # one short text takes milliseconds
        self._words = Tokenizer.from_file(folder / "tokenizer.json").compile()
        self._net = onnxruntime.InferenceSession(folder / "model.onnx", options)

    def vector(self, text: str) -> np.ndarray:
        """Length 1, so the angle between two texts is all that counts."""
        ids = np.array([self._words.encode(text, padding=None).ids[:MAX_TOKENS]], dtype=np.int64)
        inputs = {"input_ids": ids, "attention_mask": np.ones_like(ids), "token_type_ids": np.zeros_like(ids)}
        average = self._net.run(None, inputs)[0][0].mean(axis=0)
        return average / np.linalg.norm(average)


def plain(text: str) -> str:
    """CRAH-1 and CRAH-2 are the same machine twice. What happened to one is a
    lesson for the other, so the number must not decide what is found."""
    return re.sub(r"\bcrah[-_ ]?\d\b", "CRAH air handler", text, flags=re.IGNORECASE)
