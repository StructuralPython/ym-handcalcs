"""
The `_hc` block's value, as a model ymprint (0.19 and later) validates documents
against and describes in its editor schema and `_help: _hc`.

Imports ymprint, so it is loaded only by ymprint's own use of the block.
"""
from __future__ import annotations

from typing import Annotated, ClassVar, Literal, Optional

from pydantic import ConfigDict, Field, field_validator, model_validator
from ymprint.blocks.models import BlockModel
from ymprint.blocks.templating import Verbatim

from .renderer import FRACTIONS, HEADING_MODES


class HcParams(BlockModel):
    """Runs Python and typesets it as handcalcs calculations."""

    # The source, or a .py file: one or the other. As an `if`, so a mistake reads
    # "'source' is a required property" rather than "not valid under any".
    model_config = ConfigDict(json_schema_extra={
        "if": {"required": ["path"]},
        "then": {"not": {"required": ["source"]}, "errorMessage": "Give either source or path, not both."},
        "else": {"required": ["source"]},
    })
    bare: ClassVar[str] = "source"

    # Verbatim: Python, where `{{` means something else.
    source: Optional[Annotated[str, Verbatim()]] = Field(
        None, description="The Python (or give the value as the source itself)."
    )
    path: Optional[str] = Field(
        None, description="Read the source from a .py file: a _data name or an absolute path."
    )
    namespace: Optional[str] = Field(None, description="Put the results under this name.")
    theme_color: Optional[str] = Field(None, description="A dark #RRGGBB the palette is derived from.")
    base_size: Optional[Annotated[float, Field(gt=0)]] = Field(
        None, description="Font size every calc style scales from. Default: body size."
    )
    headings: Optional[Literal[HEADING_MODES]] = Field(  # type: ignore[valid-type]
        None, description="How ## headings render: document, calc or flat. Default document."
    )
    fractions: Optional[Literal[FRACTIONS]] = Field(  # type: ignore[valid-type]
        None, description="Divisions as stacked fractions or inline (a / b). Default stacked."
    )

    @field_validator("namespace")
    @classmethod
    def _identifier(cls, value):
        if value is not None and not value.isidentifier():
            raise ValueError("must be a Python identifier")
        return value

    @field_validator("path")
    @classmethod
    def _path(cls, value):
        if value is not None and not value.strip():
            raise ValueError("must be a data source name or an absolute path")
        return value

    @model_validator(mode="after")
    def _one_source(self):
        if (self.source is None) == (self.path is None):
            raise ValueError("give either 'source' or 'path'" + (", not both" if self.source is not None else ""))
        return self
