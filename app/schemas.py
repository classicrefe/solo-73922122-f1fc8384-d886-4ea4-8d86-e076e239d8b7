"""请求/响应模型与录入校验。"""

from __future__ import annotations

from pydantic import BaseModel, Field, field_validator, model_validator

MAX_CAPACITY = 30000
MIN_COLORS = 2
MAX_COLORS = 4
MAX_PACKAGE_KINDS = 6


class PackageInput(BaseModel):
    net_weight: int = Field(..., gt=0, description="单包净重（整克）")
    remaining: int = Field(..., ge=0, description="余包数")


class ColorInput(BaseModel):
    name: str = Field(..., min_length=1, max_length=32, description="颜色名")
    ratio: int = Field(..., gt=0, description="正整数配比")
    weight: int = Field(..., ge=0, description="杯中现有重量（整克）")
    packages: list[PackageInput] = Field(..., min_length=1, max_length=MAX_PACKAGE_KINDS)

    @field_validator("name")
    @classmethod
    def _name_stripped(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("颜色名不能为空")
        return value


class CupCreate(BaseModel):
    capacity: int = Field(..., gt=0, le=MAX_CAPACITY, description="杯容量，上限 30000 克")
    colors: list[ColorInput] = Field(..., min_length=MIN_COLORS, max_length=MAX_COLORS)

    @model_validator(mode="after")
    def _validate_colors(self):
        names = [c.name for c in self.colors]
        if len(set(names)) != len(names):
            raise ValueError("颜色名不能重复")
        for color in self.colors:
            nets = [p.net_weight for p in color.packages]
            if len(set(nets)) != len(nets):
                raise ValueError(f"颜色 {color.name} 存在重复的包装净重")
        return self


class PourLine(BaseModel):
    color: str = Field(..., min_length=1, description="颜色名")
    net_weight: int = Field(..., gt=0, description="倒入的包装净重")
    packages: int = Field(..., ge=0, description="实际倒入的整包数")


class PourCreate(BaseModel):
    report_no: str = Field(..., min_length=1, max_length=64)
    lines: list[PourLine] = Field(..., min_length=1)

    @field_validator("report_no")
    @classmethod
    def _report_no_stripped(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("回报号不能为空")
        return value

    @model_validator(mode="after")
    def _validate_lines(self):
        seen: set[tuple[str, int]] = set()
        for line in self.lines:
            key = (line.color, line.net_weight)
            if key in seen:
                raise ValueError(f"重复行：颜色 {line.color} 净重 {line.net_weight}")
            seen.add(key)
        if all(line.packages == 0 for line in self.lines):
            raise ValueError("至少要有一色实际倒入整包")
        return self


class SampleCreate(BaseModel):
    """取样登记：从搅匀的墨里舀出试印小样，按整克数入账。"""

    sample_no: str = Field(..., min_length=1, max_length=64, description="取样单号")
    grams: int = Field(..., gt=0, description="舀出的整克数，须大于零并小于杯中总重")

    @field_validator("sample_no")
    @classmethod
    def _sample_no_stripped(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("取样单号不能为空")
        return value
