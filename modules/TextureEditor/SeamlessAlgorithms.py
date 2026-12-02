# SPDX-License-Identifier: MIT
# Copyright (c) 2022-2026 Vitaly Perov
#
# Algorithms that turn a texture into a seamlessly tileable one.
# No Qt dependencies: an image is a numpy uint8 array of shape
# (height, width, 3), RGB. The texture editor window converts QImage to
# this array and back; the unit tests use the arrays directly.
#
# Every algorithm is a pure function of the input image (never modifies
# it) and keeps the image size. All work is vectorized numpy. "Original"
# (no conversion) is represented by the absence of an algorithm, not by
# a class here.

import numpy as np

Image = np.ndarray      # (height, width, 3) uint8, RGB


def _lerp(a: np.ndarray, b: np.ndarray, t) -> np.ndarray:
    """a..b at t, rounded half-to-even to uint8; t broadcasts against
    the pixel arrays (scalar, per row or per column)."""
    a = a.astype(np.float64)
    return np.rint(a + (b.astype(np.float64) - a) * t).astype(np.uint8)


def _smoothstep(t: np.ndarray) -> np.ndarray:
    t = np.clip(t, 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


class MirrorFold:
    """Mirror the far half of the image back onto itself, on both axes.

    The right/bottom halves become reflections of the left/top halves,
    so opposite edges are identical and the tile repeats without a
    jump. Cheap and lossless near the edges, but the content becomes
    symmetric and the mirror line may show on structured textures.
    """

    name = 'Mirror fold'
    description = (
        "Reflects the right and bottom halves back over the left and "
        "top, so opposite edges match exactly. Fast and keeps every "
        "pixel sharp, but the result is symmetric and the mirror line "
        "can show on regular patterns.")

    def apply(self, pixels: Image) -> Image:
        height, width = pixels.shape[:2]

        def fold(n):
            i = np.arange(n)
            return np.where(i < (n + 1) // 2, i, n - 1 - i)

        return pixels[fold(height)][:, fold(width)]


class OffsetBlend:
    """GIMP-style "make seamless": blend with a half-offset copy.

    The image is wrapped by half its size (which moves the old edges to
    the center and makes the new edges continuous by construction), and
    the two layers are cross-faded: original in the center, offset copy
    toward the borders. Content is preserved, but overlapping doubles
    features in the blend band (ghosting) on high-contrast textures.
    """

    name = 'Offset blend'
    description = (
        "Shifts the picture by half its size, which moves the old edges "
        "to the middle, and fades between the two layers there. Keeps "
        "the overall look, but busy textures can show faint double "
        "images in the faded band.")

    def apply(self, pixels: Image) -> Image:
        height, width = pixels.shape[:2]
        shifted = np.roll(pixels, (-(height // 2), -(width // 2)), axis=(0, 1))

        def distance(n):
            # 0 at the center, 1 at both borders (a 1-pixel axis is
            # all center).
            if n == 1:
                return np.zeros(1)
            half = (n - 1) / 2.0
            return np.abs(np.arange(n) - half) / half

        # 0 in the center half of each axis, 1 at the border.
        alpha = _smoothstep(np.maximum(distance(height)[:, None],
                                       distance(width)[None, :]) * 2.0 - 1.0)
        return _lerp(pixels, shifted, alpha[..., None])


class OverlapCrossfade:
    """Photoshop-style overlap: wrap a margin strip over the far edge.

    A quarter-size strip from the right/bottom is laid over the
    left/top edge with a linear cross-fade (the standard overlap trick
    used when hand-making tiles), then the slightly smaller result is
    scaled back to the original size bilinearly. No mirroring and no
    center ghosting; the whole image grows by a few percent.
    """

    name = 'Overlap crossfade'
    description = (
        "Wraps a strip from the right and bottom over the opposite edge "
        "and fades it in, like overlapping two prints. No mirroring and "
        "nothing changes in the middle; the picture is stretched back by "
        "a few percent, and the fade can look soft.")

    def apply(self, pixels: Image) -> Image:
        height, width = pixels.shape[:2]
        blended = self._foldAxis(pixels, axis=1)                # columns
        blended = self._foldAxis(blended, axis=0)               # rows
        return self._resize(blended, width, height)

    @staticmethod
    def _foldAxis(pixels: Image, axis: int) -> Image:
        """Keep the first length - margin lines; fade the last margin
        lines in over the first ones."""
        view = np.moveaxis(pixels, axis, 1)
        length = view.shape[1]
        if length < 2:          # a single line already tiles
            return pixels
        margin = max(1, length // 4)
        kept = length - margin
        out = view[:, :kept].copy()
        alpha = (np.arange(margin) + 1) / (margin + 1)
        out[:, :margin] = _lerp(view[:, kept:kept + margin], view[:, :margin],
                                alpha[None, :, None])
        return np.moveaxis(out, 1, axis)

    @staticmethod
    def _resize(pixels: Image, width: int, height: int) -> Image:
        """Corner-aligned bilinear resize, rounded after the horizontal
        pass (done once over the source rows) and after the vertical."""
        srcH, srcW = pixels.shape[:2]

        def axis(target, source):
            if target > 1:
                pos = np.arange(target) * (source - 1) / (target - 1)
            else:
                pos = np.zeros(target)
            low = (np.minimum(pos.astype(int), source - 2) if source > 1
                   else np.zeros(target, int))
            high = np.minimum(low + 1, source - 1)
            return low, high, pos - low

        y0, y1, ty = axis(height, srcH)
        x0, x1, tx = axis(width, srcW)
        across = _lerp(pixels[:, x0], pixels[:, x1], tx[None, :, None])
        return _lerp(across[y0], across[y1], ty[:, None, None])


class MinErrorCut:
    """Efros-Freeman minimum error boundary cut ("Image Quilting",
    SIGGRAPH 2001), applied to the tile wrap.

    As in Overlap crossfade, a quarter-size strip from the right/bottom
    is laid over the left/top edge, but instead of fading the two
    layers, the overlap is split along the path of least squared
    difference (dynamic programming, the path moves at most one pixel
    sideways per line). Left of the path comes from the far strip,
    right of it from the original edge; no pixel is blended, so there
    is no ghosting or blur. Columns are cut first, then rows; the
    result is scaled back to the original size.
    """

    name = 'Min-error cut'
    description = (
        "Wraps a strip like Overlap crossfade, but instead of fading it "
        "cuts along the path where the two layers match best. No "
        "ghosting or blur, so it suits stones, bricks and grass; a "
        "strong lighting difference can leave a visible cut line.")

    def apply(self, pixels: Image) -> Image:
        height, width = pixels.shape[:2]
        cut = self._foldAxis(pixels, axis=1)                    # columns
        cut = self._foldAxis(cut, axis=0)                       # rows
        return OverlapCrossfade._resize(cut, width, height)

    @classmethod
    def _foldAxis(cls, pixels: Image, axis: int) -> Image:
        view = np.moveaxis(pixels, axis, 1)
        length = view.shape[1]
        margin = max(2, length // 4)
        kept = length - margin
        if kept < 1:            # too short to overlap; already trivial
            return pixels
        far = view[:, kept:kept + margin]       # precedes the head on wrap
        head = view[:, :margin]
        out = view[:, :kept].copy()
        boundary = cls.minimumCut(far, head)    # per line, in 1..margin-1
        take = np.arange(margin)[None, :] < boundary[:, None]
        out[:, :margin] = np.where(take[..., None], far, head)
        return np.moveaxis(out, 1, axis)

    @staticmethod
    def minimumCut(a: Image, b: Image) -> np.ndarray:
        """Per line i, the index c where the overlap switches from a to
        b (columns < c from a). c stays in 1..margin-1, so the outer
        columns always come from the side that continues the wrap, and
        |c[i] - c[i-1]| <= 1."""
        diff = a.astype(np.float64) - b.astype(np.float64)
        error = (diff * diff).sum(axis=2)[:, 1:]    # cost of switching at c
        lines, options = error.shape
        total = error.copy()
        back = np.zeros((lines, options), dtype=np.int64)
        index = np.arange(options)
        for i in range(1, lines):
            prev = total[i - 1]
            left = np.concatenate([[np.inf], prev[:-1]])
            right = np.concatenate([prev[1:], [np.inf]])
            choice = np.argmin(np.stack([prev, left, right]), axis=0)
            back[i] = index + np.array([0, -1, 1])[choice]
            total[i] += np.choose(choice, [prev, left, right])
        path = np.empty(lines, dtype=np.int64)
        path[-1] = np.argmin(total[-1])
        for i in range(lines - 1, 0, -1):
            path[i - 1] = back[i, path[i]]
        return path + 1


class PeriodicPoisson:
    """Moisan's periodic-plus-smooth decomposition (JMIV 2011): the
    gradient-domain way to make a tile.

    The image is split into a periodic component and a smooth remainder
    that carries exactly the jump across the tile borders; the split is
    the solution of a Poisson equation and is computed in closed form
    with one FFT. Keeping the periodic component leaves every interior
    gradient untouched (no blur, no ghosting, no doubled content) and
    spreads the border mismatch smoothly over the whole image, so a
    brightness or color difference between opposite edges disappears.
    Structure that does not line up across the wrap stays misaligned.
    """

    name = 'Periodic Poisson'
    description = (
        "Evens out the color and brightness mismatch between opposite "
        "edges by spreading it smoothly over the whole picture. Detail "
        "stays exactly where it is: nothing is blurred, mirrored or "
        "doubled. A pattern that does not line up across the edge stays "
        "misaligned; enable the crop pre-filter for those.")

    def apply(self, pixels: Image) -> Image:
        periodic = self.periodicComponent(pixels.astype(np.float64))
        return np.clip(np.rint(periodic), 0.0, 255.0).astype(np.uint8)

    @staticmethod
    def periodicComponent(image: np.ndarray) -> np.ndarray:
        """Moisan's periodic component of a (height, width, c) image:
        same mean, same interior gradients, continuous wrap. float32
        and the half spectrum (rfft2): a quarter of the memory traffic
        of complex128 on a 4K texture, precision far below a gray
        level."""
        image = image.astype(np.float32, copy=False)
        height, width = image.shape[:2]
        smooth = np.fft.irfft2(PeriodicPoisson.smoothSpectrum(image),
                               s=(height, width), axes=(0, 1))
        return image - smooth

    @staticmethod
    def smoothSpectrum(image: np.ndarray) -> np.ndarray:
        """rfft2 of the smooth remainder: the border jump's spectrum
        divided by the periodic laplacian, which is diagonal in the
        Fourier basis. The border jump (Moisan's boundary image v: what
        each border pixel gains from its wrap neighbor on the other
        side) is non-zero on four lines only, so its 2D spectrum is the
        sum of four outer products of a 1D spectrum and a phase ramp:
        1D transforms instead of a full-size 2D one."""
        height, width = image.shape[:2]
        rowJump = image[-1] - image[0]            # v[0]; v[-1] is -rowJump
        columnJump = image[:, -1] - image[:, 0]   # v[:, 0]; v[:, -1] is -columnJump
        ky = np.exp(2j * np.pi * np.arange(height) / height).astype(np.complex64)
        kx = np.exp(2j * np.pi * np.arange(width // 2 + 1) / width).astype(np.complex64)
        spectrum = np.fft.rfft(rowJump, axis=0)[None] * (1 - ky)[:, None, None]
        spectrum += np.fft.fft(columnJump, axis=0)[:, None, :] * (1 - kx)[None, :, None]
        fx = 2.0 * np.cos(2.0 * np.pi * np.arange(width // 2 + 1) / width)
        fy = 2.0 * np.cos(2.0 * np.pi * np.arange(height) / height)
        denominator = (fy[:, None] + fx[None, :] - 4.0).astype(np.float32)[..., None]
        with np.errstate(divide='ignore', invalid='ignore'):
            spectrum /= denominator
        spectrum[0, 0] = 0.0        # the mean is kept by the periodic part
        return spectrum


class PoissonCut:
    """Periodic Poisson, then the min-error cut.

    The order matters. Poisson first removes the brightness and color
    difference between opposite edges, so the two layers of the cut
    overlap differ only in structure; the cut then picks the path where
    the structure matches and no lighting step is left along it. The
    other way round does nothing extra: the cut already makes the wrap
    continuous, so Poisson finds no jump to remove, while the lighting
    step stays inside the tile along the cut.
    """

    name = 'Poisson + min-error cut'
    description = (
        "For stones, bricks or grass photographed under uneven light. "
        "First evens out the brightness between opposite edges, then "
        "cuts the overlap along the path where the pattern matches "
        "best, so neither a lighting step nor blur or ghosting is left.")

    def apply(self, pixels: Image) -> Image:
        return MinErrorCut().apply(PeriodicPoisson().apply(pixels))


class PatchQuilting:
    """Efros-Freeman image quilting ("Image Quilting for Texture
    Synthesis and Transfer", SIGGRAPH 2001), on a torus.

    The canvas is covered by a grid of square blocks with overlapping
    bands, filled in raster order with patches copied from random spots
    of the source. Each patch is chosen among CANDIDATES random pulls
    as the one that matches the already-placed pixels in its bands
    best (smallest squared error; a small TOLERANCE keeps some variety
    among near-ties), then joined along every band with the minimum
    error boundary cut. The canvas is a torus: the last blocks of the
    grid wrap over the first ones, get cut against them like any other
    neighbor, and so the result tiles by construction. Since content
    is reshuffled, a unique feature of the source no longer repeats in
    a visible grid. Images too small for patches fall back to the
    plain min-error cut.
    """

    name = 'Patch quilting'
    description = (
        "Rebuilds the texture from shuffled pieces of itself, joined "
        "along best-matching cuts, so it tiles and a one-off stain or "
        "crack no longer repeats in a visible grid. Good for stones, "
        "grass, bark or dirt; regular patterns like bricks may lose "
        "their alignment.")

    MIN_SIZE = 48            # below this there is no room for patches
    CANDIDATES = 64          # random patches tried per block
    TOLERANCE = 1.05         # near-ties to the best patch stay in play

    def apply(self, pixels: Image) -> Image:
        height, width = pixels.shape[:2]
        if min(height, width) < self.MIN_SIZE:
            return MinErrorCut().apply(pixels)
        rng = np.random.default_rng(1211)
        block = min(height, width) // 3
        overlap = max(4, block // 4)
        rows = self._positions(height, block, overlap)
        cols = self._positions(width, block, overlap)
        canvas = np.zeros_like(pixels)
        filled = np.zeros((height, width), bool)
        for i in range(len(rows)):
            for j in range(len(cols)):
                self._place(canvas, filled, pixels, rng, block,
                            rows, cols, i, j)
        return canvas

    @staticmethod
    def _positions(length: int, block: int, overlap: int) -> list:
        """Evenly spread block starts: consecutive blocks (and the last
        wrapped over position 0) overlap by at least overlap - 1."""
        count = -(-length // (block - overlap))        # ceil
        return [round(k * length / count) for k in range(count)]

    def _place(self, canvas, filled, pixels, rng, block, rows, cols, i, j):
        height, width = canvas.shape[:2]
        window = np.ix_((rows[i] + np.arange(block)) % height,
                        (cols[j] + np.arange(block)) % width)
        constrained = filled[window]
        patch = self._bestPatch(pixels, rng, block,
                                canvas[window], constrained)
        keep = np.ones((block, block), bool)   # patch wins; cuts veto
        existing = canvas[window].astype(np.float64)
        span = np.arange(block)
        cut = MinErrorCut.minimumCut
        if i > 0:                              # top band: existing above
            margin = rows[i - 1] + block - rows[i]
            c = cut(np.swapaxes(existing[:margin], 0, 1),
                    np.swapaxes(patch[:margin], 0, 1))
            keep[:margin] &= span[:margin, None] >= c[None, :]
        if j > 0:                              # left band: existing left
            margin = cols[j - 1] + block - cols[j]
            c = cut(existing[:, :margin], patch[:, :margin])
            keep[:, :margin] &= span[None, :margin] >= c[:, None]
        if j == len(cols) - 1:                 # wrap: existing right
            margin = cols[-1] + block - width
            c = cut(patch[:, -margin:], existing[:, -margin:])
            keep[:, -margin:] &= span[None, :margin] < c[:, None]
        if i == len(rows) - 1:                 # wrap: existing below
            margin = rows[-1] + block - height
            c = cut(np.swapaxes(patch[-margin:], 0, 1),
                    np.swapaxes(existing[-margin:], 0, 1))
            keep[-margin:] &= span[:margin, None] < c[None, :]
        # The bands are always fully placed already, so the cuts only
        # veto inside them and unfilled pixels are always taken.
        canvas[window] = np.where(keep[..., None],
                                  patch.astype(canvas.dtype),
                                  canvas[window])
        filled[window] = True

    def _bestPatch(self, pixels, rng, block, existing, constrained):
        """The candidate patch matching the filled pixels best, as
        float64. The first block of all has nothing to match and is a
        single random pull."""
        height, width = pixels.shape[:2]
        ys = rng.integers(0, height - block + 1, self.CANDIDATES)
        xs = rng.integers(0, width - block + 1, self.CANDIDATES)
        if not constrained.any():
            return pixels[ys[0]:ys[0] + block,
                          xs[0]:xs[0] + block].astype(np.float64)
        target = existing.astype(np.float64)
        costs = np.empty(self.CANDIDATES)
        for k in range(self.CANDIDATES):
            patch = pixels[ys[k]:ys[k] + block,
                           xs[k]:xs[k] + block].astype(np.float64)
            costs[k] = (((patch - target) ** 2).sum(axis=2)
                        [constrained].sum())
        ties = np.flatnonzero(costs <= costs.min() * self.TOLERANCE + 1e-9)
        pick = ties[rng.integers(0, len(ties))]
        return pixels[ys[pick]:ys[pick] + block,
                      xs[pick]:xs[pick] + block].astype(np.float64)


class RandomPhase:
    """Random phase noise (Galerne, Gousseau, Morel, "Random Phase
    Textures: Theory and Synthesis", IEEE TIP 2011): synthesis for
    micro-textures such as sand, asphalt, concrete or plaster.

    Such a texture is described by its Fourier magnitude spectrum
    alone: grain size, grain contrast and the color correlations. The
    spectrum is kept and the phase replaced by random phase, so the
    result has the same look but none of the source's particular
    features (a stain, a vignette, a tyre mark), and so nothing that
    could repeat in a visible grid when the tile covers a large floor.
    Built in the Fourier basis, the result is periodic by construction:
    a perfect tile.

    Details: the spectrum is taken from Moisan's periodic component
    (PeriodicPoisson), otherwise the border jump leaves a cross in the
    spectrum that becomes streaks. One random phase field is shared by
    the three channels, which keeps the color correlation; it is the
    phase of a real white noise, so it has the Hermitian symmetry that
    makes the inverse transform real. The raw result is Gaussian, so
    each channel is finally histogram-matched to the source: the bright
    sparkle of sand grains and the dark pits of asphalt come back.
    """

    name = 'Random phase'
    description = (
        "For sand, asphalt, concrete, plaster and other fine, even "
        "grain. Rebuilds the texture from its grain statistics alone, "
        "so it tiles perfectly and nothing from the photo can repeat "
        "across a large floor. Uneven lighting or a stain come back as "
        "soft mottling: enable the lighting pre-filter first. Anything "
        "with a shape is lost: cracks, painted lines, bricks or planks "
        "turn into plain grain. Use Patch quilting for those.")

    SEED = 2011

    def apply(self, pixels: Image) -> Image:
        synthesized = self.synthesize(pixels)
        return self.matchHistogram(synthesized, pixels)

    @classmethod
    def synthesize(cls, pixels: Image) -> np.ndarray:
        """The random phase texture itself (float32, not yet matched)."""
        height, width = pixels.shape[:2]
        image = pixels.astype(np.float32)
        # Spectrum of the periodic component, less its mean.
        spectrum = np.fft.rfft2(image, axes=(0, 1))
        spectrum -= PeriodicPoisson.smoothSpectrum(image)
        spectrum[0, 0] = 0.0
        noise = np.random.default_rng(cls.SEED).standard_normal(
            (height, width), dtype=np.float32)
        phase = np.fft.rfft2(noise)
        magnitude = np.abs(phase)
        magnitude[magnitude == 0] = 1.0          # keep such a bin as is
        phase /= magnitude
        spectrum *= phase[..., None]
        out = np.fft.irfft2(spectrum, s=(height, width), axes=(0, 1))
        return out + image.mean(axis=(0, 1), dtype=np.float64).astype(np.float32)

    # Output values are binned this finely for the histogram match: on
    # a 4K texture ~250 pixels share a bin, far below a gray level's
    # share, so the match is exact to well under one level.
    MATCH_BINS = 65536

    @classmethod
    def matchHistogram(cls, values: np.ndarray, reference: Image) -> Image:
        """Per channel, a monotone map of the output values onto gray
        levels that reproduces the reference histogram: classic
        histogram matching of the binned output's cumulative counts
        onto the reference's, through a lookup table. Linear time, no
        sort: a second, not half a minute, on a 4K texture."""
        out = np.empty(reference.shape, np.uint8)
        for channel in range(reference.shape[2]):
            plane = values[..., channel]
            low, high = float(plane.min()), float(plane.max())
            scale = (cls.MATCH_BINS - 1) / max(high - low, 1e-6)
            binned = ((plane - low) * scale).astype(np.int32)
            outCounts = np.cumsum(np.bincount(binned.ravel(), minlength=cls.MATCH_BINS))
            refCounts = np.cumsum(np.bincount(reference[..., channel].ravel(),
                                              minlength=256))
            # The level whose cumulative count first covers the bin's.
            table = np.searchsorted(refCounts, outCounts).clip(0, 255).astype(np.uint8)
            out[..., channel] = table[binned]
        return out


# Dropdown order in the texture editor.
ALGORITHMS = [MirrorFold(), OffsetBlend(), OverlapCrossfade(),
              MinErrorCut(), PeriodicPoisson(),
              PoissonCut(), PatchQuilting(), RandomPhase()]


def algorithmByName(name: str):
    for algorithm in ALGORITHMS:
        if algorithm.name == name:
            return algorithm
    raise KeyError(f"Unknown seamless algorithm: {name}")
