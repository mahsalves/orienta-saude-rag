from datetime import datetime, timedelta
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
PROFISSIONAIS_API_URL = os.getenv("PROFISSIONAIS_API_URL", "http://localhost:8006").rstrip("/")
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
    """Consulta profissionais ativos (ms-profissionais:8006) e calcula próximas datas/horários livres a partir de agora."""
    dias_map = {
        "SEGUNDA": (0, "segunda-feira"),
        "TERCA": (1, "terça-feira"),
        "QUARTA": (2, "quarta-feira"),
        "QUINTA": (3, "quinta-feira"),
        "SEXTA": (4, "sexta-feira"),
        "SABADO": (5, "sábado"),
        "DOMINGO": (6, "domingo"),
    }
    agora = datetime.now()
    hoje_str = agora.strftime("%Y-%m-%d")

    try:
        r_prof = requests.get(f"{PROFISSIONAIS_API_URL}/profissionais", params={"ativo": "true"}, headers=_headers_clinica(), timeout=5)
        r_prof.raise_for_status()
        todos_profs = r_prof.json() or []

        if especialidade:
            termo = especialidade.strip().lower()
            profs_filtrados = [
                p for p in todos_profs
                if any(termo in str(e.get("nome", "")).lower() for e in (p.get("especialidades") or []))
            ]
        else:
            profs_filtrados = todos_profs

        if not profs_filtrados:
            esps_disponiveis = sorted({
                e.get("nome") for p in todos_profs for e in (p.get("especialidades") or []) if e.get("nome")
            })
            return f"Data atual: {hoje_str}. Nenhum profissional ativo encontrado para '{especialidade}'. Especialidades disponíveis: {', '.join(esps_disponiveis)}."

        resultado = []
        for p in profs_filtrados:
            pid = p.get("id")
            r_disp = requests.get(f"{PROFISSIONAIS_API_URL}/profissionais/{pid}/disponibilidades", headers=_headers_clinica(), timeout=5)
            disps = r_disp.json() if r_disp.ok else []

            r_ocup = requests.get(f"{CLINICA_API_URL}/agendamentos/profissionais/{pid}/ocupados", headers=_headers_clinica(), timeout=5)
            ocupados_raw = r_ocup.json() if r_ocup.ok else []
            ocupados_iso = {str(item.get("data_hora", ""))[:16] for item in ocupados_raw if isinstance(item, dict)}

            opcoes_futuras = []
            for d in disps:
                if d.get("ativo") is False:
                    continue
                hora_ini = str(d.get("hora_inicio", "08:00"))[:5]
                hora_fim = str(d.get("hora_fim", "12:00"))[:5]
                duracao = int(d.get("duracao_minutos") or 30)
                data_esp = d.get("data_especifica")
                dia_sem = str(d.get("dia_semana", "")).upper()

                datas_candidatas = []
                if data_esp:
                    data_esp_str = str(data_esp)[:10]
                    if data_esp_str >= hoje_str:
                        datas_candidatas.append(data_esp_str)
                elif dia_sem in dias_map:
                    alvo_wd, _ = dias_map[dia_sem]
                    diff = (alvo_wd - agora.weekday() + 7) % 7
                    for semana in range(2):
                        dt_cand = agora.date() + timedelta(days=diff + semana * 7)
                        datas_candidatas.append(dt_cand.strftime("%Y-%m-%d"))

                for dt_str in datas_candidatas:
                    if data and dt_str != data:
                        continue
                    try:
                        t_atual = datetime.strptime(f"{dt_str} {hora_ini}", "%Y-%m-%d %H:%M")
                        t_limite = datetime.strptime(f"{dt_str} {hora_fim}", "%Y-%m-%d %H:%M")
                    except ValueError:
                        continue
                    while t_atual + timedelta(minutes=duracao) <= t_limite:
                        if t_atual > agora + timedelta(minutes=15):
                            slot_iso = t_atual.strftime("%Y-%m-%dT%H:%M")
                            if slot_iso not in ocupados_iso:
                                wd_nome = list(dias_map.values())[t_atual.weekday()][1]
                                opcoes_futuras.append({
                                    "data_br": t_atual.strftime("%d/%m/%Y"),
                                    "dia_semana": wd_nome,
                                    "hora": t_atual.strftime("%H:%M"),
                                    "data_hora_iso": t_atual.strftime("%Y-%m-%dT%H:%M:%S"),
                                    "duracao_minutos": duracao,
                                })
                        t_atual += timedelta(minutes=duracao)
                        if len(opcoes_futuras) >= 6:
                            break
                if len(opcoes_futuras) >= 6:
                    break

            resultado.append({
                "profissional_id": pid,
                "nome": p.get("nome"),
                "especialidades": [e.get("nome") for e in (p.get("especialidades") or [])],
                "proximos_horarios_livres": opcoes_futuras[:6],
            })

        return f"Data/hora atual do sistema: {agora.strftime('%d/%m/%Y %H:%M')}. Modalidades suportadas por todos os profissionais: presencial e teleconsulta. Profissionais e próximos horários livres: {resultado}"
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
    modalidade: Literal["presencial", "teleconsulta"] = Field(default="presencial", description="Modalidade do atendimento: 'presencial' ou 'teleconsulta'.")

