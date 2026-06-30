#!/usr/bin/env python3
"""Kairos local embedding service — sentence-transformers all-MiniLM-L6-v2, 384-dim, LOCAL ONLY.

Per doc/13 OQ-D2 resolution: the model runs locally (in-process). No text is transmitted to any
cloud embedding endpoint. This is the privacy-boundary enforcement point for embeddings (NFR-3).

Future optimization: export the model to ONNX and use onnxruntime directly (~23 MB, no PyTorch dep).
For v1, sentence-transformers is used so the model downloads on first use and runs on CPU.
The ONNX swap is a two-way door documented in OQ-SA8.
"""

import os
from typing import Optional

# Lazy-loaded singleton — the model is heavy (~90 MB download on first use)
_MODEL = None
_MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"
_MODEL_DIR_ENV = "KAIROS_MODEL_DIR"

def _get_model():
    global _MODEL
    if _MODEL is None:
        from sentence_transformers import SentenceTransformer
        cache_dir = os.environ.get(_MODEL_DIR_ENV)
        if cache_dir:
            _MODEL = SentenceTransformer(_MODEL_NAME, cache_folder=cache_dir)
        else:
            _MODEL = SentenceTransformer(_MODEL_NAME)
    return _MODEL


def embed_text(text: str) -> Optional[list[float]]:
    """Embed a single text passage locally. Returns a 384-dim list, or None on empty input."""
    if not text or not text.strip():
        return None
    model = _get_model()
    vec = model.encode(text, normalize_embeddings=True, show_progress_bar=False)
    return vec.tolist()


def embed_batch(texts: list[str]) -> list[Optional[list[float]]]:
    """Embed a batch of texts. Returns a list of 384-dim lists (None entries for empty inputs)."""
    if not texts:
        return []
    model = _get_model()
    # Mark empty indices, embed the rest in one call
    empty_idx = [i for i, t in enumerate(texts) if not t or not t.strip()]
    to_embed = [(i, t) for i, t in enumerate(texts) if t and t.strip()]
    out: list[Optional[list[float]]] = [None] * len(texts)
    if to_embed:
        idxs, strs = [x[0] for x in to_embed], [x[1] for x in to_embed]
        vecs = model.encode(strs, normalize_embeddings=True, show_progress_bar=False, batch_size=32)
        for i, v in zip(idxs, vecs):
            out[i] = v.tolist()
    return out


# CLI entry: embed text from stdin, print vector as JSON on stdout
if __name__ == "__main__":
    import sys, json
    text = sys.stdin.read()
    vec = embed_text(text)
    if vec is None:
        print(json.dumps({"error": "no text provided"}))
        sys.exit(1)
    print(json.dumps({"embedding": vec}))