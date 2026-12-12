from ultralytics import YOLO
from huggingface_hub import hf_hub_download
from pathlib import Path
import torch

ROOT = Path(__file__).resolve().parents[1]

checkpoint = hf_hub_download(
    repo_id="vineetsarpal/yolov11n-car-damage",
    filename="best.pt",
    local_files_only=True
)

model = YOLO(checkpoint)

device = "mps" if torch.backends.mps.is_available() else "cpu"

model.train(
    data=str(ROOT / "data/vision/damage_v1/data.yaml"),
    epochs=50,
    imgsz=640,
    batch=4,
    nbs=4,
    device=device,
    workers=0,
    freeze=0,
    optimizer="AdamW",
    lr0=0.001,
    lrf=0.1,
    warmup_epochs=1,
    warmup_bias_lr=0.001,
    deterministic=False,
    mosaic=0.0,
    patience=15,
    seed=42,
    project=str(ROOT / "outputs/training"),
    name="nova_damage_v2",
    plots=True
)

print("Best checkpoint:", model.trainer.best)
