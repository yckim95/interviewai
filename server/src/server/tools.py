from typing import List
from langchain_core.tools import BaseTool, Tool

def add(a: float, b: float) -> float:
    """두 숫자를 더합니다."""
    return a + b

def get_tools() -> List[BaseTool]:
    """면접에 사용할 도구들을 반환합니다."""
    tools = [
        Tool(
            name="add",
            func=add,
            description="두 숫자를 더하는 함수입니다."
        )
    ]
    return tools
