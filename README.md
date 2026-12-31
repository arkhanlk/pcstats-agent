<h1 align="center">PCStats Agent</h1>
<p align="center"><strong>Seu PC em tempo real, na palma da mão.</strong></p>

<p align="center">
  <a href="README.md">🇧🇷 Português (BR)</a> ·
  <a href="README.en.md">🇺🇸 English</a> ·
  <a href="README.es.md">🇪🇸 Español</a>
</p>

---

Código **100% aberto para auditoria** do agente leve de coleta do **PCStats** para **Windows** (`.exe` na bandeja do sistema com logo **Dual Screen Sync**) e **Linux** (`systemd --user`).

- **Download direto (Windows):** https://github.com/arkhanlk/pcstats-agent/releases/latest/download/PCStatsAgent_Main.exe
- **Painel Web (Tailscale Funnel):** `https://pcstats.tail2f40a5.ts.net`
- **Co-autores:** [arkhanlk](https://github.com/arkhanlk/pcstats-agent) & [RaPoZaUm](https://github.com/RaPoZaUm/fox-pc-panel)

---

## 🚀 Instalação Rápida

### Windows (`PCStatsAgent_Main.exe`)
1. Baixe a última versão em [Releases](https://github.com/arkhanlk/pcstats-agent/releases/latest).
2. Abra o executável — ele fica leve e silencioso na bandeja do sistema (perto do relógio).
3. Clique com o botão direito no ícone → **Configurar**, cole sua **API Key** (`pcs_...`) gerada no painel web e escolha o modo de leitura da temperatura da CPU.
4. Opcional: ative **Iniciar com o Windows** e, quando quiser limpar tudo localmente, use **Esquecer este dispositivo**.

### Linux (1 linha, sem `sudo`)
```bash
curl -fsSL https://raw.githubusercontent.com/arkhanlk/pcstats-agent/main/install-linux.sh | bash
```
- Instala o serviço em `~/.config/systemd/user/pcstats-agent.service`.
- Lê temperatura da CPU nativamente via `psutil.sensors_temperatures()`.
- Para remover: `bash uninstall-linux.sh`.

---

## 🌡️ 3 Modos de Sensor de CPU no Windows

1. **Só o App (padrão):** mais leve, sem privilégio de administrador (`CPU temp = N/D`).
2. **LibreHardwareMonitor aberto:** lê os dados locais do servidor web do LHM sem elevar o PCStats. ([Baixar LHM](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/releases/latest))
3. **Modo Admin direto:** usa `LibreHardwareMonitorLib.dll` (.NET Framework 4.7.2) + driver `PawnIO` via worker PowerShell persistente (requer UAC; pode alertar alguns anti-cheats/antivírus).

---

## 🔒 Garantias de Privacidade & Auditoria

- **Não monitora sites, teclas, tela ou conteúdo de arquivos.**
- **Não envia nome de usuário do sistema operacional:** o campo `username` é descartado e caminhos pessoais são mascarados (`C:\Users\Nome\...` → `C:\Users\<user>\...`, preservando `Public`/`Default`).
- **Limpeza 100% somente leitura:** o módulo `system_cleaner.py` apenas mede tamanho de pastas conhecidas (instaladores NVIDIA, Temp, Windows Update, caches de shader, `~/.cache`, `/tmp`, APT cache) e **nunca apaga nenhum arquivo**.
- **Baixíssimo impacto:** executa com prioridade `BELOW_NORMAL_PRIORITY_CLASS`, envia métricas a cada `2s`, processos a cada `15s` e análise de disco a cada `5 min`.
- **Somente HTTPS:** envia dados via `POST /api/ingest` autenticado apenas por `X-API-Key`.

---

## ✨ Recursos da Plataforma Web PCStats

- Dashboard em tempo real via WebSocket (CPU, GPU NVIDIA, RAM/Swap, Rede compacta, 1 pizza por disco).
- **Modo Telinha** fullscreen no celular (retrato/paisagem, escurecer, Wake Lock).
- **3 idiomas** (PT-BR, EN, ES) com dropdown de bandeiras SVG.
- **6 temas de cores** + modo **Customizado** (hex).
- **Mascote opcional** (reativo embutido, stickers do Telegram ou fotos locais em IndexedDB).
- **Processos** em tabela/árvore com análise heurística de segurança.
- **Histórico** com gráficos, exportação `.CSV`/`.JSON` e comparativo com fabricante e comunidade.
- **Links temporários** (1h/24h) com opção de ocultar processos.
- **Login OAuth** (GitHub/Google), painel de conta e exclusão instantânea em cascata (`DELETE /api/auth/me`).

---

## 🛠️ Compilar o `.exe` do zero

```powershell
powershell -ExecutionPolicy Bypass -File .\build_exe.ps1
```
O executável final é gerado com o ícone `pcstats.ico` (Logo **Dual Screen Sync**) e metadados de versão (`version_info.txt`).
