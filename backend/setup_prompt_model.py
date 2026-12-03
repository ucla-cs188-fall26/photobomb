from hashlib import file_digest
from pathlib import Path
from shutil import copyfileobj
from tempfile import NamedTemporaryFile
from urllib.request import urlopen


MODEL_DIR = Path(__file__).with_name(".models") / "clip-vit-base-patch32"
MODEL_REVISION = "d15189d7028b43f1d3e65039190477f6af591c2a"
MODEL_FILES = {
    "onnx/text_model_quantized.onnx": "73baab855d406190da9faa498cfedf65f15cf309f4cc7385b7b032e6d08e5c3a",
    "onnx/vision_model_quantized.onnx": "583fd1110a514667812fee7d684952aaf82a99b959760c8d7dca7e0ab9839299",
    "tokenizer.json": "f7f3b7af117d467b58374797691a6438d3e6b9e9cef800dfd5dced7f697a90cd",
}


def matches_checksum(path, expected):
    with path.open("rb") as source:
        return file_digest(source, "sha256").hexdigest() == expected


def main():
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    for file, checksum in MODEL_FILES.items():
        target = MODEL_DIR / Path(file).name
        if target.is_file() and matches_checksum(target, checksum):
            continue
        url = f"https://huggingface.co/Xenova/clip-vit-base-patch32/resolve/{MODEL_REVISION}/{file}?download=true"
        print(f"Downloading {target.name}", flush=True)
        temp_path = None
        try:
            with NamedTemporaryFile(dir=MODEL_DIR, delete=False) as destination:
                temp_path = Path(destination.name)
                with urlopen(url, timeout=60) as source:
                    copyfileobj(source, destination)
            if not matches_checksum(temp_path, checksum):
                raise ValueError(f"Checksum mismatch for {target.name}")
            temp_path.replace(target)
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
