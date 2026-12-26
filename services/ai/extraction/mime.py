"""MIME types that select an extractor."""

PDF = "application/pdf"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
MSWORD = "application/msword"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
XLS = "application/vnd.ms-excel"
PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
PPT = "application/vnd.ms-powerpoint"
# OpenDocument and OpenOffice.org 1.x files read from their content.xml: text,
# presentations, drawings and the 1.x spreadsheets.
ODT = "application/vnd.oasis.opendocument.text"
ODS = "application/vnd.oasis.opendocument.spreadsheet"
# Single-file (flat XML) OpenDocument files of any kind.
FLAT_ODF = "application/vnd.oasis.opendocument.text-flat-xml"
RTF = "application/rtf"
EML = "message/rfc822"
MSG = "application/vnd.ms-outlook"
CSV = "text/csv"
HTML = "text/html"
PLAIN_TEXT = "text/plain"
MARKDOWN = "text/markdown"
OCTET_STREAM = "application/octet-stream"

IMAGES = frozenset(
    {"image/jpeg", "image/png", "image/tiff", "image/gif", "image/bmp", "image/webp"}
)

# Declared types that say nothing about the format.
_GENERIC = frozenset(
    {
        "",
        OCTET_STREAM,
        "application/x-octet-stream",
        "binary/octet-stream",
        "application/unknown",
        "application/download",
        "application/force-download",
    }
)

# Aliases and format variants (templates, macro-enabled and binary Office
# files, older names), mapped to the type of the format they are read as.
_ALIASES = {
    "application/vnd.ms-word.document.macroenabled.12": DOCX,
    "application/vnd.openxmlformats-officedocument.wordprocessingml.template": DOCX,
    "application/vnd.ms-word.template.macroenabled.12": DOCX,
    "application/vnd.ms-word": MSWORD,
    "application/doc": MSWORD,
    "application/x-msword": MSWORD,
    "application/vnd.ms-excel.sheet.macroenabled.12": XLSX,
    "application/vnd.openxmlformats-officedocument.spreadsheetml.template": XLSX,
    "application/vnd.ms-excel.template.macroenabled.12": XLSX,
    "application/vnd.ms-excel.sheet.binary.macroenabled.12": XLS,
    "application/x-msexcel": XLS,
    "application/x-excel": XLS,
    "application/excel": XLS,
    "application/msexcel": XLS,
    "application/vnd.ms-powerpoint.presentation.macroenabled.12": PPTX,
    "application/vnd.openxmlformats-officedocument.presentationml.slideshow": PPTX,
    "application/vnd.ms-powerpoint.slideshow.macroenabled.12": PPTX,
    "application/vnd.openxmlformats-officedocument.presentationml.template": PPTX,
    "application/vnd.ms-powerpoint.template.macroenabled.12": PPTX,
    "application/mspowerpoint": PPT,
    "application/powerpoint": PPT,
    "application/x-mspowerpoint": PPT,
    "application/vnd.oasis.opendocument.text-template": ODT,
    "application/vnd.oasis.opendocument.text-master": ODT,
    "application/vnd.oasis.opendocument.presentation": ODT,
    "application/vnd.oasis.opendocument.presentation-template": ODT,
    "application/vnd.oasis.opendocument.graphics": ODT,
    "application/vnd.oasis.opendocument.graphics-template": ODT,
    "application/vnd.sun.xml.writer": ODT,
    "application/vnd.sun.xml.writer.template": ODT,
    "application/vnd.sun.xml.writer.global": ODT,
    "application/vnd.sun.xml.calc": ODT,
    "application/vnd.sun.xml.calc.template": ODT,
    "application/vnd.sun.xml.impress": ODT,
    "application/vnd.sun.xml.impress.template": ODT,
    "application/vnd.sun.xml.draw": ODT,
    "application/vnd.sun.xml.draw.template": ODT,
    "application/vnd.oasis.opendocument.spreadsheet-template": ODS,
    "application/vnd.oasis.opendocument.spreadsheet-flat-xml": FLAT_ODF,
    "application/vnd.oasis.opendocument.presentation-flat-xml": FLAT_ODF,
    "application/vnd.oasis.opendocument.graphics-flat-xml": FLAT_ODF,
    "application/x-rtf": RTF,
    "text/rtf": RTF,
    "text/richtext": RTF,
    "application/x-pdf": PDF,
    "application/x-outlook-msg": MSG,
    "image/jpg": "image/jpeg",
    "image/pjpeg": "image/jpeg",
    "image/x-ms-bmp": "image/bmp",
}

