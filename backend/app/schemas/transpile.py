from pydantic import BaseModel
from typing import List, Any, Dict

class TranspileRequest(BaseModel):
    code: str

class ASTNode(BaseModel):
    line: int
    raw: str
    tokens: List[Any]

class TranspileResponse(BaseModel):
    python: str
    ast: List[ASTNode]
    error: str | None = None
