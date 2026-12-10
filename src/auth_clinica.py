import os
from typing import Optional

import jwt
from fastapi import HTTPException, status

JWT_SECRET_KEY = os.getenv("JWT_SECRET_KEY", "changeme-super-secret")
JWT_ALGORITHM = os.getenv("JWT_ALGORITHM", "HS256")


def validar_token_clinica(token: Optional[str]) -> dict:
    token_limpo = (token or "").strip()
    if token_limpo.lower().startswith("bearer "):
        token_limpo = token_limpo[7:].strip()

    if not token_limpo:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token da clínica ausente. Faça login novamente.",
        )

    try:
        payload = jwt.decode(
            token_limpo,
            JWT_SECRET_KEY,
            algorithms=[JWT_ALGORITHM],
        )
    except jwt.ExpiredSignatureError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token da clínica expirado. Faça login novamente.",
        )
    except jwt.InvalidTokenError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token da clínica inválido.",
        )

    if not isinstance(payload, dict):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Payload de token inválido.",
        )
    return payload


def resolver_paciente_id_validado(
    payload: dict, paciente_id_body: Optional[str]
) -> Optional[str]:
    claim_id = (
        payload.get("sub")
        or payload.get("paciente_id")
        or payload.get("user_id")
        or payload.get("id")
    )
    id_token = str(claim_id).strip() if claim_id is not None else ""
    id_body = str(paciente_id_body).strip() if paciente_id_body else ""

    if id_token and id_body and id_token != id_body:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="paciente_id informado não corresponde ao usuário autenticado.",
        )

    return id_token or id_body or None
