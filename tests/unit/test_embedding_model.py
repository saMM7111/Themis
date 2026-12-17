import os
from pathlib import Path

import numpy as np
import pytest

from app.embeddings import DIMENSIONS, EmbeddingModel


@pytest.mark.skipif(
    not os.environ.get("THEMIS_TEST_MODEL_DIR"), reason="Set THEMIS_TEST_MODEL_DIR to the BGE artifacts"
)
def test_model_splits_passages_with_its_real_tokenizer_and_returns_normalized_vectors():
    model = EmbeddingModel(Path(os.environ["THEMIS_TEST_MODEL_DIR"]))
    tokens = model.passage_tokens("src/auth.py", "check_expiry", "expired token " * 400)
    assert len(tokens) > 1
    assert all(len(sequence) <= 512 for sequence in tokens)
    vectors = model.encode_batch(tokens)
    assert all(len(vector) == DIMENSIONS for vector in vectors)
    assert np.allclose(np.linalg.norm(vectors, axis=1), 1.0)
    assert len(model.query_vector("Where are expired tokens rejected?")) == DIMENSIONS
