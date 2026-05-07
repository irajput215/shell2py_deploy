from fastapi import APIRouter, Depends, HTTPException
from typing import Any
from ...schemas.transpile import TranspileRequest, TranspileResponse, ASTNode
from ...services.transpiler.sharpie import Translator, tokenize, split_comment
from .auth import get_current_user
from ...models.user import User

router = APIRouter()

@router.post("/", response_model=TranspileResponse)
def transpile(request: TranspileRequest, current_user: User = Depends(get_current_user)) -> Any:
    try:
        # Generate Python Code
        translator = Translator()
        python_code = translator.translate_string(request.code)
        
        # Generate mock AST by tokenizing line by line
        ast_nodes = []
        lines = request.code.splitlines()
        for i, line in enumerate(lines):
            code_part, comment_part = split_comment(line)
            if not code_part.strip():
                continue
            
            tokens = tokenize(code_part.strip())
            
            # Convert TokenList into a simpler JSON-serializable list
            serializable_tokens = []
            for word in tokens:
                word_chunks = [{"text": chunk[0], "quote": chunk[1]} for chunk in word]
                serializable_tokens.append(word_chunks)
                
            ast_nodes.append(ASTNode(
                line=i + 1,
                raw=line,
                tokens=serializable_tokens
            ))
            
        return TranspileResponse(python=python_code, ast=ast_nodes)
    except Exception as e:
        return TranspileResponse(python="", ast=[], error=str(e))
