# SPDX-License-Identifier: MIT
# Copyright (c) 2022-2026 Vitaly Perov
#
# State of the texture editor: the image being edited (a uint8 RGB array,
# see SeamlessAlgorithms), the file it came from, the enabled
# pre-filters, the output shape, the seamless conversion and the output
# size currently applied.
# Pipeline: original -> enabled pre-filters (fixed order) -> shape
# -> algorithm -> size.
# No Qt dependencies; the window does the QImage/file work.
#
# Computing is split from state so it can run off the GUI thread:
# makeJob() snapshots the state into a PipelineJob, job.run() does the
# work (safe in any thread, touches no model state) and acceptResult()
# stores it only if the state has not changed meanwhile. recompute()
# does all three inline.

from typing import Callable, FrozenSet, Optional, Set

from modules.TextureEditor.OutputSize import DEFAULT_SIZE, sizeByName
from modules.TextureEditor.PreFilters import FILTERS
from modules.TextureEditor.SeamlessAlgorithms import Image, algorithmByName
from modules.TextureEditor.Shape import DEFAULT_SHAPE, shapeByName

# progress(stepIndex, stepCount, stepLabel), called before each step.
Progress = Callable[[int, int, str], None]


class PipelineJob:
    """One run of the pipeline on a snapshot of the model state."""

    def __init__(self, version: int, original: Image,
                 filterNames: FrozenSet[str], shapeName: str,
                 algorithmName: str, sizeName: str,
                 cachedFiltered: Optional[Image]):
        self.version = version
        self.filterNames = filterNames
        self.shapeName = shapeName
        self.algorithmName = algorithmName
        self.sizeName = sizeName
        self._original = original
        self._cachedFiltered = cachedFiltered
        self.filtered: Optional[Image] = None
        self.current: Optional[Image] = None

    def steps(self, filtered: Optional[Image] = None):
        """Step labels in run order. The shape and size steps only
        appear when they change the picture; before the filters ran
        that is judged on the original size (the crop may still change
        it), run() lists the final steps once the filtered size is
        known."""
        names = []
        if self._cachedFiltered is None:
            names += [f.name for f in FILTERS if f.name in self.filterNames]
        sized = filtered if filtered is not None else self._cachedFiltered
        if sized is None:
            sized = self._original
        height, width = sized.shape[:2]
        shape = shapeByName(self.shapeName)
        if not shape.keeps(height, width):
            names.append(self.shapeName)
        height, width = shape.resultSize(height, width)
        if self.algorithmName != TextureEditorModel.ORIGINAL:
            names.append(self.algorithmName)
        if not sizeByName(self.sizeName).keeps(height, width):
            names.append(self.sizeName)
        return names

    def run(self, progress: Optional[Progress] = None):
        steps = self.steps()
        step = 0

        def report(label):
            if progress:
                progress(step, len(steps), label)

        pixels = self._cachedFiltered
        if pixels is None:
            pixels = self._original
            for prefilter in FILTERS:
                if prefilter.name in self.filterNames:
                    report(prefilter.name)
                    pixels = prefilter.apply(pixels)
                    step += 1
        self.filtered = pixels
        steps = self.steps(pixels)
        shape = shapeByName(self.shapeName)
        if not shape.keeps(*pixels.shape[:2]):
            report(self.shapeName)
            pixels = shape.apply(pixels)
            step += 1
        if self.algorithmName != TextureEditorModel.ORIGINAL:
            report(self.algorithmName)
            pixels = algorithmByName(self.algorithmName).apply(pixels)
            step += 1
        size = sizeByName(self.sizeName)
        if not size.keeps(*pixels.shape[:2]):
            report(self.sizeName)
            pixels = size.apply(pixels)
            step += 1
        self.current = pixels
        if progress:
            progress(step, len(steps), "Done")


class TextureEditorModel:
    # Dropdown entry meaning "no conversion". After a save the saved
    # image is the new original, so the selection falls back to this.
    ORIGINAL = 'Original'

    def __init__(self):
        self.filePath: Optional[str] = None
        self.original: Optional[Image] = None
        self.current: Optional[Image] = None
        self.algorithmName = self.ORIGINAL
        self.enabledFilters: Set[str] = set()
        # Preferences rather than edits: they survive open and save.
        self.shapeName = DEFAULT_SHAPE
        self.sizeName = DEFAULT_SIZE
        # Bumped on every state change; a job's result is accepted only
        # if its version is still current.
        self.version = 0
        # Original after the pre-filters, for the filter set it was made
        # with: switching the algorithm reuses it.
        self._filtered: Optional[Image] = None
        self._filteredFor: Optional[FrozenSet[str]] = None
        self._currentVersion = 0

    def isLoaded(self) -> bool:
        return self.original is not None

    def isUpToDate(self) -> bool:
        """current matches the selected filters and algorithm."""
        return self._currentVersion == self.version

    def open(self, pixels: Image, filePath: str):
        self.filePath = filePath
        self.original = pixels
        self._reset()

    def setAlgorithm(self, name: str):
        """Select a conversion; nothing touches the file. current is
        stale until a job for the new state is accepted."""
        self.algorithmName = name
        self.version += 1

    def setShape(self, name: str):
        self.shapeName = name
        self.version += 1

    def setSize(self, name: str):
        self.sizeName = name
        self.version += 1

    def setFilterEnabled(self, name: str, enabled: bool):
        if enabled:
            self.enabledFilters.add(name)
        else:
            self.enabledFilters.discard(name)
        self.version += 1

    def makeJob(self) -> PipelineJob:
        filters = frozenset(self.enabledFilters)
        cached = self._filtered if self._filteredFor == filters else None
        return PipelineJob(self.version, self.original, filters,
                           self.shapeName, self.algorithmName,
                           self.sizeName, cached)

    def acceptResult(self, job: PipelineJob) -> bool:
        if job.version != self.version:
            return False
        self._filtered, self._filteredFor = job.filtered, job.filterNames
        self.current = job.current
        self._currentVersion = job.version
        return True

    def recompute(self):
        """Run the pipeline inline (tests, scripts)."""
        if self.isLoaded() and not self.isUpToDate():
            job = self.makeJob()
            job.run()
            self.acceptResult(job)

    def markSaved(self):
        """The current image was written to filePath: it is the new
        original, the filters and the conversion selection reset (they
        are baked into the saved image). Shape and size stay selected."""
        self.original = self.current
        self._reset()

    def _reset(self):
        self.algorithmName = self.ORIGINAL
        self.enabledFilters = set()
        self.version += 1
        self._filtered, self._filteredFor = self.original, frozenset()
        self.current = self.original
        # An original the shape or size would change is not the result
        # yet: current stays stale until a job delivers it.
        height, width = self.original.shape[:2]
        shape = shapeByName(self.shapeName)
        if (shape.keeps(height, width) and sizeByName(self.sizeName)
                .keeps(*shape.resultSize(height, width))):
            self._currentVersion = self.version
