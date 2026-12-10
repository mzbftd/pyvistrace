"""A tiny CNN for 16x16 images with two classes (circle vs. square)."""

import torch
from torch import nn


class ConvBlock(nn.Module):
    def __init__(self, c_in: int, c_out: int):
        super().__init__()
        self.conv = nn.Conv2d(c_in, c_out, kernel_size=3, padding=1)
        self.act = nn.ReLU()
        self.pool = nn.MaxPool2d(2)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        features = self.conv(x)
        activated = self.act(features)
        return self.pool(activated)


class TinyCNN(nn.Module):
    def __init__(self, n_classes: int = 2):
        super().__init__()
        self.block1 = ConvBlock(1, 8)
        self.block2 = ConvBlock(8, 16)
        self.head = nn.Linear(16 * 4 * 4, n_classes)

    def forward(self, images: torch.Tensor) -> torch.Tensor:
        h1 = self.block1(images)
        h2 = self.block2(h1)
        flat = h2.flatten(1)
        logits = self.head(flat)
        return logits
