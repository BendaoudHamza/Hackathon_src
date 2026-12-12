
from pathlib import Path
from huggingface_hub import HfApi, hf_hub_download
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
from PIL import Image
import random
import json
import shutil
import yaml

ROOT = Path(__file__).resolve().parents[1]

repo = "DrBimmer/car-parts-and-damage-dataset"
base = "Car parts dataset/File1"

raw = ROOT / "data/vision/hf_dataset"
output = ROOT / "data/vision/damage_v1"

classes = [
    "dent",
    "scratch",
    "cracked",
    "flaking",
    "broken part",
    "paint chip",
    "missing part",
    "corrosion"
]

files = HfApi().list_repo_files(
    repo, repo_type="dataset"
)

available = set(files)

images = sorted(
    f for f in files
    if f.startswith(base + "/img/")
    and f.lower().endswith((".jpg", ".jpeg", ".png"))
    and base + "/ann/" + Path(f).name + ".json" in available
)

N = 30

assert len(images) >= N

selected = random.Random(42).sample(images, N)


def download_pair(image):

    annotation = base + "/ann/" + Path(image).name + ".json"

    ann_path = Path(hf_hub_download(
        repo_id=repo,
        repo_type="dataset",
        filename=annotation,
        local_dir=raw
    ))

    data = json.loads(ann_path.read_text())

    # Check the annotation classes BEFORE downloading the image
    for obj in data["objects"]:
        name = obj["classTitle"].strip().lower()
        assert name in classes, f"Unexpected class: {name}"

    img_path = Path(hf_hub_download(
        repo_id=repo,
        repo_type="dataset",
        filename=image,
        local_dir=raw
    ))

    return img_path, data


# Download several image-label pairs concurrently
with ThreadPoolExecutor(max_workers=4) as pool:
    pairs = list(pool.map(download_pair, selected))

print("Downloaded pairs:", len(pairs))

# Prepare dataset directories
for split in ["train", "val", "test"]:
    (output / "images" / split).mkdir(
        parents=True, exist_ok=True
    )
    (output / "labels" / split).mkdir(
        parents=True, exist_ok=True
    )

counts = Counter()

for i, (image, data) in enumerate(pairs):

    if i < 20:
        split = "train"
    elif i < 25:
        split = "val"
    else:
        split = "test"

    with Image.open(image) as im:
        W, H = im.size

    assert W == data["size"]["width"]
    assert H == data["size"]["height"]

    lines = []

    for obj in data["objects"]:

        name = obj["classTitle"].strip().lower()
        class_id = classes.index(name)

        points = obj["points"]["exterior"]

        xs = [p[0] for p in points]
        ys = [p[1] for p in points]

        xmin = max(0, min(xs))
        xmax = min(W, max(xs))
        ymin = max(0, min(ys))
        ymax = min(H, max(ys))

        if xmax <= xmin or ymax <= ymin:
            raise ValueError(f"Invalid box: {image}")

        xc = (xmin + xmax) / (2 * W)
        yc = (ymin + ymax) / (2 * H)

        width = (xmax - xmin) / W
        height = (ymax - ymin) / H

        lines.append(
            f"{class_id} {xc:.6f} {yc:.6f} "
            f"{width:.6f} {height:.6f}"
        )

        counts[(split, name)] += 1

    filename = f"car_{i:03d}"

    shutil.copy2(
        image,
        output / "images" / split /
        f"{filename}{image.suffix.lower()}"
    )

    label = output / "labels" / split / f"{filename}.txt"

    label.write_text("\n".join(lines))

    print(f"Prepared {i+1}/{N}: {split}")


config = {
    "path": str(output),
    "train": "images/train",
    "val": "images/val",
    "test": "images/test",
    "nc": len(classes),
    "names": dict(enumerate(classes))
}

yaml_path = output / "data.yaml"

yaml_path.write_text(
    yaml.safe_dump(config, sort_keys=False)
)

print("\nDataset ready:", yaml_path)

print("\nClass distribution:")
for key, count in sorted(counts.items()):
    print(key, count)
