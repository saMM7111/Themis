from functools import lru_cache
from hashlib import file_digest
from itertools import batched
from pathlib import Path

import numpy as np

from app.config import get_settings

MODEL_REVISION = "5c38ec7c405ec4b44b94cc5a9bb96e735b38267a"
EMBEDDING_PROFILE = f"bge-small-en-v1.5:{MODEL_REVISION}:cls-v1"
MODEL_DIGESTS = {
    "model.onnx": "828e1496d7fabb79cfa4dcd84fa38625c0d3d21da474a00f08db0f559940cf35",
    "tokenizer.json": "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66",
}
DIMENSIONS = 384
MAX_PAYLOAD = 510
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "


class EmbeddingModel:
    def __init__(self, directory: Path):
        import onnxruntime
        from tokenizers import Tokenizer

        onnxruntime.disable_telemetry_events()
        for name, expected in MODEL_DIGESTS.items():
            with (directory / name).open("rb") as artifact:
                if file_digest(artifact, "sha256").hexdigest() != expected:
                    raise ValueError(f"Model artifact checksum mismatch: {name}")

        self.tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json"))
        self.tokenizer.no_truncation()
        self.tokenizer.no_padding()
        self.cls = self.tokenizer.token_to_id("[CLS]")
        self.sep = self.tokenizer.token_to_id("[SEP]")
        self.pad = self.tokenizer.token_to_id("[PAD]")
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        self.session = onnxruntime.InferenceSession(
            str(directory / "model.onnx"), options, providers=["CPUExecutionProvider"]
        )

    def passage_tokens(self, path: str, symbol: str | None, content: str):
        context = self.tokenizer.encode(f"{path}\n{symbol or ''}\n", add_special_tokens=False).ids[:120]
        tokens = self.tokenizer.encode(content, add_special_tokens=False).ids
        return [
            [self.cls, *context, *part, self.sep]
            for part in batched(tokens, MAX_PAYLOAD - len(context))
        ] or [[self.cls, *context, self.sep]]

    def query_vector(self, query: str) -> list[float]:
        tokens = self.tokenizer.encode(QUERY_PREFIX + query, add_special_tokens=False).ids
        return self.encode_batch([[self.cls, *tokens, self.sep]])[0]

    def encode_batch(self, sequences: list[list[int]]) -> list[list[float]]:
        width = max(map(len, sequences))
        if width > MAX_PAYLOAD + 2:
            raise ValueError("Embedding input exceeds the model token limit")
        input_ids = np.full((len(sequences), width), self.pad, dtype=np.int64)
        mask = np.zeros_like(input_ids)
        for index, tokens in enumerate(sequences):
            input_ids[index, :len(tokens)] = tokens
            mask[index, :len(tokens)] = 1

        (hidden,) = self.session.run(["last_hidden_state"], {
            "input_ids": input_ids,
            "attention_mask": mask,
            "token_type_ids": np.zeros_like(input_ids),
        })
        vectors = hidden[:, 0, :]
        return (vectors / np.linalg.norm(vectors, axis=1, keepdims=True)).tolist()


@lru_cache
def load_model(directory: Path) -> EmbeddingModel:
    return EmbeddingModel(directory)


def configured_model() -> EmbeddingModel | None:
    directory = get_settings().embedding_model_dir
    return load_model(directory) if directory else None
