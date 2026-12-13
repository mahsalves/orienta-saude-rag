# OrientaSaúde RAG
Assistente virtual de saúde baseado em **RAG (Retrieval-Augmented Generation)** e ferramentas de consulta/gestão de agendamentos, integrado à plataforma da clínica (`Projeto-Web3-Cartaxo`) e exposto via **FastAPI** (`src/api_agente:app`).
---
## Visão Geral
O serviço atua como o backend do assistente **OrientaSaúde**, combinando recuperação de conhecimento clínico/institucional com ferramentas autenticadas para apoiar o paciente em dúvidas iniciais e na visualização/gestão de consultas.
* **API principal:** `src/api_agente:app` (FastAPI / Uvicorn)
* **Ferramentas da clínica:** `src/tools_clinica.py` (consulta de agendamentos, normalização de identificadores de profissionais e integração com os serviços da clínica)
* **Frontend do chat:** componente `ChatOrientaSaude.jsx` no repositório da clínica (`Projeto-Web3-Cartaxo`)
---
## Pré-requisitos
* **Python** com ambiente virtual configurado em `.\venv` (Windows/PowerShell) ou equivalente
* Variáveis de ambiente configuradas (ex.: `.env` com chaves do provedor de LLM e URLs dos serviços internos, quando aplicável)
* Serviços da plataforma da clínica em execução (ex.: agendamentos e profissionais) para testar fluxos autenticados com JWT
---
## Como Executar Localmente
Na raiz do projeto `orienta-saude-rag`, ative o ambiente virtual e suba o servidor na porta `8010`:
```powershell
.\venv\Scripts\Activate.ps1
uvicorn src.api_agente:app --host 127.0.0.1 --port 8010 --reload
```
Com o servidor ativo, a documentação interativa da API fica acessível em:
* **Swagger UI:** `http://127.0.0.1:8010/docs`
---
## Boas Práticas e Segurança Clínica
* O assistente utiliza **Inteligência Artificial** e pode cometer erros.
* As respostas têm caráter informativo e de apoio ao fluxo da clínica, **não substituindo avaliação médica presencial ou profissional de saúde**.
* Em sinais de urgência ou emergência, o paciente deve procurar atendimento médico imediato (como UPA ou SAMU `192`).
---
## Fluxo de Contribuição (Git)
1. Atualize sua branch local a partir da principal (`master` / `main`).
2. Teste as alterações localmente com o `uvicorn` em execução.
3. Faça o commit com mensagem descritiva e envie para o repositório remoto:
```powershell
git status
git add README.md
git commit -m "docs: adiciona README do servico orienta-saude-rag"
git push
```
