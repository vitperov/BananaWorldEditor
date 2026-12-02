# SPDX-License-Identifier: MIT
# Copyright (c) 2022-2026 Vitaly Perov
#
# Output size: the last pipeline stage, after the seamless algorithm.
# The picture's longer side is brought to the chosen number of pixels
# (a square texture becomes N x N; a kept rectangle keeps its
# proportions). Downscaling averages the source pixels of each target
# pixel (no aliasing), upscaling interpolates with wrap-around edges
# (resizePeriodic), so a seamless picture stays seamless either way.
#
# Same image format as SeamlessAlgorithms ((height, width, 3) uint8
# array, pure function). `name` is the dropdown entry; resultSize gives
# the size a picture of the given size comes out at, keeps() whether it
# passes unchanged.

from typing import List, Tuple

from modules.TextureEditor.PreFilters import downscaleArea, resizePeriodic, toUint8
from modules.TextureEditor.SeamlessAlgorithms import Image


class KeepSize:
    name = 'No resizing'

    @staticmethod
    def resultSize(height: int, width: int) -> Tuple[int, int]:
        return height, width

    def keeps(self, height: int, width: int) -> bool:
        return True

    def apply(self, pixels: Image) -> Image:
        return pixels


class LongerSide:
    """Scale so the longer side is `edge` pixels."""

    def __init__(self, edge: int):
        self.edge = edge
        self.name = '%d px' % edge

    def resultSize(self, height: int, width: int) -> Tuple[int, int]:
        scale = self.edge / max(height, width)
        return (max(1, round(height * scale)), max(1, round(width * scale)))

    def keeps(self, height: int, width: int) -> bool:
        return self.resultSize(height, width) == (height, width)

    def apply(self, pixels: Image) -> Image:
        height, width = pixels.shape[:2]
        newHeight, newWidth = self.resultSize(height, width)
        if (newHeight, newWidth) == (height, width):
            return pixels
        if newHeight <= height and newWidth <= width:
            return toUint8(downscaleArea(pixels, newHeight, newWidth))
        return resizePeriodic(pixels, newHeight, newWidth)


SIZES: List = [KeepSize()] + [LongerSide(edge)
                              for edge in (4096, 2048, 1024, 512, 256)]
DEFAULT_SIZE = KeepSize.name


def sizeByName(name: str):
    for size in SIZES:
        if size.name == name:
            return size
    raise KeyError(f"Unknown output size: {name}")
