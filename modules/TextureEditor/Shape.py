# SPDX-License-Identifier: MIT
# Copyright (c) 2022-2026 Vitaly Perov
#
# Output shape: the stage between the pre-filters and the seamless
# algorithm that decides the picture's proportions. Textures tile by
# world size (one repeat per grid square, see BoxFaces), so a square is
# what the game shows undistorted; a rectangular picture (a photo, or a
# crop filter result) is stretched onto the square by the renderer
# anyway. The user chooses here whether to keep the rectangle as it is
# or to stretch it to a square in the editor, where the edges can be
# handled properly.
#
# Same image format as SeamlessAlgorithms ((height, width, 3) uint8
# array, pure function). Every shape has a `name` (dropdown entry) and
# a `description` (hint for the GUI).

from typing import List

from modules.TextureEditor.PreFilters import resizePeriodic
from modules.TextureEditor.SeamlessAlgorithms import Image


class KeepShape:
    name = 'Keep original shape'
    description = (
        "The picture keeps its width and height. A rectangular picture "
        "is saved as it is; the game stretches it onto the square tile.")

    def apply(self, pixels: Image) -> Image:
        return pixels


class StretchToSquare:
    """Stretch to the longer side. The interpolation wraps around the
    edges (resizePeriodic), so a picture that already tiles, such as
    the crop filter's output, keeps a continuous wrap seam; an edge
    clamped resize would leave a step there."""

    name = 'Stretch to square'
    description = (
        "A rectangular picture is stretched to a square of its longer "
        "side, so the pattern gets a little wider or taller. Use it "
        "after the crop filter, or for any picture that is not square. "
        "The edges are kept matching, so a tileable picture stays "
        "tileable.")

    def apply(self, pixels: Image) -> Image:
        height, width = pixels.shape[:2]
        if height == width:
            return pixels
        edge = max(height, width)
        return resizePeriodic(pixels, edge, edge)


SHAPES: List = [KeepShape(), StretchToSquare()]
DEFAULT_SHAPE = KeepShape.name


def shapeByName(name: str):
    for shape in SHAPES:
        if shape.name == name:
            return shape
    raise KeyError(f"Unknown shape: {name}")
