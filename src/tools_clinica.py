import os
import smtplib
from contextvars import ContextVar
from email.message import EmailMessage
from typing import Literal, Optional
import requests
from langchain_core.tools import tool
from pydantic import BaseModel, Field
from src.rag_engine import buscar_contexto, traduzir_queixa_para_termos_clinicos

CLINICA_API_URL = os.getenv("CLINICA_API_URL", "http://localhost:8000").rstrip("/")
token_sessao_atual: ContextVar[str] = ContextVar("token_sessao_atual", default="")

def _headers_clinica() -> dict:
    headers = {"Content-Type": "application/json"}
    token = token_sessao_atual.get() or os.getenv("CLINICA_API_TOKEN", "")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers

class ProtocoloSUSInput(BaseModel):
    queixa_clinica: str = Field(description="Relato dos sintomas do paciente para buscar nos protocolos do SUS.")

@tool(args_schema=ProtocoloSUSInput)
def consultar_protocolos_sus(queixa_clinica: str) -> str:
    """Consulta os protocolos clínicos oficiais do SUS (ChromaDB) para avaliar sinais de alarme ou especialidade."""
    try:
        analise = traduzir_queixa_para_termos_clinicos(queixa_clinica)
        query_otimizada = analise.get("query_busca", queixa_clinica)
        chunks = buscar_contexto(query_otimizada, n_resultados=4)
        if not chunks:
            return "Nenhum protocolo específico encontrado na base do SUS."
        return "\n\n---\n\n".join(
            f"[DOCUMENTO: {c['fonte']} | PÁGINA: {c['pagina']}]\n{c['texto']}" for c in chunks
        )
    except Exception as e:
        return f"Erro ao consultar protocolos do SUS: {e}"

class EmergenciaInput(BaseModel):
    localizacao: str = Field(description="Bairro ou cidade do paciente (ex: 'Paulista', 'Olinda', 'Recife').")

@tool(args_schema=EmergenciaInput)
def buscar_emergencias_proximas(localizacao: str) -> str:
    """Busca unidades de pronto atendimento (UPA 24h) e emergências próximas ao paciente."""
    unidades = {
        "paulista": "UPA Paulista (Janga - 24h) | Hospital Miguel Arraes (BR-101 Norte)",
        "janga": "UPA Paulista (Av. Dr. Cláudio José Gueiros Leite, Janga - 24h)",
        "olinda": "UPA Olinda (Tabajara - 24h) | Hospital Tricentenário",
        "recife": "UPA Torrões / UPA Caxangá / Hospital da Restauração",
    }
    chave = localizacao.strip().lower()
    for regiao, info in unidades.items():
        if regiao in chave or chave in regiao:
            return f"Unidades de emergência próximas a {localizacao}: {info}. Em risco grave, ligue SAMU (192)."
    return f"Procure a UPA 24h mais próxima de {localizacao} ou ligue imediatamente para o SAMU (192)."

@tool
def consultar_meu_perfil_clinica() -> str:
    """Consulta os dados cadastrais (UUID, nome, e-mail) do usuário autenticado (GET /auth/me)."""
    try:
        resp = requests.get(f"{CLINICA_API_URL}/auth/me", headers=_headers_clinica(), timeout=5)
        resp.raise_for_status()
        return f"Dados do usuário autenticado: {resp.json()}"
    except Exception as e:
        return f"Erro ao consultar perfil (GET /auth/me): {e}"

class ProfissionaisDisponibilidadeInput(BaseModel):
    especialidade: Optional[str] = Field(default=None, description="Especialidade desejada.")
    data: Optional[str] = Field(default=None, description="Data no formato YYYY-MM-DD (opcional).")

@tool(args_schema=ProfissionaisDisponibilidadeInput)
def consultar_profissionais_e_horarios(especialidade: Optional[str] = None, data: Optional[str] = None) -> str:
    """Consulta profissionais (GET /profissionais) e horários livres (/disponibilidades/busca)."""
    try:
        p_prof = {"especialidade": especialidade} if especialidade else {}
        r_prof = requests.get(f"{CLINICA_API_URL}/profissionais", params=p_prof, headers=_headers_clinica(), timeout=5)
        r_prof.raise_for_status()
        p_disp = {k: v for k, v in [("especialidade", especialidade), ("data", data)] if v}
        r_disp = requests.get(f"{CLINICA_API_URL}/disponibilidades/busca", params=p_disp, headers=_headers_clinica(), timeout=5)
        disp = r_disp.json() if r_disp.ok else "Grade indisponível."
        return f"Profissionais: {r_prof.json()}\nDisponibilidades: {disp}"
    except Exception as e:
        return f"Erro ao consultar profissionais/horários: {e}"

