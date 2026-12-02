# SPDX-License-Identifier: MIT
# Copyright (c) 2022-2026 Vitaly Perov
#
# Output shape: the stage between the pre-filters and the seamless
# algorithm that decides the picture's proportions. Textures tile by
# world size (one repeat per grid square, see BoxFaces), so a square is
# what the game shows undistorted; a rectangular picture (a photo, or a
# crop filter result) is stretched onto the square by the renderer
# anyway. The default stretches it here, where the edges are handled
# properly; the other choice keeps the rectangle as it is.
#
# Same image format as SeamlessAlgorithms ((height, width, 3) uint8
# array, pure function). `name` is the dropdown entry; resultSize gives
# the size a picture of the given size comes out at, keeps() whether it
# passes unchanged.

from typing import List, Tuple

from modules.TextureEditor.PreFilters import resizePeriodic
from modules.TextureEditor.SeamlessAlgorithms import Image


class StretchToSquare:
    """Stretch to a square of the longer side. The interpolation wraps
    around the edges (resizePeriodic), so a picture that already tiles,
    such as the crop filter's output, keeps a continuous wrap seam; an
    edge clamped resize would leave a step there."""

    name = 'Stretch to square'

    @staticmethod
    def resultSize(height: int, width: int) -> Tuple[int, int]:
        edge = max(height, width)
        return edge, edge

    @staticmethod
    def keeps(height: int, width: int) -> bool:
        return height == width

    def apply(self, pixels: Image) -> Image:
        height, width = pixels.shape[:2]
        if height == width:
            return pixels
        edge = max(height, width)
        return resizePeriodic(pixels, edge, edge)


class KeepShape:
    name = 'Keep original shape'

    @staticmethod
    def resultSize(height: int, width: int) -> Tuple[int, int]:
        return height, width

    @staticmethod
    def keeps(height: int, width: int) -> bool:
        return True

    def apply(self, pixels: Image) -> Image:
        return pixels


SHAPES: List = [StretchToSquare(), KeepShape()]
DEFAULT_SHAPE = StretchToSquare.name


def shapeByName(name: str):
    for shape in SHAPES:
        if shape.name == name:
            return shape
    raise KeyError(f"Unknown shape: {name}")
