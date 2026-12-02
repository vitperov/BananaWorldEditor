# SPDX-License-Identifier: MIT
# Copyright (c) 2022-2026 Vitaly Perov
#
# Invariants of the seamless-texture algorithms: size and value range
# are preserved, the conversion is a pure function, and the wrap seam
# of the result is far smaller than the seam of a worst-case input.
#
# Run from the repository root:
#   python3 -m unittest discover -s tests

import os
import sys
import unittest

import numpy as np

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_ROOT)

from modules.TextureEditor.SeamlessAlgorithms import (ALGORITHMS,
                                                      algorithmByName)


def gradient(width, height):
    """Horizontal+vertical gradient: the least tileable image there is."""
    y, x = np.mgrid[0:height, 0:width]
    return np.stack([255 * x // (width - 1), 255 * y // (height - 1),
                     np.full_like(x, 128)], axis=-1).astype(np.uint8)


def noisy(width, height, seed=7):
    rng = np.random.default_rng(seed)
    return rng.integers(0, 256, (height, width, 3), dtype=np.uint8)


def seamJump(pixels):
    """Mean channel difference across the tile wrap, both axes."""
    p = pixels.astype(int)
    jumps = np.concatenate([np.abs(p[:, 0] - p[:, -1]).ravel(),
                            np.abs(p[0] - p[-1]).ravel()])
    return jumps.mean()