class AgendarConsultaInput(BaseModel):
    paciente_id: str = Field(description="UUID do paciente.")
    profissional_id: str = Field(description="UUID do profissional.")
    data_hora: str = Field(description="Data e hora ISO (ex: '2026-12-10T14:00:00').")
    duracao_minutos: int = Field(default=30, description="Duração em minutos.")
    email_contato: str = Field(description="E-mail do paciente.")
    especialidade: str = Field(description="Especialidade agendada.")
    motivo_triagem: str = Field(description="Resumo da queixa na triagem.")

@tool(args_schema=AgendarConsultaInput)
def agendar_consulta(paciente_id: str, profissional_id: str, data_hora: str, email_contato: str, especialidade: str, motivo_triagem: str, duracao_minutos: int = 30) -> str:
    """Cria agendamento (POST /agendamentos) e envia e-mail de confirmação."""
    try:
        payload = {"paciente_id": paciente_id, "profissional_id": profissional_id, "data_hora": data_hora, "duracao_minutos": duracao_minutos, "email_contato": email_contato, "observacoes": motivo_triagem}
        resp = requests.post(f"{CLINICA_API_URL}/agendamentos", json=payload, headers=_headers_clinica(), timeout=5)
        resp.raise_for_status()
        ag_id = resp.json().get("id", "registrado")
        email_st = _enviar_email_smtp(email_contato, f"Confirmação (#{ag_id}) - {especialidade}", f"Consulta de {especialidade} confirmada para {data_hora}.\nResumo: {motivo_triagem}")
        return f"Agendamento {ag_id} criado para {data_hora}. E-mail: {email_st}"
    except Exception as e:
        return f"Erro ao agendar: {e}"

class GerenciarConsultaInput(BaseModel):
    agendamento_id: str = Field(description="UUID ou ID do agendamento.")
    acao: Literal["remarcar", "cancelar"] = Field(description="'remarcar' ou 'cancelar'.")
    email_contato: str = Field(description="E-mail do paciente.")
    nova_data_hora: Optional[str] = Field(default=None, description="Nova data/hora ISO se remarcar.")

@tool(args_schema=GerenciarConsultaInput)
def remarcar_ou_cancelar_consulta(agendamento_id: str, acao: Literal["remarcar", "cancelar"], email_contato: str, nova_data_hora: Optional[str] = None) -> str:
    """Remarca (PATCH /agendamentos/{id}/remarcar) ou cancela consulta e notifica por e-mail."""
    try:
        if acao == "remarcar":
            if not nova_data_hora:
                return "Erro: informe nova_data_hora."
            resp = requests.patch(f"{CLINICA_API_URL}/agendamentos/{agendamento_id}/remarcar", json={"data_hora": nova_data_hora}, headers=_headers_clinica(), timeout=5)
            resp.raise_for_status()
            msg = f"Agendamento {agendamento_id} remarcado para {nova_data_hora}."
        else:
            resp = requests.patch(f"{CLINICA_API_URL}/agendamentos/{agendamento_id}/cancelar", headers=_headers_clinica(), timeout=5)
            if resp.status_code in (404, 405):
                resp = requests.delete(f"{CLINICA_API_URL}/agendamentos/{agendamento_id}", headers=_headers_clinica(), timeout=5)
            resp.raise_for_status()
            msg = f"Agendamento {agendamento_id} cancelado."
        email_st = _enviar_email_smtp(email_contato, f"Atualização (#{agendamento_id})", msg)
        return f"{msg} E-mail: {email_st}"
    except Exception as e:
        return f"Erro ao {acao}: {e}"

class LembreteEmailInput(BaseModel):
    email_contato: str = Field(description="E-mail do paciente.")
    agendamento_id: str = Field(description="ID/UUID do agendamento.")
    especialidade: str = Field(description="Especialidade.")
    data_hora: str = Field(description="Data e hora.")

@tool(args_schema=LembreteEmailInput)
def enviar_lembrete_consulta(email_contato: str, agendamento_id: str, especialidade: str, data_hora: str) -> str:
    """Envia e-mail de lembrete de consulta agendada."""
    st = _enviar_email_smtp(email_contato, f"Lembrete (#{agendamento_id}) - {especialidade}", f"Lembrete: consulta de {especialidade} em {data_hora}.")
    return f"Lembrete {agendamento_id}: {st}"

def _enviar_email_smtp(destinatario: str, assunto: str, corpo: str) -> str:
    rem, senha = os.getenv("SMTP_EMAIL"), os.getenv("SMTP_PASSWORD")
    if not rem or not senha:
        return "Simulado (SMTP não configurado no .env)"
    try:
        msg = EmailMessage()
        msg["Subject"], msg["From"], msg["To"] = assunto, rem, destinatario
        msg.set_content(corpo)
        with smtplib.SMTP_SSL("smtp.gmail.com", 465) as smtp:
            smtp.login(rem, senha)
            smtp.send_message(msg)
        return "Enviado com sucesso"
    except Exception as e:
        return f"Falha SMTP: {e}"
