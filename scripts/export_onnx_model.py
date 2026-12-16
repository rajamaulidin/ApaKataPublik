"""Export HuggingFace Indonesian RoBERTa sentiment classifier to ONNX for CPU inference."""

import argparse
import os
from pathlib import Path
import sys

DEFAULT_MODEL_ID = "w11wo/indonesian-roberta-base-sentiment-classifier"


def export_onnx_model(
    model_id: str = DEFAULT_MODEL_ID,
    output_dir: Path | str = "model_cache",
    opset: int = 17,
) -> Path:
    """Export pretrained sequence-classification model and tokenizer to output_dir/model.onnx."""
    target_dir = Path(output_dir)
    target_dir.mkdir(parents=True, exist_ok=True)

    from transformers import AutoTokenizer

    tokenizer = AutoTokenizer.from_pretrained(model_id)
    tokenizer.save_pretrained(target_dir)

    try:
        from optimum.onnxruntime import ORTModelForSequenceClassification

        ort_model = ORTModelForSequenceClassification.from_pretrained(model_id, export=True)
        ort_model.save_pretrained(target_dir)
        return target_dir / "model.onnx"
    except ImportError:
        pass

    try:
        import torch
        from transformers import AutoModelForSequenceClassification
    except ImportError as exc:
        raise RuntimeError(
            "Exporting ONNX weights requires either 'optimum[onnxruntime]' or 'torch'. "
            "Install one in your build/export environment before running this script."
        ) from exc

    model = AutoModelForSequenceClassification.from_pretrained(model_id)
    model.eval()
    model.config.save_pretrained(target_dir)

    sample = tokenizer(
        "aplikasi sangat membantu dan mudah digunakan",
        return_tensors="pt",
        padding=True,
        truncation=True,
        max_length=16,
    )
    onnx_path = target_dir / "model.onnx"
    with torch.no_grad():
        torch.onnx.export(
            model,
            (sample["input_ids"], sample["attention_mask"]),
            str(onnx_path),
            input_names=["input_ids", "attention_mask"],
            output_names=["logits"],
            dynamic_axes={
                "input_ids": {0: "batch_size", 1: "sequence"},
                "attention_mask": {0: "batch_size", 1: "sequence"},
                "logits": {0: "batch_size"},
            },
            opset_version=opset,
            do_constant_folding=True,
        )
    return onnx_path


def main(argv: list[str] | None = None) -> int:
    default_dir = os.environ.get("SENTIMENT_MODEL_DIR", "model_cache")
    parser = argparse.ArgumentParser(
        description="Export Indonesian RoBERTa sentiment classifier to ONNX."
    )
    parser.add_argument("--model-id", default=DEFAULT_MODEL_ID)
    parser.add_argument("--output-dir", default=default_dir)
    parser.add_argument("--opset", type=int, default=17)
    args = parser.parse_args(argv)

    try:
        onnx_path = export_onnx_model(
            model_id=args.model_id,
            output_dir=args.output_dir,
            opset=args.opset,
        )
    except RuntimeError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(f"Exported ONNX sentiment model to {onnx_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
