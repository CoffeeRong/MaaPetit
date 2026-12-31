"""Image measurements shared by drag and keyboard scans. No capture or map state."""


class StitchConflict(ValueError):
    """One-based position in the recorded scan. A missing column denotes a row transition."""

    def __init__(self, message: str, *, at: tuple[int, int | None] | None = None) -> None:
        super().__init__(message)
        self.at = at
