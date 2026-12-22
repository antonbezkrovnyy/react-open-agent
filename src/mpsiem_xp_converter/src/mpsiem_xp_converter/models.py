from __future__ import annotations

from enum import Enum
from typing import Any, List, Optional

from pydantic.v1 import BaseModel, Field, validator


def _coerce_none_to_empty_str(value: object) -> str:
    return "" if value is None else value


class CoercedIdNameModel(BaseModel):
    @validator("id", "name", pre=True, check_fields=False)
    def coerce_null_id_and_name_to_empty_str(cls, value: object) -> str:
        return _coerce_none_to_empty_str(value)


class ConversionStatus(str, Enum):
    SUCCESS = "success"
    FAILURE = "failure"


class NormRuleInput(CoercedIdNameModel):
    id: str = ""
    name: str = ""
    formula: Optional[str] = None


class NormRulesInput(BaseModel):
    rules: List[NormRuleInput] = Field(default_factory=list)


class NormRuleOutput(BaseModel):
    id: str = ""
    name: str = ""
    status: ConversionStatus
    error_message: Optional[str] = None

class NormRulesData(BaseModel):
    appendix: Optional[str] = None
    rules: List[Any] = Field(default_factory=list)
    results: List[NormRuleOutput] = Field(default_factory=list)

    def get_result(self, id: str, name: str) -> NormRuleOutput | None:
        return next((result for result in self.results if result.id == id and result.name == name), None)

class NormRulesOutput(BaseModel):
    results: List[NormRuleOutput] = Field(default_factory=list)

    def get_result(self, id: str, name: str) -> NormRuleOutput | None:
        return next((result for result in self.results if result.id == id and result.name == name), None)

class MacroArgumentInput(BaseModel):
    index: int = 0
    name: str = ""
    type: Optional[str] = None
    default_value: Optional[str] = None


class MacroInput(CoercedIdNameModel):
    id: str = ""
    name: str = ""
    formula: str = ""
    arguments: List[MacroArgumentInput] = Field(default_factory=list)

    def get_formula_content(self) -> Optional[str]:
        if self.formula is None or len(self.formula) == 0:
            return None
        index_open = self.formula.find("{")
        index_close = self.formula.rfind("}")
        if index_open < 0 or index_close < 0:
            return self.formula
        return self.formula[index_open + 1:index_close].strip()


class TableInput(CoercedIdNameModel):
    id: str = ""
    name: str = ""
    rows: List[Any] = Field(default_factory=list)
    fill_type: str = ""
    regex_columns: List[str] = Field(default_factory=list)


class CorrRuleInput(CoercedIdNameModel):
    id: str = ""
    name: str = ""
    formula: Optional[str] = None

class CorrRulesInput(BaseModel):
    macros: List[MacroInput] = Field(default_factory=list)
    tables: List[TableInput] = Field(default_factory=list)
    rules: List[CorrRuleInput] = Field(default_factory=list)

class CorrRuleFilterOutput(BaseModel):
    id: str = ""
    name: str = ""
    status: ConversionStatus
    error_message: Optional[str] = None

class CorrRuleOutput(BaseModel):
    id: str = ""
    name: str = ""
    status: ConversionStatus
    error_message: Optional[str] = None
    filters: List[CorrRuleFilterOutput] = Field(default_factory=list)

class CorrRulesData(BaseModel):
    rule_groups: Any = None
    tables: List[TableInput] = Field(default_factory=list)
    results: List[CorrRuleOutput] = Field(default_factory=list)

    def get_result(self, id: str, name: str) -> CorrRuleOutput | None:
        return next((result for result in self.results if result.id == id and result.name == name), None)

class CorrRulesOutput(BaseModel):
    results: List[CorrRuleOutput] = Field(default_factory=list)

    def get_result(self, id: str, name: str) -> CorrRuleOutput | None:
        return next((result for result in self.results if result.id == id and result.name == name), None)
