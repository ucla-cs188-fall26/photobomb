from functools import cache
from io import BytesIO

import numpy as np
from PIL import Image, ImageOps

from setup_prompt_model import MODEL_DIR, MODEL_FILES, MODEL_REVISION


MODEL_VERSION = f"clip-vit-base-patch32@{MODEL_REVISION}"
IMAGE_MEAN = np.array([0.48145466, 0.4578275, 0.40821073], dtype=np.float32)
IMAGE_STD = np.array([0.26862954, 0.26130258, 0.27577711], dtype=np.float32)
EMBEDDING_DTYPE = np.dtype("<f4")


def normalize(vectors):
    return vectors / np.maximum(np.linalg.norm(vectors, axis=-1, keepdims=True), 1e-12)


class PromptModelUnavailable(RuntimeError):
    pass


class PromptModel:
    def __init__(self):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        ort.disable_telemetry_events()
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        self.text = ort.InferenceSession(
            str(MODEL_DIR / "text_model_quantized.onnx"), options, providers=["CPUExecutionProvider"],
        )
        self.vision = ort.InferenceSession(
            str(MODEL_DIR / "vision_model_quantized.onnx"), options, providers=["CPUExecutionProvider"],
        )
        self.tokenizer = Tokenizer.from_file(str(MODEL_DIR / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=77)
        self.tokenizer.enable_padding(length=77, pad_id=49407, pad_token="<|endoftext|>")

    def embed_photos(self, images):
        vectors = []
        for start in range(0, len(images), 8):
            batch = []
            for data in images[start:start + 8]:
                with Image.open(BytesIO(data)) as image:
                    crop = ImageOps.fit(image.convert("RGB"), (224, 224), Image.Resampling.BICUBIC)
                    pixels = (np.asarray(crop, dtype=np.float32) / 255 - IMAGE_MEAN) / IMAGE_STD
                    batch.append(pixels.transpose(2, 0, 1))
            embeddings = self.vision.run(["image_embeds"], {"pixel_values": np.stack(batch)})[0]
            vectors.extend(normalize(embeddings).astype(EMBEDDING_DTYPE))
        return vectors

    def embed_text(self, text):
        encoding = self.tokenizer.encode(text)
        chunks = [encoding, *encoding.overflowing]
        ids = np.array([part.ids for part in chunks], dtype=np.int64)
        vectors = self.text.run(["text_embeds"], {"input_ids": ids})[0]
        return normalize(normalize(vectors).mean(axis=0))

    def match(self, embeddings, request, preferences):
        matrix = np.stack(embeddings)
        prompt_scores = np.zeros(len(embeddings))
        for text, weight in ((request, 0.75 if preferences else 1), (preferences, 0.25 if request else 1)):
            if text:
                similarities = matrix @ self.embed_text(text)
                spread = float(np.ptp(similarities))
                prompt_scores += weight * (similarities - similarities.min()) / max(0.10, spread)
        return prompt_scores


def prompt_model_ready():
    return all((MODEL_DIR / name.rsplit("/", 1)[-1]).is_file() for name in MODEL_FILES)


@cache
def load_prompt_model():
    if not prompt_model_ready():
        raise PromptModelUnavailable("The local prompt model needs to be installed. Run python setup_prompt_model.py in backend.")
    try:
        return PromptModel()
    except (ImportError, OSError, RuntimeError, ValueError) as error:
        raise PromptModelUnavailable("The local prompt model could not load. Check the backend installation.") from error
