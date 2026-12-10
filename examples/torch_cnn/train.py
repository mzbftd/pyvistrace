"""Demo: train a tiny CNN for a few steps and inspect tensors in pygraph.

    pip install torch
    pygraph run examples/torch_cnn/train.py
    pygraph serve examples/torch_cnn
"""

import torch
from torch import nn

from model import TinyCNN


def make_batch(n: int, generator: torch.Generator) -> tuple[torch.Tensor, torch.Tensor]:
    yy, xx = torch.meshgrid(torch.arange(16.0), torch.arange(16.0), indexing="ij")
    images = torch.zeros(n, 1, 16, 16)
    labels = torch.randint(0, 2, (n,), generator=generator)
    for i in range(n):
        cy, cx = torch.randint(5, 11, (2,), generator=generator).tolist()
        if labels[i] == 0:
            mask = (yy - cy) ** 2 + (xx - cx) ** 2 <= 12
        else:
            mask = ((yy - cy).abs() <= 3) & ((xx - cx).abs() <= 3)
        images[i, 0][mask] = 1.0
    images += 0.1 * torch.randn(images.shape, generator=generator)
    return images, labels


def train_step(model, optimizer, images, labels) -> float:
    optimizer.zero_grad()
    logits = model(images)
    loss = nn.functional.cross_entropy(logits, labels)
    loss.backward()
    optimizer.step()
    return loss.item()


def accuracy(model, images, labels) -> float:
    with torch.no_grad():
        predictions = model(images).argmax(dim=1)
    return (predictions == labels).float().mean().item()


def main():
    torch.manual_seed(0)
    gen = torch.Generator().manual_seed(0)
    model = TinyCNN()
    optimizer = torch.optim.Adam(model.parameters(), lr=0.01)
    losses = []
    for step in range(20):
        images, labels = make_batch(32, gen)
        losses.append(train_step(model, optimizer, images, labels))
    test_images, test_labels = make_batch(64, gen)
    acc = accuracy(model, test_images, test_labels)
    print(f"final loss {losses[-1]:.3f}, test accuracy {acc:.2%}")


if __name__ == "__main__":
    main()
