class ExtractionError(Exception):
    """A file could not be read in the format it was taken for."""


class ToolError(ExtractionError):
    """An external program (tesseract, catdoc) failed."""


class ToolMissing(ToolError):
    """The program is not installed."""


class ToolTimeout(ToolError):
    """The program ran out of its time budget."""


class ToolFailed(ToolError):
    """The program exited with an error, which usually means it could not read
    the file."""
