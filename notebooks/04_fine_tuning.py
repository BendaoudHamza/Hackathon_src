from ultralytics import YOLO
from huggingface_hub import hf_hub_download
from pathlib import Path
import torch
import yaml


def main():

    ROOT = Path(__file__).resolve().parents[1]

    data = ROOT / "data/vision/damage_v1/data.yaml"

    assert data.exists(), "Dataset missing!"

    config = yaml.safe_load(data.read_text())

    assert isinstance(config, dict)
    assert len(config["names"]) == 8

    print("Dataset:", data)
    print("Classes:", config["names"])

    checkpoint = hf_hub_download(
        repo_id="vineetsarpal/yolov11n-car-damage",
        filename="best.pt",
        local_files_only=True
    )

    model = YOLO(checkpoint)

    device = "mps" if torch.backends.mps.is_available() else "cpu"

    print("Device:", device)
    print("Starting NOVA training...")

    model.train(
        data=str(data),
        epochs=10,
        imgsz=640,
        batch=4,
        device=device,
        workers=0,
        freeze=10,
        optimizer="AdamW",
        lr0=0.0002,
        seed=42,
        project=str(ROOT / "outputs/training"),
        name="nova_damage_v1",
        plots=True
    )

    best = model.trainer.best

    print("Best checkpoint:", best)

    trained = YOLO(best)

    metrics = trained.val(
        data=str(data),
        split="test",
        imgsz=640,
        batch=4,
        device=device,
        workers=0
    )

    print("\nFINAL RESULTS")
    print("Precision:", metrics.box.mp)
    print("Recall:", metrics.box.mr)
    print("mAP50:", metrics.box.map50)
    print("mAP50-95:", metrics.box.map)


if __name__ == "__main__":
    main()
