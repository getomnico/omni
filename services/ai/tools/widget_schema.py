"""The render_widget element spec.

The web app parses the same shape in web/src/lib/widgets/schema.ts; keep the
two in step.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated, Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, model_validator

FIELD_ID_PATTERN = r"^[a-z][a-z0-9_]{0,63}$"

ShortText = Annotated[str, Field(min_length=1, max_length=200)]
Cell = str | int | float | bool | None


class _Spec(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TextElement(_Spec):
    type: Literal["text"]
    markdown: Annotated[str, Field(min_length=1, max_length=4000)]


class Metric(_Spec):
    label: ShortText
    value: Annotated[str, Field(min_length=1, max_length=40)]
    delta: Annotated[str, Field(min_length=1, max_length=40)] | None = None
    sentiment: Literal["positive", "negative", "neutral"] | None = None
    caption: ShortText | None = None


class MetricsElement(_Spec):
    type: Literal["metrics"]
    items: Annotated[list[Metric], Field(min_length=1, max_length=8)]


class ChartSeries(_Spec):
    key: ShortText
    label: ShortText | None = None


class ChartElement(_Spec):
    type: Literal["chart"]
    kind: Literal["bar", "line", "area", "pie"]
    title: ShortText | None = None
    x_key: ShortText
    series: Annotated[list[ChartSeries], Field(min_length=1, max_length=6)]
    data: Annotated[list[dict[str, Cell]], Field(min_length=1, max_length=500)]
    stacked: bool = False
    value_prefix: Annotated[str, Field(max_length=8)] | None = None
    value_suffix: Annotated[str, Field(max_length=12)] | None = None

    @model_validator(mode="after")
    def _check_data(self) -> ChartElement:
        if self.kind == "pie" and len(self.series) != 1:
            raise ValueError("a pie chart takes exactly one series")
        keys = [series.key for series in self.series]
        if len(set(keys)) != len(keys):
            raise ValueError("series keys must be unique")
        for index, row in enumerate(self.data):
            x = row.get(self.x_key)
            if not isinstance(x, (str, int, float)) or isinstance(x, bool):
                raise ValueError(
                    f"data[{index}] needs a string or number at x_key '{self.x_key}'"
                )
            for key in keys:
                value = row.get(key)
                if value is not None and (
                    isinstance(value, bool) or not isinstance(value, (int, float))
                ):
                    raise ValueError(f"data[{index}].{key} must be a number or null")
        return self


class TableColumn(_Spec):
    key: ShortText
    label: ShortText
    align: Literal["left", "right"] | None = None


class TableElement(_Spec):
    type: Literal["table"]
    title: ShortText | None = None
    columns: Annotated[list[TableColumn], Field(min_length=1, max_length=12)]
    rows: Annotated[list[dict[str, Cell]], Field(max_length=1000)]
    page_size: Annotated[int, Field(ge=5, le=50)] = 10

    @model_validator(mode="after")
    def _check_columns(self) -> TableElement:
        keys = [column.key for column in self.columns]
        if len(set(keys)) != len(keys):
            raise ValueError("column keys must be unique")
        return self


class ProgressElement(_Spec):
    type: Literal["progress"]
    label: ShortText
    value: float
    max: Annotated[float, Field(gt=0)] = 100
    caption: ShortText | None = None

    @model_validator(mode="after")
    def _check_range(self) -> ProgressElement:
        if not 0 <= self.value <= self.max:
            raise ValueError("value must be between 0 and max")
        return self


def _check_link(url: str) -> str:
    if url.startswith("/") and not url.startswith("//"):
        return url
    if urlparse(url).scheme not in ("http", "https"):
        raise ValueError("url must be an http(s) URL or a path starting with /")
    return url


class FileCard(_Spec):
    title: ShortText
    url: Annotated[str, Field(min_length=1, max_length=2000)] | None = None
    source: ShortText | None = None
    subtitle: ShortText | None = None

    @model_validator(mode="after")
    def _check_url(self) -> FileCard:
        if self.url is not None:
            _check_link(self.url)
        return self


class FilesElement(_Spec):
    type: Literal["files"]
    items: Annotated[list[FileCard], Field(min_length=1, max_length=20)]


class PromptButton(_Spec):
    label: Annotated[str, Field(min_length=1, max_length=80)]
    prompt: Annotated[str, Field(min_length=1, max_length=2000)]


class ButtonsElement(_Spec):
    type: Literal["buttons"]
    items: Annotated[list[PromptButton], Field(min_length=1, max_length=6)]


SectionChild = Annotated[
    TextElement
    | MetricsElement
    | ChartElement
    | TableElement
    | ProgressElement
    | FilesElement
    | ButtonsElement,
    Field(discriminator="type"),
]


class SectionElement(_Spec):
    type: Literal["section"]
    title: ShortText
    open: bool = False
    elements: Annotated[list[SectionChild], Field(min_length=1, max_length=20)]


class Option(_Spec):
    value: Annotated[str, Field(min_length=1, max_length=200)]
    label: ShortText


class _Field(_Spec):
    id: Annotated[str, Field(pattern=FIELD_ID_PATTERN)]
    label: ShortText
    description: Annotated[str, Field(min_length=1, max_length=500)] | None = None
    required: bool = False


def _check_options(options: list[Option], defaults: list[str]) -> None:
    values = [option.value for option in options]
    if len(set(values)) != len(values):
        raise ValueError("option values must be unique")
    for value in defaults:
        if value not in values:
            raise ValueError(f"default '{value}' is not one of the option values")


class TextField(_Field):
    type: Literal["text"]
    placeholder: ShortText | None = None
    default: Annotated[str, Field(max_length=4000)] | None = None
    multiline: bool = False


class SelectField(_Field):
    type: Literal["select"]
    options: Annotated[list[Option], Field(min_length=1, max_length=100)]
    default: str | None = None

    @model_validator(mode="after")
    def _check(self) -> SelectField:
        _check_options(self.options, [self.default] if self.default is not None else [])
        return self


class RadioField(_Field):
    type: Literal["radio"]
    options: Annotated[list[Option], Field(min_length=2, max_length=10)]
    default: str | None = None

    @model_validator(mode="after")
    def _check(self) -> RadioField:
        _check_options(self.options, [self.default] if self.default is not None else [])
        return self


class SegmentedField(_Field):
    type: Literal["segmented"]
    options: Annotated[list[Option], Field(min_length=2, max_length=6)]
    default: str | None = None

    @model_validator(mode="after")
    def _check(self) -> SegmentedField:
        _check_options(self.options, [self.default] if self.default is not None else [])
        return self


class CheckboxesField(_Field):
    type: Literal["checkboxes"]
    options: Annotated[list[Option], Field(min_length=1, max_length=20)]
    default: list[str] = []

    @model_validator(mode="after")
    def _check(self) -> CheckboxesField:
        _check_options(self.options, self.default)
        return self


class CheckboxField(_Field):
    type: Literal["checkbox"]
    default: bool = False


class SwitchField(_Field):
    type: Literal["switch"]
    default: bool = False


class SliderField(_Field):
    type: Literal["slider"]
    min: float
    max: float
    step: Annotated[float, Field(gt=0)] = 1
    default: float | None = None
    value_suffix: Annotated[str, Field(max_length=12)] | None = None

    @model_validator(mode="after")
    def _check(self) -> SliderField:
        if self.min >= self.max:
            raise ValueError("min must be less than max")
        if self.default is not None and not self.min <= self.default <= self.max:
            raise ValueError("default must be between min and max")
        return self


class DateField(_Field):
    type: Literal["date"]
    default: date | None = None
    min: date | None = None
    max: date | None = None

    @model_validator(mode="after")
    def _check(self) -> DateField:
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError("min must not be after max")
        return self


FormField = Annotated[
    TextField
    | SelectField
    | RadioField
    | SegmentedField
    | CheckboxesField
    | CheckboxField
    | SwitchField
    | SliderField
    | DateField,
    Field(discriminator="type"),
]


class FormElement(_Spec):
    type: Literal["form"]
    id: Annotated[str, Field(pattern=FIELD_ID_PATTERN)]
    title: ShortText | None = None
    description: Annotated[str, Field(min_length=1, max_length=500)] | None = None
    fields: Annotated[list[FormField], Field(min_length=1, max_length=20)]
    submit_label: Annotated[str, Field(min_length=1, max_length=40)] = "Submit"

    @model_validator(mode="after")
    def _check_ids(self) -> FormElement:
        ids = [field.id for field in self.fields]
        if len(set(ids)) != len(ids):
            raise ValueError("field ids must be unique within a form")
        return self


WidgetElement = Annotated[
    TextElement
    | MetricsElement
    | ChartElement
    | TableElement
    | ProgressElement
    | FilesElement
    | ButtonsElement
    | SectionElement
    | FormElement,
    Field(discriminator="type"),
]


class RenderWidgetInput(_Spec):
    title: ShortText | None = None
    elements: (
        Annotated[list[WidgetElement], Field(min_length=1, max_length=30)] | None
    ) = None
    component_path: Annotated[str, Field(min_length=1, max_length=256)] | None = None
    height: Annotated[int, Field(ge=160, le=800)] | None = None

    @model_validator(mode="after")
    def _check_mode(self) -> RenderWidgetInput:
        if (self.elements is None) == (self.component_path is None):
            raise ValueError("pass exactly one of elements or component_path")
        if self.elements is not None and self.height is not None:
            raise ValueError("height applies only to component_path widgets")
        if self.elements is not None:
            form_ids = [
                element.id
                for element in self.elements
                if isinstance(element, FormElement)
            ]
            if len(set(form_ids)) != len(form_ids):
                raise ValueError("form ids must be unique within a widget")
        return self

    def forms(self) -> list[FormElement]:
        return [
            element
            for element in self.elements or []
            if isinstance(element, FormElement)
        ]
