# FocusLock

Aplicativo desktop para Windows 10/11 (x64) que aplica **bloqueio real** de
aplicativos e sites durante sessões de concentração, usando uma lógica de
**allowlist** (o que não está autorizado fica bloqueado).

> Não é protótipo: o bloqueio de processos encerra processos de verdade no
> Windows e o bloqueio de navegação é feito por extensão de navegador
> (`declarativeNetRequest`), com estado, timer e histórico persistidos em SQLite.

---

## 1. Requisitos

| Item | Versão |
|---|---|
| Windows | 10 ou 11, 64 bits |
| Python | 3.10+ (testado em 3.14) |
| Dependências | `psutil` (única dependência externa) |
| Navegador (para bloqueio de sites) | Brave, Chrome ou Edge |

```powershell
pip install -r requirements.txt
```

## 2. Executar

```powershell
# duplo clique em run.ps1 ou:
cd C:\Users\conta\FocusLock
python focuslock.py
```

A interface abre numa janela dedicada (Edge/Chrome em modo `--app`), servida em
`http://127.0.0.1:<porta>` com token local. Opções:

```
python focuslock.py --no-window        # só backend/API
python focuslock.py --dry-run          # não encerra processos (modo simulação)
python focuslock.py --port 8799        # porta fixa
```

## 3. Ativar o bloqueio de sites (extensão)

1. Abra o FocusLock → **Configurações** → **Instalar host nativo**
   (grava apenas `HKCU`, sem administrador).
2. Em `chrome://extensions` (ou `brave://` / `edge://`), ative **Modo do
   desenvolvedor** → **Carregar sem compactação** → selecione a pasta
   `FocusLock\extension`.
3. A extensão tem ID fixo (`pkaagomlabelnepgogdmnkgcgdmpanod`), já autorizado
   no manifesto do host nativo.
4. Durante a sessão, a interface mostra **“Extensão conectada”**. Se mostrar
   **desconectada**, o bloqueio de sites **não está ativo** — e o app avisa isso
   explicitamente em vez de fingir proteção.

## 4. Como usar

1. **Perfis** → novo perfil → aba *Aplicativos* (autorize o que pode usar) e
   *Sites* (domínios liberados).
2. **Dashboard** → escolha duração (15 min a 8 h), marque **modo rigoroso** se
   quiser, clique em iniciar.
3. Se houver apps não autorizados abertos, o app lista e oferece:
   *encerrar esses apps e iniciar* ou *iniciar sem encerrar* (nesse caso só
   processos abertos **durante** a sessão são bloqueados — evita perda de dados).
   Os apps encerrados ao iniciar são **reabertos automaticamente quando a sessão
   terminar**. Processos essenciais do Windows (shell, serviços, segurança) nunca
   são encerrados.
4. Durante a sessão: tela com timer, horário de término, contadores de bloqueio
   e estado real da proteção.
5. Ao chegar a zero, as restrições são removidas automaticamente e a sessão é
   gravada no histórico.

## 5. O que é realmente implementado

| Recurso | Implementação real |
|---|---|
| Descoberta de apps | Varredura de **todas as unidades locais** (C:, D:, E:…) + atalhos do Menu Iniciar, com cache em disco e índice em background |
| Bloqueio de apps | Enumeração via `psutil` (APIs do Windows) a cada 1 s; processos não autorizados abertos durante a sessão são encerrados (`terminate` → `kill`) |
| Encerrar ao iniciar | Opcional: fecha o que já estava aberto (exceto processos essenciais) e **reabre tudo no fim da sessão** |
| Apps da Microsoft Store | Autorizados **pelo nome do processo** (ex.: `Notepad.exe`), porque ficam em `WindowsApps` e não têm caminho acessível |
| Bloqueio de sites | Extensão MV3 com regras `declarativeNetRequest` (redirect para página de bloqueio) + `webNavigation` para contagem; abas já abertas fora da allowlist são redirecionadas |
| Navegadores | Nunca são encerrados (nem antivírus/serviços do Windows): o bloqueio é por URL |
| Comunicação | Native Messaging (`com.focuslock.bridge`) → HTTP local autenticado por token |
| Timer / ciclos | Thread no backend, estado autoritativo, pausas programadas 50/10 etc. |
| Modo rigoroso | Bloqueado no servidor (edição de perfil, allowlist, encerramento) |
| Recuperação de emergência | Espera configurável (10–600 s) + código opcional PBKDF2 |
| Persistência | SQLite + `active_runtime` para recuperar sessão após fechamento/reinício |
| Notificações | Toast nativo (WinRT) + feed de eventos |
| Autostart | `HKCU\...\Run` |
| Estatísticas | Histórico, foco por dia/perfil, bloqueios, médias |

## 6. Limitações conhecidas (honestas)

- **Não existe hook de “impedir criação de processo” sem driver de kernel.**
  O bloqueio de aplicativos é reativo: o processo abre e é encerrado em ~1 s.
  Drivers de kernel estão fora do escopo por decisão de segurança.
- **Só navegadores com a extensão instalada** são filtrados. Outros navegadores
  e tráfego de apps não passam por filtro; a UI mostra a cobertura real.
- **Navegadores nunca são encerrados** durante a sessão: o bloqueio de sites é
  feito apenas pela extensão (URLs). Se a extensão não estiver conectada, a
  navegação não é bloqueada e o app avisa isso na tela.
- Abas já carregadas com URLs fora da allowlist são redirecionadas para a página
  de bloqueio assim que a sessão começa (a aba com URL autorizada permanece).
- Apenas requisições de nível `main_frame` são bloqueadas (sub-recursos não são,
  para não quebrar sites autorizados que usam CDNs).
- Apps abertos **antes** da sessão não são encerrados sem confirmação.
- Processos de sistema (`C:\Windows`), `explorer.exe`, terminais, PowerShell, a
  própria janela do app e o Python são protegidos e nunca encerrados.
- Um usuário administrador sempre pode encerrar o FocusLock, editar o banco ou
  trocar de navegador. Não há ocultação, driver, keylogger ou persistência
  forçada — por design.

## 7. Testes

```powershell
python -m pytest -q
```

41 testes cobrem máquina de estados, matching de domínios, geração de regras
DNR, banco, ciclo de sessão (conclusão, pausa, rigoroso, emergência,
recuperação), a API HTTP (autenticação, pontes, bloqueios) e as regras de
allowlist (caminho, nome de processo, apps da Store, atalhos).

Testes manuais já executados nesta máquina: criação de perfil, início de sessão
com temporizador real, encerramento automático ao fim do tempo, encerramento de
processo não autorizado em ~1 s, app autorizado (inclusive da Store)
permanecendo vivo, bloqueio de site contabilizado via ponte, host nativo
respondendo e todas as telas renderizando com dados reais.

## 8. Estrutura

```
focuslock.py            entrada
focuslock/
  config.py  db.py  models.py  state.py  sites.py
  apps_scanner.py  process_guard.py  session.py
  notifications.py  api.py  main.py
  ui/               index.html  app.js  styles.css
extension/            manifest.json  background.js  blockpage.*
native_host/          focuslock_nm.py  install_native_host.ps1
tests/                pytest
docs/ARCHITECTURE.md  análise de viabilidade e arquitetura
```

Dados: `%LOCALAPPDATA%\FocusLock\focuslock.db` (nada sai da máquina).
