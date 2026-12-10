from typing import Optional
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from src.agente import (
    criar_agente_orienta_saude,
    enviar_mensagem_agente,
    responder_confirmacao_humana,
)
from src.auth_clinica import resolver_paciente_id_validado, validar_token_clinica
from src.tools_clinica import token_sessao_atual

app = FastAPI(
    title="API Agente OrientaSaúde",
    description="Agente autônomo de triagem clínica e agendamentos integrado à Clínica Web 3.",
    version="2.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

agente_global = criar_agente_orienta_saude()


class ChatRequest(BaseModel):
    thread_id: str
    mensagem: str
    token_clinica: Optional[str] = None
    paciente_id: Optional[str] = None
    paciente_nome: Optional[str] = None
    paciente_email: Optional[str] = None


class ConfirmacaoRequest(BaseModel):
    thread_id: str
    aprovado: bool
    motivo_rejeicao: Optional[str] = ""
    token_clinica: Optional[str] = None


@app.get("/health")
def health_check():
    return {"status": "online", "agente": "OrientaSaúde"}


@app.post("/chat")
def conversar_com_agente(req: ChatRequest):
    payload_jwt = validar_token_clinica(req.token_clinica)
    paciente_id_efetivo = resolver_paciente_id_validado(payload_jwt, req.paciente_id)

    token_ctx = token_sessao_atual.set((req.token_clinica or "").strip())
    try:
        contexto_sessao = []
        if paciente_id_efetivo:
            contexto_sessao.append(f"paciente_id={paciente_id_efetivo}")
        if req.paciente_nome:
            contexto_sessao.append(f"nome={req.paciente_nome}")
        if req.paciente_email:
            contexto_sessao.append(f"email={req.paciente_email}")

        mensagem_enriquecida = req.mensagem
        if contexto_sessao:
            mensagem_enriquecida = (
                f"[Dados da sessão do paciente logado: {', '.join(contexto_sessao)}]\n"
                f"Mensagem do paciente: {req.mensagem}"
            )

        resultado = enviar_mensagem_agente(
            agente=agente_global,
            thread_id=req.thread_id,
            texto_usuario=mensagem_enriquecida,
        )
        return resultado
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Erro ao processar mensagem no agente: {e}")
    finally:
        token_sessao_atual.reset(token_ctx)


@app.post("/chat/confirmar")
def confirmar_acao_agente(req: ConfirmacaoRequest):
    validar_token_clinica(req.token_clinica)

    token_ctx = token_sessao_atual.set((req.token_clinica or "").strip())
    try:
        resultado = responder_confirmacao_humana(
            agente=agente_global,
            thread_id=req.thread_id,
            aprovado=req.aprovado,
            motivo_rejeicao=req.motivo_rejeicao or "",
        )
        return resultado
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Erro ao retomar agente após confirmação: {e}")
    finally:
        token_sessao_atual.reset(token_ctx)
