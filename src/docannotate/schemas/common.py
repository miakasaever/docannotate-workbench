"""Versioned JSON contracts. Coordinates refer to preprocessed page pixels."""
from pathlib import PurePosixPath, PureWindowsPath
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, AfterValidator, model_validator


def portable_ref(value: str) -> str:
    path = PurePosixPath(value)
    if (not value.strip() or value == "." or path.is_absolute()
            or PureWindowsPath(value).drive or ".." in path.parts or "\\" in value):
        raise ValueError("expected a portable relative artifact reference")
    return value


Reference = Annotated[str, Field(strict=True), AfterValidator(portable_ref)]
Identifier = Annotated[str, Field(strict=True, min_length=1, pattern=r"\S")]
Index = Annotated[int, Field(strict=True, ge=0)]
PositiveInt = Annotated[int, Field(strict=True, gt=0)]
Confidence = Annotated[float, Field(ge=0, le=1)]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class Versioned(Contract):
    schema_version: Literal["1.0"] = "1.0"


class BoundingBox(Contract):
    x1: float = Field(ge=0)
    y1: float = Field(ge=0)
    x2: float = Field(gt=0)
    y2: float = Field(gt=0)

    @model_validator(mode="after")
    def ordered(self):
        if self.x2 <= self.x1 or self.y2 <= self.y1:
            raise ValueError("bounding box must have positive area")
        return self


class PageInput(Versioned):
    page_id: Identifier
    source_image: Reference
    image: Reference
    width: PositiveInt
    height: PositiveInt
    source_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    preprocessing: tuple[str, ...] = ()


def unique(values, label: str) -> None:
    if len(values) != len(set(values)):
        raise ValueError(f"duplicate {label}")
