"""Lazy offline CUDA worker. Never import torch into the MCP process."""
import atexit
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading

# Set only by the owner to a trusted local directory containing model and packages.
_DEFAULT_AI = Path(__file__).resolve().parents[1] / "ai"
_external_ai = os.environ.get("PROJECTMAP_AI_HOME", "")
OUT = Path(_external_ai) if Path(_external_ai).is_absolute() else _DEFAULT_AI
MODEL = OUT / "bge-reranker-v2-m3"


def serve():
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HOME=str(OUT/"hf"))
    sys.path.insert(0,str(OUT/'packages'))
    import torch
    if not torch.cuda.is_available():
        return
    from transformers import AutoModelForSequenceClassification, AutoTokenizer
    tok = AutoTokenizer.from_pretrained(MODEL, local_files_only=True)
    model = AutoModelForSequenceClassification.from_pretrained(
        MODEL, local_files_only=True, use_safetensors=True, torch_dtype=torch.float16).cuda().eval()
    with torch.inference_mode():
        for line in sys.stdin:
            query, names = json.loads(line)
            data = tok([query]*len(names), names, padding=True, truncation=True,
                       max_length=512, return_tensors="pt").to("cuda")
            print(json.dumps(model(**data).logits.flatten().float().tolist()), flush=True)


class LocalRerank:
    def __init__(self):
        self.process = None
        self.lock = threading.Lock()
        self.disabled = os.getenv("PROJECTMAP_RERANK") == "0"
        self.responses = queue.Queue()
        atexit.register(self.close)

    def close(self):
        if self.process is not None:
            p, self.process = self.process, None
            if p.poll() is None:
                p.kill()
            p.wait()
            p.stdin.close()
            p.stdout.close()

    def read(self, stream):
        try:
            for line in stream:
                self.responses.put(line)
        finally:
            self.responses.put("")

    def __call__(self, query, names):
        with self.lock:
            if self.disabled or not (MODEL/"model.safetensors").is_file():
                return []
            try:
                if self.process is None:
                    default = sys.executable
                    exe = os.getenv("PROJECTMAP_RERANK_PYTHON", str(default))
                    self.process = subprocess.Popen(
                        [exe, "-B", "-X", "utf8", "-u", str(Path(__file__).resolve())],
                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                        text=True, encoding="utf8", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                    threading.Thread(target=self.read, args=(self.process.stdout,), daemon=True).start()
                self.process.stdin.write(json.dumps([query, names]) + "\n")
                self.process.stdin.flush()
                return json.loads(self.responses.get(timeout=45))
            except (OSError, ValueError, queue.Empty):
                self.disabled = True
                self.close()
                return []


if __name__ == "__main__":
    serve()

