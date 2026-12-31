"""What one read turns into, before it is stored."""

from dataclasses import dataclass, field

from .tables import Frame


@dataclass
class TextPart:
    text: str
    name: str | None = None
    pages: list[tuple[int, str]] = field(default_factory=list)  # (page number, text), for paged files


@dataclass
class Note:
    """Something that is there but cannot be read: an image, a file we have no reader for."""

    message: str


@dataclass
class Failure:
    error_type: str
    message: str


Part = Frame | TextPart | Note | Failure