_EXTENSIONS = {
    "pdf": PDF,
    **dict.fromkeys(("docx", "docm", "dotx", "dotm"), DOCX),
    **dict.fromkeys(("doc", "dot"), MSWORD),
    **dict.fromkeys(("xlsx", "xlsm", "xltx", "xltm"), XLSX),
    **dict.fromkeys(("xls", "xlt", "xlsb"), XLS),
    **dict.fromkeys(("pptx", "pptm", "ppsx", "ppsm", "potx", "potm"), PPTX),
    **dict.fromkeys(("ppt", "pps", "pot"), PPT),
    **dict.fromkeys(
        (
            "odt",
            "ott",
            "odm",
            "odp",
            "otp",
            "odg",
            "otg",
            "sxw",
            "stw",
            "sxg",
            "sxc",
            "stc",
            "sxi",
            "sti",
            "sxd",
            "std",
        ),
        ODT,
    ),
    **dict.fromkeys(("ods", "ots"), ODS),
    **dict.fromkeys(("fodt", "fods", "fodp", "fodg"), FLAT_ODF),
    "rtf": RTF,
    "txt": PLAIN_TEXT,
    "html": HTML,
    "htm": HTML,
    "csv": CSV,
    "md": MARKDOWN,
    "markdown": MARKDOWN,
    "eml": EML,
    "msg": MSG,
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "tif": "image/tiff",
    "tiff": "image/tiff",
    "gif": "image/gif",
    "bmp": "image/bmp",
    "webp": "image/webp",
}

# Formats Docling converts, see
# https://docling-project.github.io/docling/usage/supported_formats/. Audio and
# video are left out: our Docling service has no `asr` extra to transcribe them.
_DOCLING_TYPES = frozenset(
    {
        PDF,
        DOCX,
        XLSX,
        PPTX,
        MSWORD,
        XLS,
        PPT,
        HTML,
        "application/xhtml+xml",
        MARKDOWN,
        "text/x-markdown",
        "text/asciidoc",
        "application/x-latex",
        "text/x-latex",
        CSV,
        "image/png",
        "image/jpeg",
        "image/tiff",
        "image/bmp",
        "image/webp",
    }
)
_DOCLING_EXTENSIONS = frozenset(
    {
        "pdf",
        "docx",
        "xlsx",
        "pptx",
        "doc",
        "xls",
        "ppt",
        "html",
        "htm",
        "xhtml",
        "md",
        "markdown",
        "adoc",
        "asciidoc",
        "tex",
        "latex",
        "csv",
        "png",
        "jpg",
        "jpeg",
        "tiff",
        "tif",
        "bmp",
        "webp",
    }
)

SPREADSHEETS = frozenset({CSV, XLSX, XLS, ODS})
EMAILS = frozenset({EML, MSG})
# Office documents are often renamed or mislabelled, so these are retried by
# their file signature when the declared format yields nothing.
OFFICE_DOCUMENTS = frozenset({DOCX, MSWORD, PPTX, PPT, ODT, FLAT_ODF, RTF})


def _extension(filename: str | None) -> str | None:
    if filename is None:
        return None
    _, dot, extension = filename.rpartition(".")
    return extension.lower() if dot else None


def mime_from_extension(filename: str | None) -> str | None:
    extension = _extension(filename)
    return None if extension is None else _EXTENSIONS.get(extension)


def canonical_mime_type(mime_type: str, filename: str | None) -> str:
    """The MIME type that selects the extractor: parameters dropped, generic
    types resolved by the file extension, and aliases mapped to the type of
    the format they are read as."""
    declared = mime_type.split(";", 1)[0].strip().lower()
    by_extension = mime_from_extension(filename)
    if by_extension is not None and declared in _GENERIC:
        return by_extension
    # Mail clients often label an attached message text/plain; its raw MIME
    # source, base64 parts included, is not text to index.
    if by_extension == EML and declared == PLAIN_TEXT:
        return EML
    return _ALIASES.get(declared, declared)


def is_docling_candidate(canonical_mime: str, filename: str | None) -> bool:
    return canonical_mime in _DOCLING_TYPES or (
        canonical_mime == OCTET_STREAM and _extension(filename) in _DOCLING_EXTENSIONS
    )