class SeamlessAlgorithms(unittest.TestCase):

    def test_size_range_and_purity(self):
        source = noisy(21, 13)
        frozen = source.copy()
        for algorithm in ALGORITHMS:
            result = algorithm.apply(source)
            np.testing.assert_array_equal(source, frozen, algorithm.name)
            self.assertEqual(result.shape, (13, 21, 3), algorithm.name)
            self.assertEqual(result.dtype, np.uint8, algorithm.name)
            np.testing.assert_array_equal(result, algorithm.apply(source),
                                          algorithm.name)

    def test_one_pixel_axes(self):
        for shape in [(1, 1, 3), (1, 7, 3), (7, 1, 3)]:
            source = noisy(shape[1], shape[0])
            for algorithm in ALGORITHMS:
                self.assertEqual(algorithm.apply(source).shape, shape,
                                 algorithm.name)

    def test_seam_is_reduced_on_the_worst_case(self):
        source = gradient(32, 24)
        before = seamJump(source)
        for algorithm in ALGORITHMS:
            if algorithm.name == 'Random phase':
                continue        # synthesis: a ramp has no grain to copy
            after = seamJump(algorithm.apply(source))
            self.assertLess(after, before / 4.0,
                            f"{algorithm.name}: seam {after} vs {before}")

    def test_mirror_edges_are_exactly_equal(self):
        result = algorithmByName('Mirror fold').apply(noisy(20, 16))
        np.testing.assert_array_equal(result[:, 0], result[:, -1])
        np.testing.assert_array_equal(result[0], result[-1])

    def test_min_error_cut_follows_the_cheapest_path(self):
        from modules.TextureEditor.SeamlessAlgorithms import MinErrorCut
        a = np.zeros((6, 8, 3), np.uint8)
        b = np.full((6, 8, 3), 200, np.uint8)
        b[:, 5] = 0                 # a and b agree only in column 5
        np.testing.assert_array_equal(MinErrorCut.minimumCut(a, b),
                                      np.full(6, 5))

    def test_min_error_cut_copies_pixels_without_blending(self):
        source = noisy(24, 20)
        algorithm = algorithmByName('Min-error cut')
        folded = algorithm._foldAxis(algorithm._foldAxis(source, 1), 0)
        values = {tuple(p) for p in source.reshape(-1, 3)}
        self.assertTrue(all(tuple(p) in values for p in folded.reshape(-1, 3)))

    def test_periodic_poisson_keeps_interior_laplacian(self):
        # The smooth remainder is harmonic away from the borders, so
        # the periodic component has the exact interior Laplacian of
        # the input (up to rounding): detail is untouched, not blurred.
        source = noisy(40, 30, seed=3) // 2 + 64      # clipping-free
        out = algorithmByName('Periodic Poisson').apply(source).astype(float)

        def laplacian(a):
            inner = a[2:-2, 2:-2]
            return (a[1:-3, 2:-2] + a[3:-1, 2:-2] + a[2:-2, 1:-3]
                    + a[2:-2, 3:-1] - 4.0 * inner)

        residual = laplacian(out) - laplacian(source.astype(float))
        self.assertLess(np.abs(residual).max(), 4.0)   # rounding only

    def test_periodic_poisson_seam_matches_interior_step(self):
        # On a ramp the tile should continue across the wrap as if it
        # were interior: the jump falls from the full 0..255 swing to
        # about one interior step of the source (the ramp itself moves
        # into the smooth remainder, so the output is nearly flat).
        source = gradient(32, 24)
        out = algorithmByName('Periodic Poisson').apply(source).astype(float)
        sourceStep = (np.abs(np.diff(source.astype(float), axis=1)).mean()
                      + np.abs(np.diff(source.astype(float), axis=0)).mean()) / 2.0
        self.assertLess(seamJump(out), 1.5 * sourceStep)

    def test_random_phase_keeps_histogram_and_spectrum(self):
        from modules.TextureEditor.SeamlessAlgorithms import (PeriodicPoisson,
                                                              RandomPhase)
        source = noisy(40, 30, seed=5)
        out = RandomPhase().apply(source)
        for channel in range(3):
            # Binned matching: the histograms agree to a pixel or two.
            before = np.bincount(source[..., channel].ravel(), minlength=256)
            after = np.bincount(out[..., channel].ravel(), minlength=256)
            self.assertLessEqual(np.abs(before - after).max(), 2)
        periodic = PeriodicPoisson.periodicComponent(source).astype(np.float64)
        synthesized = RandomPhase.synthesize(source).astype(np.float64)
        for image in (periodic, synthesized):
            image -= image.mean(axis=(0, 1))
        expected = np.abs(np.fft.fft2(periodic, axes=(0, 1)))
        actual = np.abs(np.fft.fft2(synthesized, axes=(0, 1)))
        np.testing.assert_allclose(actual, expected, atol=1e-2 * expected.max())
        self.assertGreater(np.abs(out.astype(int) - source).mean(), 20)  # new content

    def test_random_phase_wrap_is_as_smooth_as_the_interior(self):
        from modules.TextureEditor.PreFilters import gaussianBlurReflect
        from modules.TextureEditor.SeamlessAlgorithms import RandomPhase
        rng = np.random.default_rng(9)
        grain = gaussianBlurReflect(rng.normal(size=(48, 64, 3)).astype(np.float32), 2.0)
        source = np.clip(grain * 80 + 128, 0, 255).astype(np.uint8)
        out = RandomPhase().apply(source).astype(float)
        interior = (np.abs(np.diff(out, axis=1)).mean()
                    + np.abs(np.diff(out, axis=0)).mean()) / 2.0
        self.assertLess(seamJump(out), 1.5 * interior)
        self.assertLess(seamJump(out), seamJump(source) / 2.0)

    def test_border_spectrum_matches_full_transform(self):
        from modules.TextureEditor.SeamlessAlgorithms import PeriodicPoisson
        image = noisy(12, 9, seed=2).astype(np.float32)
        v = np.zeros_like(image)
        v[0] += image[-1] - image[0]
        v[-1] += image[0] - image[-1]
        v[:, 0] += image[:, -1] - image[:, 0]
        v[:, -1] += image[:, 0] - image[:, -1]
        expected = np.fft.rfft2(v, axes=(0, 1))
        expected[0, 0] = 0.0
        actual = PeriodicPoisson.smoothSpectrum(image)
        fx = 2.0 * np.cos(2.0 * np.pi * np.arange(12 // 2 + 1) / 12)
        fy = 2.0 * np.cos(2.0 * np.pi * np.arange(9) / 9)
        actual = actual * (fy[:, None] + fx[None, :] - 4.0)[..., None]
        np.testing.assert_allclose(actual, expected, atol=1e-2)

    def test_poisson_cut_leaves_no_lighting_step(self):
        # Fine texture under a strong lighting ramp: the cut alone keeps
        # the bright/dark step along its path, Poisson first removes it.
        from modules.TextureEditor.PreFilters import gaussianBlurReflect
        rng = np.random.default_rng(3)
        height, width = 96, 128
        y, x = np.mgrid[0:height, 0:width]
        light = (0.6 + 0.8 * x / width) * (0.8 + 0.4 * y / height)
        texture = gaussianBlurReflect(rng.normal(
            size=(height, width, 3)).astype(np.float32), 1.5) * 60 + 128
        source = np.clip(texture * light[..., None], 0, 255).astype(np.uint8)

        def worstStep(tile):
            big = np.tile(tile.astype(float).mean(axis=2), (2, 2))
            return max(np.abs(np.diff(big.mean(axis=0))).max(),
                       np.abs(np.diff(big.mean(axis=1))).max())

        cutOnly = worstStep(algorithmByName('Min-error cut').apply(source))
        combined = worstStep(
            algorithmByName('Poisson + min-error cut').apply(source))
        self.assertLess(combined, cutOnly / 2.0)

    @staticmethod
    def stones(size=96, seed=3):
        """Voronoi cells with dark joints: an irregular stone floor."""
        rng = np.random.default_rng(seed)
        y, x = np.mgrid[0:size, 0:size]
        points = rng.uniform(0, size, (30, 2))
        squared = ((y[..., None] - points[:, 0]) ** 2
                   + (x[..., None] - points[:, 1]) ** 2)
        cell = squared.argmin(-1)
        squared.sort(-1)
        joint = (np.sqrt(squared[..., 1]) - np.sqrt(squared[..., 0])) < 1.5
        colors = rng.uniform(80, 180, (30, 3))
        image = np.where(joint[..., None], 40.0, colors[cell])
        return np.clip(image + rng.normal(0, 5, image.shape),
                       0, 255).astype(np.uint8)

    def test_quilting_tile_border_is_not_an_outlier(self):
        # In a 2 x 2 tiling the join between copies should jump no more
        # than the stone joints everywhere else do.
        out = algorithmByName('Patch quilting').apply(self.stones())
        big = np.tile(out.astype(float), (2, 2, 1))
        columns = np.abs(np.diff(big, axis=1)).mean(axis=(0, 2))
        rows = np.abs(np.diff(big, axis=0)).mean(axis=(1, 2))
        self.assertLess(columns.max(), 3.0 * np.median(columns))
        self.assertLess(rows.max(), 3.0 * np.median(rows))

    def test_quilting_copies_source_pixels_deterministically(self):
        source = self.stones()
        algorithm = algorithmByName('Patch quilting')
        out = algorithm.apply(source)
        values = {tuple(p) for p in source.reshape(-1, 3)}
        self.assertTrue(all(tuple(p) in values for p in out.reshape(-1, 3)))
        np.testing.assert_array_equal(out, algorithm.apply(source))

    def test_quilting_small_image_falls_back_to_the_cut(self):
        from modules.TextureEditor.SeamlessAlgorithms import MinErrorCut
        source = noisy(21, 13)
        np.testing.assert_array_equal(
            algorithmByName('Patch quilting').apply(source),
            MinErrorCut().apply(source))

    def test_every_algorithm_is_described(self):
        for algorithm in ALGORITHMS:
            self.assertGreater(len(algorithm.description), 40, algorithm.name)

    def test_unique_names_and_lookup(self):
        names = [a.name for a in ALGORITHMS]
        self.assertEqual(len(names), len(set(names)))
        for name in names:
            self.assertIs(algorithmByName(name), ALGORITHMS[names.index(name)])
        with self.assertRaises(KeyError):
            algorithmByName('nope')


if __name__ == '__main__':
    unittest.main()
