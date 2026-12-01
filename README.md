# Universal Video Downloader

Downloader universal de vídeos para **Windows**, com interface gráfica simples (**basta colar o link e baixar**), linha de comando (CLI) e **compactação percentual configurável (`10%` a `85%`)** com prévia ao vivo de tamanho e qualidade.

> **Download pronto para Windows:** Baixe o instalador `Instalador-VideoDownloader.exe` diretamente na aba [**Releases**](https://github.com/jonnygarciasapp/universal-video-downloader/releases).

![Interface do Universal Video Downloader](assets/interface.png)

---

## Índice

- [Principais recursos](#principais-recursos)
- [Como funciona por dentro (3 camadas)](#como-funciona-por-dentro-3-camadas)
- [Sites testados](#sites-testados)
- [Pré-requisitos](#pré-requisitos)
- [Instalação rápida (Windows)](#instalação-rápida-windows)
- [Executar pelo código-fonte](#executar-pelo-código-fonte)
- [Compactação percentual e qualidade](#compactação-percentual-e-qualidade)
- [Uso via linha de comando (CLI)](#uso-via-linha-de-comando-cli)
- [Estrutura do projeto](#estrutura-do-projeto)
- [Como gerar o instalador `.exe`](#como-gerar-o-instalador-exe)
- [Solução de problemas](#solução-de-problemas)

---

## Principais recursos

- **Interface gráfica intuitiva (`video_downloader_gui.py`):** botão **Colar** (analisa automaticamente ao colar), seleção de qualidade (`best`, `1080`, `720`, `480`, `360`), áudio, legendas, barra de progresso em tempo real e botão **Cancelar**.
- **Captura universal para qualquer site:** combina extração nativa, `yt-dlp` (+1.700 sites) e um **sniffer via navegador headless (Edge/Chrome CDP)** capaz de interceptar streams ocultos em JavaScript e iframes.
- **Compactação inteligente com barra de rolagem (`10%` a `85%`):** escolha o quanto deseja reduzir do arquivo e veja antes de baixar a estimativa de **tamanho final (MB)** e o **nível de qualidade**.
- **Legendas `.vtt`:** baixa legendas externas (com preferência configurável, ex. `brazil`) ou embute diretamente no `.mp4`.
- **Instalador Windows profissional:** gerado com **Inno Setup 6**, com atalhos no Menu Iniciar/Área de Trabalho e desinstalador padrão do Windows.

---

## Como funciona por dentro (3 camadas)

Ao colar qualquer URL, o programa escolhe automaticamente o melhor motor:

```text
Link colado
   │
   ├─► [1] aniwaves.tv ──► API nativa (episódios em lote, múltiplos áudios, legendas .vtt)
   │
   ├─► [2] yt-dlp nativo ──► YouTube, Instagram, TikTok, X, Twitch, Vimeo e +1.700 sites
   │
   └─► [3] Sniffer CDP (Edge/Chrome headless)
             ├── Anexa à página principal + todos os iframes
             ├── Clica em players / telas protetoras automaticamente (scrollIntoView + Input)
             ├── Intercepta .m3u8, .mpd, .mp4, GoogleVideo (videoplayback) e legendas .vtt/.srt
             ├── Filtra segmentos isolados (video/MP2T, seg-*) e aplica fallback entre servidores
             └── Baixa via yt-dlp (--http-chunk-size 10M) + combina com ffmpeg
```

---

## Sites testados

| Site | Motor utilizado | Recursos validados |
| --- | --- | --- |
| `aniwaves.tv` | Motor nativo | Lista de episódios, faixas (`1-5`, `todos`), multi-áudio (`Japanese`, `Brazil`), legendas `.vtt` |
| `animesuge.or.at` | Sniffer CDP | Captura de playlist `.m3u8` + legendas `.vtt` (PT-BR, EN, etc.) |
| `animesonlinecc.to` | Sniffer CDP | Extração em iframe Blogger/GoogleVideo (`videoplayback`) em alta velocidade |
| `anitube.biz` | Sniffer CDP | Clique/navegação automática em tela protetora (`#player a`) + fallback automático entre servidores |
| `youtube.com` (+1.700 sites) | `yt-dlp` nativo | Seleção de resolução, merge MP4 com `ffmpeg` e legendas |

> **Dica:** Para sites de episódios que não possuem lista unificada na página inicial, cole sempre o link direto da **página do vídeo ou do episódio** (e não a página inicial do site).

---

## Pré-requisitos

No Windows, tenha instalado:
1. **Microsoft Edge** ou **Google Chrome** (o Edge já vem no Windows 10/11).
2. **`yt-dlp`** e **`ffmpeg`** (com `ffprobe`) no `PATH` — instalação em 1 comando pelo PowerShell:

```powershell
winget install yt-dlp.yt-dlp Gyan.FFmpeg
```

*(Para rodar ou compilar direto pelo código-fonte, também é necessário **Python 3.11+** e opcionalmente **Inno Setup 6** para gerar o instalador.)*

---

## Instalação rápida (Windows)

1. Baixe o arquivo **`Instalador-VideoDownloader.exe`** na aba [**Releases**](https://github.com/jonnygarciasapp/universal-video-downloader/releases).
2. Execute o instalador e siga os passos na tela.
3. Abra **Universal Video Downloader** pelo **Menu Iniciar** ou pelo ícone na **Área de Trabalho**.

---

## Executar pelo código-fonte

```powershell
git clone https://github.com/jonnygarciasapp/universal-video-downloader.git
cd universal-video-downloader
pip install -r requirements.txt
python video_downloader_gui.py
```

Ou clique duas vezes em **`Iniciar-VideoDownloader.bat`** para abrir sem janela de terminal.

---

## Compactação percentual e qualidade

A compactação usa codificação em **2 passos (`libx264 -preset slow -tune animation`)** e áudio AAC, ajustando a resolução apenas quando o bitrate exige para evitar blocos de imagem:

| Nível na barra | Impacto estimado na qualidade | Comportamento |
| --- | --- | --- |
| `10% – 25%` | **Qualidade excelente** (perda quase imperceptível) | Mantém a resolução original (`1080p` / `720p`) |
| `30% – 45%` | **Boa qualidade** (melhor equilíbrio tamanho × nitidez) | Mantém `1080p` quando há bitrate suficiente ou ajusta para `720p` |
| `50% – 65%` | **Qualidade média** (redução visível em cenas rápidas) | Tende a reduzir para `720p` ou `540p` |
| `70% – 85%` | **Alta compactação** (perda notável de nitidez) | Reduz para `540p` ou `480p` para priorizar tamanho mínimo |

> Ao clicar em **Analisar** antes de baixar, a interface exibe a estimativa aproximada em **MB** (ex.: `~400 MB -> ~240 MB (-40%)`) sempre que o site informar o tamanho ou bitrate.

---

## Uso via linha de comando (CLI)

```powershell
# Baixar de qualquer site (YouTube, animesuge, animesonlinecc, anitube, etc.)
python video_downloader.py "https://animesonlinecc.to/episodio/tensei-goblin-dakedo-shitsumon-aru-episodio-9/"

# Baixar reduzindo 40% do tamanho do arquivo
python video_downloader.py --compress-pct 40 "https://www.youtube.com/watch?v=jNQXAC9IVRw"

# Baixar mantendo abaixo de um teto fixo em MB (ex.: 100 MB)
python video_downloader.py --max-size-mb 100 "https://www.anitube.biz/797331"

# aniwaves.tv: baixar faixa de episódios com áudio e legenda específicos
python video_downloader.py --ep 1-5 --quality 1080 --audio Japanese --sub brazil "https://aniwaves.tv/watch/steel-ball-run-jojo-no-kimyou-na-bouken-82517"

# Apenas analisar/listar informações sem baixar
python video_downloader.py --list "https://animesuge.or.at/so-whats-wrong-with-getting-reborn-as-a-goblin-episode-9-english-subbed/"
```

---

## Estrutura do projeto

| Arquivo | Função |
| --- | --- |
| `video_downloader_gui.py` | Interface gráfica desktop em Tkinter (`Universal Video Downloader`) |
| `video_downloader.py` | Núcleo de download, motor nativo `aniwaves.tv`, `ffmpeg` muxing, compactação 2-pass e CLI |
| `universal_extractor.py` | Roteador universal (`yt-dlp` + sniffer headless Edge/Chrome via CDP) |
| `requirements.txt` | Dependências Python (`yt-dlp`, `websocket-client`, `pyinstaller`) |
| `Iniciar-VideoDownloader.bat` | Atalho rápido para abrir a interface pelo Python (`pythonw`) |
| `Criar-Instalador.bat` | Script automatizado que gera o pacote PyInstaller + instalador Inno Setup 6 |
| `installer/Setup.iss` | Configuração do instalador Windows (Inno Setup 6 em Português BR) |
| `installer/app.ico` | Ícone multi-resolução do aplicativo e do instalador |
| `assets/interface.png` | Captura de tela da interface gráfica exibida neste README |

---

## Como gerar o instalador `.exe`

Com **Python**, **PyInstaller** e **Inno Setup 6** instalados:

```bat
Criar-Instalador.bat
```

O executável final será gerado em `Instalador-VideoDownloader.exe`.

---

## Solução de problemas

- **`Ferramenta obrigatoria nao encontrada no PATH: yt-dlp / ffmpeg`:** instale com `winget install yt-dlp.yt-dlp Gyan.FFmpeg` e reabra o programa.
- **`Nenhum stream de video encontrado nesta pagina`:** verifique se o link colado é o da **página do episódio/vídeo** (e não a página inicial ou catálogo de episódios do site).
- **Site exige verificação humana (CAPTCHA/Turnstile):** o programa não contorna CAPTCHAs; caso o site bloqueie o acesso automatizado, o player não poderá ser capturado em segundo plano.

---

## Licença

Distribuído sob a licença [MIT](LICENSE).
