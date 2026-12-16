# Konoha Agent Office (Shinobi Edition)

Escritório virtual em pixel art rodando localmente no navegador para acompanhar em tempo real o trabalho do agente no Google Antigravity, construído em **Python puro (`stdlib`)** e **HTML5 Canvas + SVG + CSS/JS vanilla** (zero dependências externas).

## Arquitetura

- **`server.py`**: servidor local `127.0.0.1:4321` (HTTP + SSE `/events` + PWA `/manifest.json` + `/icon.svg`) e listener UDP em `127.0.0.1:4322`, com watcher dinâmico multi-projeto (`cwd` auto-follow + `git status --porcelain`).
- **`hook_office.py`**: bridge de lifecycle hooks do Antigravity (`SessionStart`, `PreInvocation`, `PostToolUse`, `Stop`). Envia datagramas UDP em `<1ms` com **custo zero de tokens** e sem bloquear o loop mesmo quando o escritório está fechado.
- **`mcp_office.py`**: servidor MCP `stdio` opcional expondo apenas 1 tool (`office_update(state, message, agent?)`) para marcos narrativos de alto nível.
- **`index.html`**: console *Warm Tactile Studio* com 25 sprites 20x24 em pixel art, Mini-Kurama no sofá, tema Dia/Noite, som sintetizado via Web Audio API, seletor de projetos, modo compacto e suporte PWA.

## Instalação Global (Windows)

```powershell
.\install.ps1
```

O instalador copia os arquivos de runtime para `%USERPROFILE%\.agent-office\`, instala o plugin nativo do Antigravity em `%USERPROFILE%\.gemini\config\plugins\konoha-agent-office\` (sem sobrescrever suas outras configurações globais) e cria o atalho **Konoha Agent Office** na Área de Trabalho.

## Uso Diário

- **Iniciar em modo app (sem janela de terminal):** execute o atalho da Área de Trabalho ou `.\start-office.ps1`
- **Encerrar servidor:** clique em **Controles > Encerrar** na interface ou execute `.\stop-office.ps1`
- **Atalhos de teclado na UI:**
  - `E`: abrir/fechar Elenco (25 personagens)
  - `T`: alternar Dia / Noite
  - `M`: ativar/silenciar áudio
  - `P`: abrir/recolher painel lateral
  - `C`: alternar modo compacto
  - `Esc`: fechar modais
