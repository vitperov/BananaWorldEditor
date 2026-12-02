# SPDX-License-Identifier: MIT
# Copyright (c) 2022-2026 Vitaly Perov
#
# Texture editor model: the pipeline result follows the selection, a
# stale background job is rejected, the filtered image is reused when
# only the shape, algorithm or size changes, the shape stage squares a
# rectangular picture between the filters and the algorithm, and the
# size stage resizes the result last.
#
# Run from the repository root:
#   python3 -m unittest discover -s tests

import os
import sys
import unittest

import numpy as np

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_ROOT)

from modules.TextureEditor.PreFilters import LightingFlatten, applyFilters
from modules.TextureEditor.SeamlessAlgorithms import MirrorFold
from modules.TextureEditor.OutputSize import DEFAULT_SIZE, LongerSide, sizeByName
from modules.TextureEditor.Shape import KeepShape, StretchToSquare
from modules.TextureEditor.TextureEditorModel import TextureEditorModel

FILTER = LightingFlatten.name
ALGORITHM = MirrorFold.name


def picture(size=16, width=None):
    y, x = np.mgrid[0:size, 0:(width or size)]
    return np.stack([x * 15, y * 15, (x + y) * 7], axis=-1).astype(np.uint8)


def loaded(image=None):
    model = TextureEditorModel()
    model.open(picture() if image is None else image, 'unused.png')
    return model


class TextureEditorModelTest(unittest.TestCase):

    def test_open_is_up_to_date_original(self):
        model = loaded()
        self.assertTrue(model.isUpToDate())
        self.assertIs(model.current, model.original)

    def test_pipeline_is_filters_then_algorithm(self):
        model = loaded()
        model.setFilterEnabled(FILTER, True)
        model.setAlgorithm(ALGORITHM)
        self.assertFalse(model.isUpToDate())
        model.recompute()
        expected = MirrorFold().apply(applyFilters(picture(), {FILTER}))
        np.testing.assert_array_equal(model.current, expected)

    def test_stale_job_rejected(self):
        model = loaded()
        model.setFilterEnabled(FILTER, True)
        job = model.makeJob()
        model.setAlgorithm(ALGORITHM)       # user changed mind meanwhile
        job.run()
        self.assertFalse(model.acceptResult(job))
        self.assertFalse(model.isUpToDate())

    def test_algorithm_change_reuses_filtered(self):
        model = loaded()
        model.setFilterEnabled(FILTER, True)
        model.recompute()
        model.setAlgorithm(ALGORITHM)
        self.assertEqual(model.makeJob().steps(), [ALGORITHM])

    def test_progress_reports_every_step(self):
        model = loaded()
        model.setFilterEnabled(FILTER, True)
        model.setAlgorithm(ALGORITHM)
        calls = []
        model.makeJob().run(lambda i, n, label: calls.append((i, n, label)))
        self.assertEqual(calls, [(0, 2, FILTER), (1, 2, ALGORITHM),
                                 (2, 2, "Done")])

    def test_shape_runs_between_filters_and_algorithm(self):
        image = picture(16, 24)
        model = loaded(image)
        model.setFilterEnabled(FILTER, True)
        model.setShape(StretchToSquare.name)
        model.setAlgorithm(ALGORITHM)
        self.assertEqual(model.makeJob().steps(),
                         [FILTER, StretchToSquare.name, ALGORITHM])
        model.recompute()
        squared = StretchToSquare().apply(applyFilters(image, {FILTER}))
        self.assertEqual(squared.shape, (24, 24, 3))
        np.testing.assert_array_equal(model.current,
                                      MirrorFold().apply(squared))

    def test_shape_change_reuses_filtered(self):
        model = loaded(picture(16, 24))
        model.setShape(KeepShape.name)
        model.setFilterEnabled(FILTER, True)
        model.recompute()
        model.setShape(StretchToSquare.name)
        self.assertEqual(model.makeJob().steps(), [StretchToSquare.name])

    def test_square_picture_skips_shape_step(self):
        model = loaded()
        model.setAlgorithm(ALGORITHM)
        self.assertEqual(model.makeJob().steps(), [ALGORITHM])

    def test_default_squares_rectangle_on_open(self):
        model = loaded(picture(16, 24))
        self.assertEqual(model.shapeName, StretchToSquare.name)
        self.assertFalse(model.isUpToDate())
        model.recompute()
        self.assertEqual(model.current.shape, (24, 24, 3))

    def test_square_original_is_up_to_date_on_open(self):
        self.assertTrue(loaded().isUpToDate())

    def test_open_resets_shape_and_size(self):
        model = loaded()
        model.setShape(KeepShape.name)
        model.setSize('256 px')
        model.open(picture(), 'other.png')
        self.assertEqual(model.shapeName, StretchToSquare.name)
        self.assertEqual(model.sizeName, DEFAULT_SIZE)
        self.assertTrue(model.isUpToDate())

    def test_size_runs_last(self):
        model = loaded(picture(16, 24))
        model.setAlgorithm(ALGORITHM)
        model.setSize(sizeByName('256 px').name)
        self.assertEqual(model.makeJob().steps(),
                         [StretchToSquare.name, ALGORITHM, '256 px'])
        model.recompute()
        squared = MirrorFold().apply(StretchToSquare().apply(picture(16, 24)))
        np.testing.assert_array_equal(model.current,
                                      LongerSide(256).apply(squared))
        self.assertEqual(model.current.shape, (256, 256, 3))

    def test_size_keeps_rectangle_proportions(self):
        model = loaded(picture(16, 24))
        model.setShape(KeepShape.name)
        model.setSize('512 px')
        model.recompute()
        self.assertEqual(model.current.shape, (341, 512, 3))

    def test_matching_size_skips_the_step(self):
        model = loaded(picture(256))
        self.assertEqual(model.sizeName, DEFAULT_SIZE)
        model.setSize('256 px')
        self.assertEqual(model.makeJob().steps(), [])
        model.recompute()
        self.assertIs(model.current, model.original)

    def test_downscale_averages_and_keeps_wrap(self):
        tile = np.zeros((64, 64, 3), np.uint8)
        tile[:, ::2] = 200                       # 1 px stripes, mean 100
        out = LongerSide(32).apply(tile)
        self.assertEqual(out.shape, (32, 32, 3))
        self.assertTrue(np.all(out == 100))

    def test_save_bakes_and_resets(self):
        model = loaded()
        model.setFilterEnabled(FILTER, True)
        model.recompute()
        result = model.current
        model.setSize('256 px')
        model.markSaved()
        self.assertIs(model.original, result)
        self.assertEqual(model.enabledFilters, set())
        self.assertEqual(model.sizeName, DEFAULT_SIZE)
        self.assertTrue(model.isUpToDate())


if __name__ == '__main__':
    unittest.main()
