"""Synthetic test images and simple region analysis."""

from dataclasses import dataclass, field

import numpy as np


@dataclass
class Region:
    label: int
    area: int
    centroid: tuple[float, float]


@dataclass
class Scene:
    size: int
    circles: list[tuple[int, int, int]] = field(default_factory=list)

    def render(self) -> np.ndarray:
        yy, xx = np.mgrid[: self.size, : self.size]
        image = xx / self.size * 0.3  # soft background gradient
        for cy, cx, r in self.circles:
            mask = (yy - cy) ** 2 + (xx - cx) ** 2 <= r**2
            image[mask] = 1.0
        return image

    def render_rgb(self) -> np.ndarray:
        gray = self.render()
        rgb = np.stack([gray, gray * 0.6, 1.0 - gray], axis=-1)
        return (rgb * 255).astype(np.uint8)


def random_scene(size: int, n: int, seed: int = 0) -> Scene:
    rng = np.random.default_rng(seed)
    scene = Scene(size)
    for _ in range(n):
        r = int(rng.integers(4, size // 8))
        cy, cx = rng.integers(r, size - r, size=2)
        scene.circles.append((int(cy), int(cx), r))
    return scene


def label_regions(mask: np.ndarray) -> tuple[np.ndarray, list[Region]]:
    """4-connected component labelling with an explicit stack."""
    labels = np.zeros(mask.shape, dtype=np.int32)
    regions = []
    current = 0
    for y, x in zip(*np.nonzero(mask)):
        if labels[y, x]:
            continue
        current += 1
        stack = [(y, x)]
        labels[y, x] = current
        pixels = []
        while stack:
            cy, cx = stack.pop()
            pixels.append((cy, cx))
            for ny, nx in ((cy + 1, cx), (cy - 1, cx), (cy, cx + 1), (cy, cx - 1)):
                if 0 <= ny < mask.shape[0] and 0 <= nx < mask.shape[1] and mask[ny, nx] and not labels[ny, nx]:
                    labels[ny, nx] = current
                    stack.append((ny, nx))
        pts = np.array(pixels)
        regions.append(Region(current, len(pixels), (float(pts[:, 0].mean()), float(pts[:, 1].mean()))))
    return labels, regions
