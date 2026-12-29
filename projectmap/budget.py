"""Token accounting with a pre-provisioned local o200k_base cache only."""
import hashlib
import os
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=4)
def counter(root):
    cache = os.getenv("TIKTOKEN_CACHE_DIR")
    if cache:
        vocab = Path(cache) / "fb374d419588a4632f3f557e76b4b70aebbca790"
        try:
            import tiktoken
            checksum = hashlib.sha256(vocab.read_bytes()).hexdigest()
            if checksum == "446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d":
                enc = tiktoken.get_encoding("o200k_base")
                return lambda text: len(enc.encode_ordinary(text))
        except (ImportError, OSError, ValueError):
            pass
    return lambda text: len(text.encode("utf8"))
