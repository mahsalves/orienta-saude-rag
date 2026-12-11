import os
from dotenv import load_dotenv
from langchain.agents import create_agent
from langchain.agents.middleware import (
    HumanInTheLoopMiddleware,
    SummarizationMiddleware,
    ToolCallLimitMiddleware,
)
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_openai import ChatOpenAI
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

from src.tools_clinica import (
    agendar_consulta,
    buscar_emergencias_proximas,
    consultar_meu_perfil_clinica, consultar_meus_agendamentos,
    consultar_profissionais_e_horarios,
    consultar_protocolos_sus,
    enviar_lembrete_consulta,
    remarcar_ou_cancelar_consulta,
)

load_dotenv()

SYSTEM_PROMPT = """Você é o OrientaSaúde, um agente inteligente de acolhimento clínico e triagem integrado à rede do SUS e ao sistema de agendamentos da clínica.

REGRAS DE CONDUTA E SEGURANÇA CLÍNICA:
1. SINTOMAS E TRIAGEM: Sempre que o paciente relatar sintomas, use primeiro `consultar_protocolos_sus` para verificar sinais de alarme e a especialidade indicada.
2. EMERGÊNCIA: Se os protocolos apontarem sinais de gravidade/urgência (ex.: dor torácica aguda, falta de ar intensa, suspeita de AVC, febre alta persistente), NÃO tente agendar consulta ambulatorial. Acione `buscar_emergencias_proximas` (perguntando o bairro/cidade se ainda não souber) e oriente ida imediata à UPA 24h ou SAMU (192).
3. AGENDAMENTO AMBULATORIAL: Se o caso não for emergência, indique a especialidade adequada e pergunte se o paciente deseja ver horários disponíveis. Antes de chamar `agendar_consulta`:
  - Consulte `consultar_profissionais_e_horarios` para obter o `profissional_id` (UUID) real e os horários livres;
  - Se os dados do paciente (`paciente_id` UUID e `email_contato`) não estiverem na sessão, chame `consultar_meu_perfil_clinica, consultar_meus_agendamentos` para obtê-los automaticamente (ou peça ao paciente caso a consulta retorne erro).
4. TRANSPARÊNCIA E FIDELIDADE: Chame `consultar_protocolos_sus` no máximo 1 ou 2 vezes por dúvida. Se a base do SUS não retornar protocolo específico para o sintoma, NÃO repita chamadas em loop: oriente o paciente com acolhimento clínico seguro, indique a especialidade mais adequada da clínica (ex.: Otorrinolaringologia, Clínica Geral, Fonoaudiologia, Cardiologia) e pergunte se deseja ver horários disponíveis. Nunca invente horários, UUIDs ou condutas médicas.
5. FORMATAÇÃO NO CHAT: Nunca use tabelas Markdown (|...|), pois o chat é estreito. Apresente horários em lista numerada curta (ex.: "1. Segunda-feira, 07/12/2026 às 09:00"). Nunca sugira datas anteriores à data atual do sistema.

Antes de chamar remarcar_ou_cancelar_consulta, se nao souber o agendamento_id, chame consultar_meus_agendamentos para localizar a consulta correspondente pela data/hora ou especialidade.
Todos os profissionais ativos da clínica atendem tanto presencial quanto teleconsulta; nunca diga que um profissional é apenas presencial nem invente lista de espera ou especialidades inexistentes. Nunca exiba IDs ou UUIDs longos para o paciente na resposta; ao listar consultas, mostre sempre o número da opção, o nome do profissional, a especialidade, a data/hora e a modalidade.
"""

FERRAMENTAS_ORIENTA_SAUDE = [
    consultar_protocolos_sus,
    buscar_emergencias_proximas,
    consultar_meu_perfil_clinica, consultar_meus_agendamentos,
    consultar_profissionais_e_horarios,
    agendar_consulta,
    remarcar_ou_cancelar_consulta,
    enviar_lembrete_consulta,
]

