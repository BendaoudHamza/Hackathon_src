from huggingface_hub import HfApi, hf_hub_download
from pathlib import Path
import random

repo = "DrBimmer/car-parts-and-damage-dataset"

base = "Car damages dataset/File1"

api = HfApi()

files = api.list_repo_files(repo, repo_type="dataset")

available = set(files)

images = [
    f for f in files
    if f.startswith(base + "/img/")
    and f.lower().endswith((".jpg", ".jpeg", ".png"))
    and base + "/ann/" + Path(f).name + ".json" in available
]

print("Available annotated images:", len(images))

N = 30

assert len(images) >= N

selected = random.Random(42).sample(images, N)

for i, image in enumerate(selected):

    annotation = base + "/ann/" + Path(image).name + ".json"

    for filename in [image, annotation]:

        hf_hub_download(
            repo_id=repo,
            repo_type="dataset",
            filename=filename,
            local_dir="data/vision/hf_dataset"
        )

    print(f"Downloaded {i+1}/{N} image-label pairs")