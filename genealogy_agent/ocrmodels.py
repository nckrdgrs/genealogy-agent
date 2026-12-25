"""The OCR models the app can download, and the program that runs them.

Nothing here is part of the image. Every file is fetched from the address below only after the user turns OCR on and
picks a model, and is checked against its SHA-256 before it is used.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class File:
    name: str
    url: str
    size: int
    sha256: str


@dataclass(frozen=True)
class OcrModel:
    id: str
    name: str
    about: str
    license: str
    license_url: str
    memory: str
    files: tuple[File, File]  # the model, then the part that sees images
    prompt: str = ""
    terms: str = ""  # what the user must accept first, when the license limits use

    @property
    def size(self) -> int:
        return sum(f.size for f in self.files)


def _hf(repo: str, revision: str, name: str, size: int, sha256: str) -> File:
    return File(name, f"https://huggingface.co/{repo}/resolve/{revision}/{name}", size, sha256)


MODELS = {m.id: m for m in (
    OcrModel(
        "lightonocr-2", "LightOnOCR-2 1B",
        "The smallest download. Good at tables such as census pages, and at how people are related.",
        "Apache 2.0", "https://huggingface.co/lightonai/LightOnOCR-2-1B", "3 GB",
        (_hf("ggml-org/LightOnOCR-2-1B-GGUF", "7d4daf70c2856a155b1413def00f4ae59843a9cf",
             "LightOnOCR-2-1B-Q8_0.gguf", 639443584,
             "f4cfc0ea9765a4cac22a235191c48aefa94df223419f5ab658b6201f36206d58"),
         _hf("ggml-org/LightOnOCR-2-1B-GGUF", "7d4daf70c2856a155b1413def00f4ae59843a9cf",
             "mmproj-LightOnOCR-2-1B-Q8_0.gguf", 449452288,
             "e9b45eb85b0f0afb3cc138236eec7adb75879420130e5e2049ee9af3f24e337f"))),
    OcrModel(
        "glm-ocr", "GLM-OCR",
        "Good at names, weaker at how people are related.",
        "MIT", "https://huggingface.co/zai-org/GLM-OCR", "3 GB",
        (_hf("ggml-org/GLM-OCR-GGUF", "65a42de1148dbed2297e922b5dbc7d9b70c36578",
             "GLM-OCR-Q8_0.gguf", 950433408,
             "45bc244a6446aff850521dc41f18bc8d7105ad5f0c2c8c28af04e7cc4f4d50b1"),
         _hf("ggml-org/GLM-OCR-GGUF", "65a42de1148dbed2297e922b5dbc7d9b70c36578",
             "mmproj-GLM-OCR-Q8_0.gguf", 484403648,
             "9c4b58e33e316ed142eb5dcb41abec3844d3e6e5dc361ffb782c3fa9d175141f")),
        prompt="Text Recognition:"),
    OcrModel(
        "chandra-ocr-2", "Chandra OCR 2",
        "Good at both names and how people are related, and quick for its size. Needs the most memory.",
        "Modified OpenRAIL-M", "https://huggingface.co/datalab-to/chandra-ocr-2/blob/main/LICENSE", "6 GB",
        (_hf("mradermacher/chandra-ocr-2-GGUF", "382db3c7fbd8790fbf41a4ec079675b3cf5c1d77",
             "chandra-ocr-2.Q4_K_M.gguf", 3066385440,
             "29ec72bf3afa35ca13a017efa696c09ba406671f90bcedbcdcf8e884391d3efb"),
         _hf("mradermacher/chandra-ocr-2-GGUF", "382db3c7fbd8790fbf41a4ec079675b3cf5c1d77",
             "chandra-ocr-2.mmproj-Q8_0.gguf", 366894368,
             "709be8aeda77c5732e58e957367439eae14ebb73b4f4a78b558013d000948bc3")),
        prompt="OCR this image to text.",
        terms="Free for personal use, research and small companies. Larger companies need a paid license."),
    OcrModel(
        "churro-3b", "Churro 3B",
        "Trained on historical documents. It can smooth hard passages into sentences that are not on the page.",
        "Qwen Research License", "https://huggingface.co/stanford-oval/churro-3B/blob/main/LICENSE", "4 GB",
        (_hf("mradermacher/churro-3B-GGUF", "b61eefa412972bb680512255a717bf02564cd0c1",
             "churro-3B.Q4_K_M.gguf", 1929902144,
             "59267742188ad89be608093a599ae1b58d59bc931c0fafee4abc09f1bc825a2d"),
         _hf("mradermacher/churro-3B-GGUF", "b61eefa412972bb680512255a717bf02564cd0c1",
             "churro-3B.mmproj-Q8_0.gguf", 847768960,
             "02c7f9d645e070736269a4a177cd4f919b8e700be706ca9d3aee83665974c823")),
        prompt="Transcribe all the handwriting in this image exactly as written, line by line. "
               "Output only the transcription.",
        terms="For non-commercial research only."),
)}

# llama.cpp (MIT), which runs the models on the processor. One build for each kind of computer.
ENGINE_TAG = "b13710"
_ENGINE = f"https://github.com/ggml-org/llama.cpp/releases/download/{ENGINE_TAG}/llama-{ENGINE_TAG}-bin-ubuntu-"
_X64 = File(f"llama-{ENGINE_TAG}-x64.tar.gz", _ENGINE + "x64.tar.gz", 24832713,
            "6ba5cdcfdaba4168a839c376a87619314eaa0fa2722d8e2653572556d8387c1c")
_ARM64 = File(f"llama-{ENGINE_TAG}-arm64.tar.gz", _ENGINE + "arm64.tar.gz", 20265844,
              "e589a316a56925268b60adb13f9516f9f0a1d737b3175d5050fd1c925c70b8d8")
ENGINES = {"x86_64": _X64, "amd64": _X64, "aarch64": _ARM64, "arm64": _ARM64}

# For a model on one of the user's own endpoints that is not one of the models above.
PLAIN_PROMPT = ("Transcribe all the text in this image exactly as written, line by line, keeping each table row on "
                "one line. Write [?] for a word you cannot read. Output only the transcription.")


def prompt_for(name: str) -> str:
    """OCR models each answer to their own wording, also when an endpoint such as Ollama runs them."""
    if "lighton" in name.lower():
        return ""
    return next((m.prompt for m in MODELS.values() if m.id.rsplit("-", 1)[0] in name.lower()), PLAIN_PROMPT)
