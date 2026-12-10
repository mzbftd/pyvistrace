"""Demo: detect circles in a synthetic image.

    pygraph run examples/image_pipeline/main.py
    pygraph serve
"""

import numpy as np

from filters import blur, sobel, threshold
from shapes import label_regions, random_scene


class Pipeline:
    def __init__(self, sigma: float = 1.5):
        self.sigma = sigma
        self.history: dict[str, np.ndarray] = {}

    def step(self, name, fn, *args, **kwargs):
        result = fn(*args, **kwargs)
        self.history[name] = result[0] if isinstance(result, tuple) else result
        return result

    def run(self, image: np.ndarray):
        noisy = image + np.random.default_rng(1).normal(0, 0.08, image.shape)
        smooth = self.step("blur", blur, noisy, self.sigma)
        edges, angle = self.step("sobel", sobel, smooth)
        mask = self.step("threshold", threshold, smooth, 0.6)
        labels, regions = self.step("labels", label_regions, mask)
        return regions, labels, edges


def summarize(regions) -> dict:
    areas = [r.area for r in regions]
    return {"count": len(regions), "largest": max(areas, default=0), "mean_area": float(np.mean(areas)) if areas else 0.0}


def main():
    scene = random_scene(96, n=5, seed=3)
    image = scene.render()
    rgb = scene.render_rgb()
    pipeline = Pipeline(sigma=1.2)
    regions, labels, edges = pipeline.run(image)
    stats = summarize(regions)
    print(f"found {stats['count']} regions, rgb preview {rgb.shape}")
    return stats


if __name__ == "__main__":
    main()
