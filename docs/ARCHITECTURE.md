# FocusLock — Arquitetura e Análise de Viabilidade

> Etapa 1 do plano de desenvolvimento: avaliação de requisitos, limitações reais do
> Windows, escolha de tecnologias e definição dos mecanismos de bloqueio.

## 1. Stack escolhida

| Camada | Tecnologia | Motivo |
|---|---|---|
| Núcleo / regras / sessão | Python 3.14 (stdlib + `psutil`) | Acesso real a processos do Windows, leve, sem drivers |
| Interface desktop | SPA local (HTML/CSS/JS) servida por HTTP em `127.0.0.1` e aberta em janela `--app` do Edge/Chrome | Visual profissional (estilo Linear/Notion) com custo baixo e sem dependências pesadas |
| Banco de dados | SQLite (`%LOCALAPPDATA%\FocusLock\focuslock.db`) | Local, transacional, sem serviço |
| Bloqueio de aplicativos | Polling de processos (`psutil`) + `terminate/kill` | API suportada pelo Windows (Toolhelp/`NtQuerySystemInformation` via psutil) |
| Bloqueio de navegação | Extensão Manifest V3 + `declarativeNetRequest` (allowlist) | Bloqueio real no nível da rede do navegador, respeitando HTTPS |
| Ponte desktop ↔ extensão | Native Messaging (host Python) → HTTP local autenticado por token | Mecanismo oficial, sem abrir porta pública, com validação de mensagens |
| Notificações | Toast nativo do Windows via WinRT (PowerShell) + eventos na UI | Sem dependências externas |

## 2. Viabilidade por requisito

| Req. | Viável? | Como | Limitação honesta |
|---|---|---|---|
| FR-001 Perfis | Sim | SQLite + UI | — |
| FR-002 Apps instalados | Sim | Varredura de `Program Files*` / `%LOCALAPPDATA%\Programs` + versão do arquivo (FileDescription) | Apps da Microsoft Store (UWP) não expõem `.exe` simples; são detectados por nome de processo, não por caminho |
| FR-003 Sites | Sim | Extensão MV3 com allowlist via `declarativeNetRequest` | Só cobre navegadores com a extensão instalada; tráfego fora do navegador (apps, jogos) não é filtrado |
| FR-004 Sessão | Sim | SPA + API local | — |
| FR-005 Concentração | Sim | Máquina de estados + timer em thread | Timer depende do processo estar vivo; estado é persistido |
| FR-006 Bloqueio de apps | **Parcial (por design)** | Encerra processos não autorizados iniciados **durante** a sessão | Windows não oferece hook de "impedir criação de processo" sem driver de kernel (proibido no escopo). Logo, o app é encerrado em ~1s após abrir, não impedido de abrir |
| FR-007 Bloqueio de sites | Sim | DNR `block`/`redirect` + `webNavigation` para contagem | Páginas já abertas antes da sessão só são bloqueadas na próxima navegação; sub-recursos não são filtrados (apenas `main_frame`) |
| FR-008 Modo rigoroso | Sim | Bloqueio server-side de edições + recuperação com espera e código | Usuário com privilégio de administrador pode encerrar o processo, editar o banco ou usar outro navegador — isso é documentado e aceito |
| FR-009 Encerramento | Sim | Evento de timer | — |
| FR-010 Persistência | Sim | Linha de sessão + `end_at` + política de recuperação | Reinício do PC exige reabrir o app (ou autostart) |
| FR-011 Pausas | Sim | Ciclos foco/pausa no SessionManager | — |
| FR-012/013 Histórico/Stats | Sim | Tabelas `sessions`/`events` + agregações SQL | — |
| FR-014 Notificações | Sim | Toast WinRT + feed na UI | Toasts podem ser silenciados pelo usuário no Windows |
| FR-015 Autostart | Sim | `HKCU\...\Run` | Desativável em Gerenciador de Tarefas, como qualquer app legítimo |

## 3. Componentes (modular)

```
focuslock/
  config.py          caminhos, tokens, constantes de proteção
  models.py          dataclasses (Profile, AppRule, SiteRule, SessionRow, Event)
  db.py              SQLite: schema + repositórios
  state.py           máquina de estados (IDLE..ERROR) com transições validadas
  sites.py           normalização e matching de domínios
  apps_scanner.py    descoberta de executáveis instalados + processos em execução
  process_guard.py   aplicação da allowlist de processos
  session.py         SessionManager: timer, ciclos, bloqueio, recuperação, stats
  notifications.py   toasts nativos + feed
  api.py             HTTP local (UI autenticada + bridge da extensão)
  main.py            bootstrap desktop (servidor + janela)
  ui/                SPA (index.html, app.js, styles.css, blockpage.html)
extension/           extensão MV3 (Brave/Chrome/Edge)
native_host/         host de Native Messaging + instalador
tests/               pytest (máquina de estados, sites, sessão, guard, db)
```

## 4. Máquina de estados

`IDLE → CONFIGURING → READY → ACTIVE_SESSION ⇄ BREAK → COMPLETED`
`ACTIVE_SESSION → INTERRUPTED | RECOVERY`; `RECOVERY → ACTIVE_SESSION | COMPLETED | INTERRUPTED`;
`ERROR` a partir de `ACTIVE_SESSION` (falha de proteção) e de volta para `ACTIVE_SESSION`/`INTERRUPTED`.

Transições inválidas lançam `InvalidTransition`. Falha de UI (aba fechada, poll perdido) **não**
altera estado — o estado vive no backend, não no frontend.

## 5. Segurança

- Servidor HTTP escuta apenas em `127.0.0.1`, porta efêmera, exigindo token aleatório
  (arquivo `bridge.json` com ACL restrita ao usuário).
- Token da UI e token da ponte são distintos.
- Native Messaging: origem validada (navegador), mensagens com formato e tamanho limitados.
- Senha/código de recuperação: PBKDF2-SHA256 com salt, nunca em texto puro.
- Nenhum dado sai da máquina. Nenhum keylog, nenhum histórico enviado.
- Nunca encerra processos do sistema (`C:\Windows`), `explorer.exe`, o próprio app, nem
  ferramentas de segurança/recuperação.
