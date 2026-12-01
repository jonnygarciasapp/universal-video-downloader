# Universal Video Downloader

Downloader desktop e CLI para Windows capaz de baixar vídeos de **qualquer site**, com interface gráfica simples (basta colar o link e baixar) e opção de **compactar para menos de 100 MB** mantendo a melhor qualidade possível.

> **Download pronto (Windows):** Baixe o instalador `Instalador-VideoDownloader.exe` na aba [Releases](https://github.com/jonnygarciasapp/universal-video-downloader/releases).

## Como funciona (3 camadas)

1. **Motor nativo para `aniwaves.tv`**: lista episódios, baixa em lote (`1-5`, `Baixar todos`), seleciona faixa de áudio (`Japanese`, `Brazil`, `English`, etc.) e legendas `.vtt`.
2. **`yt-dlp` nativo (+1.700 sites)**: YouTube, Instagram, TikTok, X/Twitter, Reddit, Twitch, Vimeo, Dailymotion e links diretos.
3. **Captura universal via navegador (Edge/Chrome CDP)**: abre o navegador em modo headless, interage com o player/iframes e intercepta streams `.m3u8`, `.mp4`, `.mpd`, GoogleVideo/Blogger (`videoplayback`) e legendas `.vtt`/`.srt` em sites como `animesuge.or.at`, `animesonlinecc.to` e outros players embutidos em JavaScript.

## Recursos

- Interface gráfica escura em Tkinter (`aniwaves_gui.py`) com botão **Colar**, **Analisar**, barra de progresso em tempo real e **Cancelar**.
- Suporte testado em `aniwaves.tv`, `animesuge.or.at`, `animesonlinecc.to`, `anitube.biz`, `youtube.com` e +1.700 sites via `yt-dlp`.
- **Compactação percentual (`10%` a `85%`) por barra de rolagem**: você escolhe exatamente quanto quer reduzir o arquivo e vê na hora a prévia de **tamanho estimado** e **impacto na qualidade/resolução** (codificação 2-pass `libx264 -preset slow -tune animation`).
- Opção de baixar legendas `.vtt` separadas ou embutidas no `.mp4`.
- Gerador de instalador profissional Windows com **Inno Setup 6** (`Criar-Instalador.bat`).

## Pré-requisitos

- **Windows 10/11** com **Microsoft Edge** ou **Google Chrome** instalado
- **Python 3.11+**
- **`yt-dlp`** e **`ffmpeg`** (+ `ffprobe`) no `PATH` (ou via `winget install yt-dlp.yt-dlp Gyan.FFmpeg`)

## Instalação e uso pelo código-fonte

```powershell
pip install -r requirements.txt
python aniwaves_gui.py
```

### Uso via linha de comando (CLI)

```powershell
# Qualquer site (YouTube, animesuge.or.at, animesonlinecc.to, etc.)
python aniwaves_dl.py "https://animesonlinecc.to/episodio/tensei-goblin-dakedo-shitsumon-aru-episodio-9/"

# Baixar reduzindo 40% do tamanho (mantendo máxima qualidade)
python aniwaves_dl.py --compress-pct 40 "https://www.youtube.com/watch?v=..."

# Ou definir um teto exato em MB (ex.: abaixo de 100 MB)
python aniwaves_dl.py --max-size-mb 100 "https://www.youtube.com/watch?v=..."

# aniwaves.tv com faixa de episódios e áudio específico
python aniwaves_dl.py --ep 1-5 --audio Japanese --sub brazil "https://aniwaves.tv/watch/steel-ball-run-jojo-no-kimyou-na-bouken-82517"
```

## Gerar o Instalador Windows (`.exe`)

Requer **PyInstaller** e **Inno Setup 6**:

```bat
Criar-Instalador.bat
```

O instalador final será gerado em `Instalador-VideoDownloader.exe`.