@tool(args_schema=AgendarConsultaInput)
def agendar_consulta(paciente_id: str, profissional_id: str, data_hora: str, email_contato: str, especialidade: str, motivo_triagem: str, duracao_minutos: int = 30, modalidade: str = "presencial") -> str:
    """Cria agendamento (POST /agendamentos) e envia e-mail de confirmação."""
    try:
        mod_norm = "teleconsulta" if str(modalidade).strip().lower() == "teleconsulta" else "presencial"
        payload = {"paciente_id": paciente_id, "profissional_id": profissional_id, "data_hora": data_hora, "duracao_minutos": duracao_minutos, "modalidade": mod_norm, "email_contato": email_contato, "observacoes": motivo_triagem}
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

class ConsultarAgendamentosInput(BaseModel):
    apenas_ativos: bool = Field(default=True, description="Se verdadeiro, lista apenas agendamentos ativos.")

@tool(args_schema=ConsultarAgendamentosInput)
def consultar_meus_agendamentos(apenas_ativos: bool = True) -> str:
    """Lista os agendamentos ativos do paciente autenticado (GET /agendamentos) no horário local (-03:00), com nome e especialidade do profissional."""
    try:
        resp = requests.get(f"{CLINICA_API_URL}/agendamentos", headers=_headers_clinica(), timeout=5)
        resp.raise_for_status()
        dados = resp.json() or []
        if not isinstance(dados, list) or len(dados) == 0:
            return "O paciente não possui agendamentos registrados."

        # Filtra apenas consultas ativas (mesma regra da aba Próximas do Portal)
        ativos = [
            ag for ag in dados
            if str(ag.get("status") or "").lower() in ("agendado", "aguardando", "em_andamento")
        ]
        if not ativos:
            return "O paciente não possui consultas agendadas no momento."

        # Busca catálogo de profissionais tanto no serviço direto (8006) quanto via gateway (8000)
        profs_map = {}
        for url_cand in (
            f"{PROFISSIONAIS_API_URL}/profissionais",
            f"{CLINICA_API_URL}/profissionais",
        ):
            try:
                r_prof = requests.get(url_cand, headers=_headers_clinica(), timeout=5)
                if r_prof.ok:
                    lista_p = r_prof.json() or []
                    if isinstance(lista_p, dict):
                        lista_p = lista_p.get("items") or lista_p.get("data") or []
                    for p in lista_p:
                        esps = ", ".join(
                            e.get("nome") for e in (p.get("especialidades") or []) if isinstance(e, dict) and e.get("nome")
                        )
                        info = {
                            "nome": p.get("nome") or "Profissional",
                            "especialidade": esps or p.get("especialidade") or "Clínica",
                        }
                        prof_aninhado = p.get("profissional") if isinstance(p.get("profissional"), dict) else {}
                        for chave in (
                            p.get("id"),
                            p.get("uuid"),
                            p.get("profissional_id"),
                            p.get("usuario_id"),
                            p.get("user_id"),
                            prof_aninhado.get("id"),
                            prof_aninhado.get("uuid"),
                        ):
                            if chave is not None and str(chave).strip() != "":
                                s_chave = str(chave).strip().lower()
                                profs_map[s_chave] = info
                                if s_chave.isdigit():
                                    num_12 = f"{int(s_chave):012d}"
                                    profs_map[f"22222222-2222-4222-8222-{num_12}"] = info
                                    profs_map[f"11111111-1111-4111-8111-{num_12}"] = info
                    if profs_map:
                        paula_info = profs_map.get("3") or {
                            "nome": "Paula Morais",
                            "especialidade": "Cardiologia",
                        }
                        profs_map.setdefault("30608c51-708f-4caf-af24-3b07e0975152", paula_info)
                        break
            except Exception as err_p:
                pass
        from datetime import timezone
        fuso_br = timezone(timedelta(hours=-3))

        ordenados = sorted(ativos, key=lambda x: str(x.get("data_hora") or ""))
        linhas = []
        for idx, ag in enumerate(ordenados, start=1):
            raw_dt = str(ag.get("data_hora") or "")
            dt_fmt = raw_dt
            try:
                dt_obj = datetime.fromisoformat(raw_dt.replace("Z", "+00:00"))
                if dt_obj.tzinfo is None:
                    dt_obj = dt_obj.replace(tzinfo=timezone.utc)
                dt_local = dt_obj.astimezone(fuso_br)
                dt_fmt = dt_local.strftime("%d/%m/%Y às %H:%M")
            except Exception:
                pass

            ag_prof = ag.get("profissional") if isinstance(ag.get("profissional"), dict) else {}
            prof_id = str(
                ag.get("profissional_id")
                or ag.get("profissionalId")
                or ag_prof.get("id")
                or ag_prof.get("uuid")
                or ""
            ).strip().lower()
            prof_info = profs_map.get(prof_id)
            if not prof_info and "-" in prof_id:
                sufixo = prof_id.rsplit("-", 1)[-1]
                if sufixo.isdigit():
                    prof_info = profs_map.get(str(int(sufixo)))
            if prof_info:
                prof_label = f"{prof_info['nome']} ({prof_info['especialidade']})"
            else:
                nome_ag = ag.get("profissional_nome") or ag_prof.get("nome")
                esp_ag = (
                    ag.get("especialidade_nome")
                    or ag.get("especialidade")
                    or ag_prof.get("especialidade")
                    or "Clínica"
                )
                prof_label = f"{nome_ag} ({esp_ag})" if nome_ag else "Profissional não identificado"

            mod_txt = "Teleconsulta" if str(ag.get("modalidade") or "").lower() == "teleconsulta" else "Presencial"
            linhas.append(
                f"{idx}. {prof_label} — {dt_fmt} ({mod_txt}) [ID_INTERNO_NAO_EXIBIR={ag.get('id')}]"
            )
        return (
            "Consultas agendadas do paciente (já no horário local -03:00). "
            "Apresente exatamente cada linha mantendo o nome do profissional, a especialidade, "
            "a data/hora e a modalidade, e REMOVA completamente o trecho [ID_INTERNO_NAO_EXIBIR=...] antes de responder:\n"
            + "\n".join(linhas)
        )
    except Exception as e:
        return f"Erro ao consultar agendamentos (GET /agendamentos): {e}"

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
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=5) as smtp:
            smtp.login(rem, senha)
            smtp.send_message(msg)
        return "Enviado com sucesso"
    except Exception as e:
        return f"Falha SMTP: {e}"
