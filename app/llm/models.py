from typing import Literal

from langchain_openai import ChatOpenAI

from app.config import get_settings

Role = Literal["cheap", "fallback", "flagship"]


def model_name(role: Role) -> str:
    s = get_settings()
    return {"cheap": s.model_cheap, "fallback": s.model_fallback, "flagship": s.model_flagship}[
        role
    ]


def get_model(role: Role = "cheap", **kwargs) -> ChatOpenAI:
    s = get_settings()
    return ChatOpenAI(model=model_name(role), api_key=s.openai_api_key or None, **kwargs)
