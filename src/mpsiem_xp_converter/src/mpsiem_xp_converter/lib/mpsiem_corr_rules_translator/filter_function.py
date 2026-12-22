from types import NoneType
from typing import List
from pydantic.v1 import BaseModel


class FilterFunctionArg(BaseModel):
    name: str
    default_value: int | str | bool | NoneType


class FilterFunction(BaseModel):
    name: str
    body: str
    args: List[FilterFunctionArg]