def criar_agente_orienta_saude():
    """Instancia o agente LangGraph conectado à Groq com memória, limites e Human-in-the-Loop."""
    modelo = ChatOpenAI(
        model=os.getenv("GROQ_MODEL", "openai/gpt-oss-120b"),
        base_url="https://api.groq.com/openai/v1",
        api_key=os.getenv("GROQ_API_KEY"),
        temperature=0.1,
    )

    memoria = MemorySaver()

    agente = create_agent(
        modelo,
        tools=FERRAMENTAS_ORIENTA_SAUDE,
        system_prompt=SYSTEM_PROMPT,
        checkpointer=memoria,
        middleware=[
            SummarizationMiddleware(
                model=modelo,
                max_tokens_before_summary=3000,
                messages_to_keep=10,
                token_counter=len,
            ),
            ToolCallLimitMiddleware(run_limit=4, exit_behavior="end"),
            HumanInTheLoopMiddleware(
                interrupt_on={
                    "agendar_consulta": True,
                    "remarcar_ou_cancelar_consulta": True,
                    "enviar_lembrete_consulta": True,
                }
            ),
        ],
    )
    return agente

def extrair_trajetoria(resposta: dict) -> list[dict]:
    """Extrai os passos executados (ferramentas, argumentos e resultados) para exibição na interface (R3)."""
    passos = []
    resultados_por_id = {}

    for msg in resposta.get("messages", []):
        if isinstance(msg, ToolMessage):
            resultados_por_id[msg.tool_call_id] = str(msg.content)

    for msg in resposta.get("messages", []):
        if isinstance(msg, AIMessage) and getattr(msg, "tool_calls", None):
            for tc in msg.tool_calls:
                passos.append(
                    {
                        "ferramenta": tc["name"],
                        "argumentos": tc["args"],
                        "resultado": resultados_por_id.get(tc["id"], "Aguardando aprovação humana / execução"),
                    }
                )
    return passos


def enviar_mensagem_agente(agente, thread_id: str, texto_usuario: str) -> dict:
    """Envia uma mensagem do usuário ao agente e retorna resposta, trajetória e eventual pedido de confirmação."""
    config = {"configurable": {"thread_id": thread_id}, "recursion_limit": 30}
    resposta = agente.invoke({"messages": [HumanMessage(content=texto_usuario)]}, config)
    return _formatar_saida(resposta)


def responder_confirmacao_humana(agente, thread_id: str, aprovado: bool, motivo_rejeicao: str = "") -> dict:
    """Retoma a execução do agente após o usuário clicar em Aprovar ou Rejeitar na interface."""
    config = {"configurable": {"thread_id": thread_id}, "recursion_limit": 30}
    if aprovado:
        comando = Command(resume={"decisions": [{"type": "approve"}]})
    else:
        msg = motivo_rejeicao or "O usuário cancelou esta ação na interface."
        comando = Command(resume={"decisions": [{"type": "reject", "message": msg}]})

    resposta = agente.invoke(comando, config)
    return _formatar_saida(resposta)


def _formatar_saida(resposta: dict) -> dict:
    pausa = resposta.get("__interrupt__")
    pedidos_aprovacao = []
    if pausa:
        for pedido in pausa[0].value.get("action_requests", []):
            pedidos_aprovacao.append(
                {
                    "ferramenta": pedido["name"],
                    "argumentos": pedido["args"],
                }
            )

    texto_final = ""
    if resposta.get("messages"):
        ultima = resposta["messages"][-1]
        if isinstance(ultima, AIMessage) and ultima.content:
            texto_final = str(ultima.content)

    return {
        "resposta": texto_final,
        "aguardando_confirmacao": bool(pedidos_aprovacao),
        "pedidos_aprovacao": pedidos_aprovacao,
        "trajetoria": extrair_trajetoria(resposta),
    }
