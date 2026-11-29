# Jarvis — Arquitetura Unificada (Home Assistant + Gemini + Alexa)

Projeto rodando no `phos-server` (`192.168.31.145`) conectando:
- **Cérebro**: Home Assistant (`:8123`) + Google Generative AI (Gemini) como agente Assist.
- **Ouvido / Entrada (Bidirecional)**: Alexa Custom Skill (`"Alexa, abrir Jarvis"`) → HTTPS (DuckDNS + Caddy) → `jarvis-bridge` (`:8787`) → Home Assistant `/api/conversation/process`.
- **Voz Proativa / Saída**: Home Assistant → Alexa Media Player → Amazon Echo.

---

## 1. Gerar sua API Key gratuita do Gemini e configurar o Cérebro
1. Acesse **[Google AI Studio — API Keys](https://aistudio.google.com/apikey)** e clique em **Create API key** (gratuito).
2. Abra o Home Assistant em `http://192.168.31.145:8123`.
3. Vá em **Configurações → Dispositivos e Serviços → + Adicionar Integração → Google Generative AI** e cole a chave.
4. Na integração criada, clique em **Configurar**:
   - Ative **Controlar o Home Assistant (Assist)**.
   - Cole o prompt de voz de `homeassistant/jarvis_system_prompt.md`.
5. Vá em **Configurações → Assistentes de Voz → Assist** e defina o **Google Generative AI** como Agente de Conversação.
6. Crie um **Token de acesso de longa duração** em **Perfil (canto inferior esquerdo) → Segurança → Tokens de acesso de longa duração**.

---

## 2. Configurar Voz Proativa (Alexa Media Player)
> **Nota**: Seu Home Assistant (`2026.11.3`) já possui o **Marketplace** nativo (que substituiu o HACS nessa versão).

1. No Home Assistant, abra **Configurações → Dispositivos e Serviços → Marketplace** (ou **+ Adicionar Integração**).
2. Instale e configure o **Alexa Media Player** com sua conta Amazon.
3. Copie o script de `homeassistant/scripts_jarvis.yaml` para `/home/phos/stacks/homeassistant/config/scripts.yaml` (ajustando `alexa_media_echo_dot` para o nome da sua Echo) e recarregue os Scripts.
4. Teste em **Ferramentas do Desenvolvedor → Ações → `script.jarvis_falar`**.

---

## 3. Configurar DuckDNS + Proxy HTTPS (Caddy) e subir o `jarvis-bridge`
1. Crie um subdomínio grátis em [duckdns.org](https://www.duckdns.org) (ex.: `meu-jarvis-phos.duckdns.org`) e copie seu **Token**.
2. No seu roteador, faça o redirecionamento de portas (Port Forwarding) de **80 → 192.168.31.145:80** e **443 → 192.168.31.145:443** (necessário para o Caddy emitir o certificado SSL Let's Encrypt automaticamente).
3. Crie o arquivo `.env` a partir do exemplo:
   ```bash
   cd /home/phos/projects/Jarvis
   cp .env.example .env
   nano .env
   ```
   Preencha `HA_TOKEN`, `DUCKDNS_SUBDOMAIN` e `DUCKDNS_TOKEN`.
4. Suba o stack completo com HTTPS:
   ```bash
   docker compose --profile https up -d --build
   ```
   Verifique se o endpoint público responde:
   ```bash
   curl https://SEU_SUBDOMINIO.duckdns.org/health
   ```

---

## 4. Subir a Alexa Skill via `ask-cli`
1. Edite `alexa-skill/skill-package/skill.json` e substitua `SEU_SUBDOMINIO.duckdns.org` pelo seu domínio DuckDNS.
2. Autentique o `ask-cli` com OAuth oficial da Amazon (funciona via SSH sem navegador local usando `--no-browser`):
   ```bash
   cd /home/phos/projects/Jarvis/alexa-skill
   ./node_modules/.bin/ask configure --no-browser
   ```
   *(Ao perguntar sobre AWS profile, pode responder **No** — nossa Skill é hospedada no seu próprio servidor HTTPS.)*
3. Faça o deploy da Skill:
   ```bash
   ./node_modules/.bin/ask deploy
   ```
4. Copie o `Skill ID` (`amzn1.ask.skill....`) exibido no final do deploy, cole em `ALEXA_SKILL_ID=` no `.env` e reinicie o bridge:
   ```bash
   cd /home/phos/projects/Jarvis
   docker compose --profile https up -d jarvis-bridge
   ```

---

## 5. Onde acessar e editar a Skill na Amazon Developer Console
Depois do `ask deploy`, a Skill já aparece automaticamente na sua conta em:
- **Painel das Skills**: https://developer.amazon.com/alexa/console/ask
- **Alterar nome de invocação** (`"jarvis"`): **Build → Invocations → Skill Invocation Name**
- **Editar frases / intents**: **Build → Interaction Model → JSON Editor** (ou edite `alexa-skill/skill-package/interactionModels/custom/pt-BR.json` e rode `./node_modules/.bin/ask deploy`)
- **Alterar URL HTTPS do servidor**: **Build → Endpoint → HTTPS**
- **Ativar nas suas Echos (sem publicar na loja)**: aba **Test** → mude o seletor superior para **Development**. Todas as Echos da mesma conta Amazon já passam a responder a *"Alexa, abrir Jarvis"*.
