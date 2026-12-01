#!/usr/bin/env python3
"""Desktop GUI for Universal Video Downloader."""

from __future__ import annotations

import argparse
import os
import queue
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import video_downloader as dl
import universal_extractor as universal_dl


BG = "#14161b"
CARD_BG = "#1c1f26"
INPUT_BG = "#252932"
FG = "#e8eaed"
MUTED = "#9aa0a6"
ACCENT = "#7c5cff"
ACCENT_HOVER = "#6844f5"
BORDER = "#2e3340"


class VideoDownloaderApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Universal Video Downloader")
        self.root.geometry("760x660")
        self.root.minsize(680, 580)
        self.root.configure(bg=BG)
        self._set_window_icon()

        self.ui_queue: queue.Queue[tuple[str, object]] = queue.Queue()
        self.worker_thread: threading.Thread | None = None
        self.active_ctx: dl.DownloadContext | None = None
        self.is_busy = False

        self.url_var = tk.StringVar()
        self.ep_var = tk.StringVar()
        self.all_eps_var = tk.BooleanVar(value=False)
        self.type_var = tk.StringVar(value="sub")
        self.server_var = tk.StringVar(value="auto")
        self.quality_var = tk.StringVar(value="best")
        self.audio_var = tk.StringVar(value="Japanese")
        self.sub_var = tk.StringVar(value="brazil")
        self.embed_subs_var = tk.BooleanVar(value=False)
        self.compress_enabled_var = tk.BooleanVar(value=False)
        self.compress_pct_var = tk.IntVar(value=40)
        self.est_size_mb: float | None = None
        self.compress_pct_label_var = tk.StringVar(value="40%")
        self.compress_preview_var = tk.StringVar()
        self.overwrite_var = tk.BooleanVar(value=False)
        default_out = str(Path.home() / "Downloads" / "Videos")
        self.out_var = tk.StringVar(value=default_out)
        self.status_var = tk.StringVar(value="Cole o link de qualquer video ou anime e clique em Baixar.")
        self.anime_info_var = tk.StringVar(value="Suporta YouTube, aniwaves.tv, animesuge.or.at, animesonlinecc.to, anitube.biz e +1.700 sites.")

        self._setup_style()
        self._build_ui()
        self._update_compress_preview()
        self.root.after(80, self._drain_queue)

    def _set_window_icon(self) -> None:
        base_dirs = [
            Path(getattr(sys, "_MEIPASS", "")),
            Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent,
            Path(__file__).resolve().parent / "installer",
        ]
        for d in base_dirs:
            ico = d / "app.ico"
            if ico.is_file():
                try:
                    self.root.iconbitmap(str(ico))
                    return
                except Exception:
                    pass

    def _setup_style(self) -> None:
        style = ttk.Style()
        style.theme_use("clam")
        style.configure(".", background=BG, foreground=FG, fieldbackground=INPUT_BG)
        style.configure("Card.TFrame", background=CARD_BG)
        style.configure("TLabel", background=BG, foreground=FG, font=("Segoe UI", 10))
        style.configure("Card.TLabel", background=CARD_BG, foreground=FG, font=("Segoe UI", 10))
        style.configure("Muted.TLabel", background=CARD_BG, foreground=MUTED, font=("Segoe UI", 9))
        style.configure("Title.TLabel", background=BG, foreground=FG, font=("Segoe UI Semibold", 15))
        style.configure("Subtitle.TLabel", background=BG, foreground=MUTED, font=("Segoe UI", 9))
        style.configure(
            "TEntry",
            fieldbackground=INPUT_BG,
            foreground=FG,
            insertcolor=FG,
            bordercolor=BORDER,
            padding=6,
        )
        style.configure(
            "TCombobox",
            fieldbackground=INPUT_BG,
            background=INPUT_BG,
            foreground=FG,
            arrowcolor=FG,
            bordercolor=BORDER,
            padding=5,
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", INPUT_BG)],
            selectbackground=[("readonly", ACCENT)],
            selectforeground=[("readonly", "#ffffff")],
        )
        style.configure(
            "Accent.TButton",
            background=ACCENT,
            foreground="#ffffff",
            font=("Segoe UI Semibold", 10),
            padding=(16, 8),
            borderwidth=0,
        )
        style.map("Accent.TButton", background=[("active", ACCENT_HOVER), ("disabled", "#3b3f4c")])
        style.configure(
            "Secondary.TButton",
            background=INPUT_BG,
            foreground=FG,
            font=("Segoe UI", 9),
            padding=(12, 7),
            borderwidth=1,
        )
        style.map("Secondary.TButton", background=[("active", "#313643")])
        style.configure("Card.TCheckbutton", background=CARD_BG, foreground=FG, font=("Segoe UI", 9))
        style.map("Card.TCheckbutton", background=[("active", CARD_BG)])
        style.configure(
            "Horizontal.TProgressbar",
            troughcolor=INPUT_BG,
            background=ACCENT,
            bordercolor=BORDER,
            thickness=10,
        )

    def _build_ui(self) -> None:
        outer = tk.Frame(self.root, bg=BG, padx=18, pady=14)
        outer.pack(fill="both", expand=True)

        # Header
        ttk.Label(outer, text="Universal Video Downloader", style="Title.TLabel").pack(anchor="w")
        ttk.Label(
            outer,
            text="Cole qualquer link (YouTube, aniwaves.tv, animesuge.or.at, etc.) para baixar em MP4 com audio e legenda.",
            style="Subtitle.TLabel",
        ).pack(anchor="w", pady=(2, 12))

        # URL Card
        url_card = tk.Frame(outer, bg=CARD_BG, padx=14, pady=12, highlightbackground=BORDER, highlightthickness=1)
        url_card.pack(fill="x", pady=(0, 10))

        ttk.Label(url_card, text="Link do video ou anime:", style="Card.TLabel").pack(anchor="w")
        url_row = tk.Frame(url_card, bg=CARD_BG)
        url_row.pack(fill="x", pady=(6, 6))

        self.url_entry = ttk.Entry(url_row, textvariable=self.url_var)
        self.url_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.url_entry.bind("<Return>", lambda _e: self.on_analyze())

        self.paste_btn = ttk.Button(url_row, text="Colar", style="Secondary.TButton", command=self.on_paste)
        self.paste_btn.pack(side="left", padx=(0, 6))

        self.analyze_btn = ttk.Button(url_row, text="Analisar", style="Secondary.TButton", command=self.on_analyze)
        self.analyze_btn.pack(side="left")

        ttk.Label(url_card, textvariable=self.anime_info_var, style="Muted.TLabel").pack(anchor="w")

        # Options Card
        opt_card = tk.Frame(outer, bg=CARD_BG, padx=14, pady=12, highlightbackground=BORDER, highlightthickness=1)
        opt_card.pack(fill="x", pady=(0, 10))
        for col in (1, 3, 5):
            opt_card.columnconfigure(col, weight=1)

        ttk.Label(opt_card, text="Episodio(s):", style="Card.TLabel").grid(row=0, column=0, sticky="w", padx=(0, 6), pady=4)
        self.ep_entry = ttk.Entry(opt_card, textvariable=self.ep_var, width=14)
        self.ep_entry.grid(row=0, column=1, sticky="ew", padx=(0, 12), pady=4)

        self.all_chk = ttk.Checkbutton(
            opt_card,
            text="Baixar todos",
            variable=self.all_eps_var,
            style="Card.TCheckbutton",
            command=self._toggle_all_eps,
        )
        self.all_chk.grid(row=0, column=2, columnspan=2, sticky="w", padx=(0, 12), pady=4)

        ttk.Label(opt_card, text="Tipo:", style="Card.TLabel").grid(row=0, column=4, sticky="w", padx=(0, 6), pady=4)
        self.type_cb = ttk.Combobox(opt_card, textvariable=self.type_var, values=["sub", "dub"], state="readonly", width=10)
        self.type_cb.grid(row=0, column=5, sticky="ew", pady=4)

        ttk.Label(opt_card, text="Qualidade:", style="Card.TLabel").grid(row=1, column=0, sticky="w", padx=(0, 6), pady=4)
        self.quality_cb = ttk.Combobox(
            opt_card, textvariable=self.quality_var, values=["best", "1080", "720", "480", "360"], state="readonly", width=12
        )
        self.quality_cb.grid(row=1, column=1, sticky="ew", padx=(0, 12), pady=4)

        ttk.Label(opt_card, text="Audio:", style="Card.TLabel").grid(row=1, column=2, sticky="w", padx=(0, 6), pady=4)
        self.audio_cb = ttk.Combobox(
            opt_card, textvariable=self.audio_var, values=["Japanese", "Brazil", "English", "Spanish"], width=14
        )
        self.audio_cb.grid(row=1, column=3, sticky="ew", padx=(0, 12), pady=4)

        ttk.Label(opt_card, text="Servidor:", style="Card.TLabel").grid(row=1, column=4, sticky="w", padx=(0, 6), pady=4)
        self.server_cb = ttk.Combobox(
            opt_card, textvariable=self.server_var, values=["auto", "mul-aud", "vidplay", "datsav"], state="readonly", width=10
        )
        self.server_cb.grid(row=1, column=5, sticky="ew", pady=4)

        ttk.Label(opt_card, text="Legenda:", style="Card.TLabel").grid(row=2, column=0, sticky="w", padx=(0, 6), pady=4)
        self.sub_cb = ttk.Combobox(
            opt_card, textvariable=self.sub_var, values=["brazil", "por", "eng", "brazil,eng", "all", "none"], width=12
        )
        self.sub_cb.grid(row=2, column=1, sticky="ew", padx=(0, 12), pady=4)

        ttk.Checkbutton(
            opt_card,
            text="Embutir legenda no MP4",
            variable=self.embed_subs_var,
            style="Card.TCheckbutton",
        ).grid(row=2, column=2, columnspan=2, sticky="w", padx=(0, 12), pady=4)

        ttk.Checkbutton(
            opt_card,
            text="Sobrescrever",
            variable=self.overwrite_var,
            style="Card.TCheckbutton",
        ).grid(row=2, column=4, columnspan=2, sticky="w", pady=4)

        comp_row = tk.Frame(opt_card, bg=CARD_BG)
        comp_row.grid(row=3, column=0, columnspan=6, sticky="ew", pady=(6, 0))
        ttk.Checkbutton(
            comp_row,
            text="Compactar video:",
            variable=self.compress_enabled_var,
            style="Card.TCheckbutton",
            command=self._toggle_compress,
        ).pack(side="left", padx=(0, 8))

        self.compress_scale = tk.Scale(
            comp_row,
            from_=10,
            to=85,
            resolution=5,
            orient="horizontal",
            variable=self.compress_pct_var,
            showvalue=False,
            bg=CARD_BG,
            fg=FG,
            troughcolor=INPUT_BG,
            activebackground=ACCENT,
            highlightthickness=0,
            bd=0,
            sliderlength=18,
            command=lambda _v: self._update_compress_preview(),
        )
        self.compress_scale.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.compress_scale.configure(state="disabled")

        ttk.Label(comp_row, textvariable=self.compress_pct_label_var, style="Card.TLabel", width=5).pack(side="left")

        ttk.Label(opt_card, textvariable=self.compress_preview_var, style="Muted.TLabel").grid(
            row=4, column=0, columnspan=6, sticky="w", pady=(2, 0)
        )

        # Output folder row
        out_row = tk.Frame(opt_card, bg=CARD_BG)
        out_row.grid(row=5, column=0, columnspan=6, sticky="ew", pady=(8, 0))
        ttk.Label(out_row, text="Salvar em:", style="Card.TLabel").pack(side="left", padx=(0, 6))
        ttk.Entry(out_row, textvariable=self.out_var).pack(side="left", fill="x", expand=True, padx=(0, 6))
        ttk.Button(out_row, text="Escolher...", style="Secondary.TButton", command=self.on_browse).pack(side="left", padx=(0, 6))
        ttk.Button(out_row, text="Abrir pasta", style="Secondary.TButton", command=self.on_open_folder).pack(side="left")

        # Action + Progress Row
        act_row = tk.Frame(outer, bg=BG)
        act_row.pack(fill="x", pady=(2, 8))

        self.download_btn = ttk.Button(act_row, text="Baixar", style="Accent.TButton", command=self.on_download)
        self.download_btn.pack(side="left", padx=(0, 8))

        self.cancel_btn = ttk.Button(
            act_row, text="Cancelar", style="Secondary.TButton", command=self.on_cancel, state="disabled"
        )
        self.cancel_btn.pack(side="left")

        self.progress = ttk.Progressbar(act_row, mode="determinate", maximum=100)
        self.progress.pack(side="left", fill="x", expand=True, padx=(14, 0))

        ttk.Label(outer, textvariable=self.status_var, style="Subtitle.TLabel").pack(anchor="w", pady=(0, 6))

        # Log area
        log_frame = tk.Frame(outer, bg=CARD_BG, highlightbackground=BORDER, highlightthickness=1)
        log_frame.pack(fill="both", expand=True)

        self.log_text = tk.Text(
            log_frame,
            bg=CARD_BG,
            fg=FG,
            insertbackground=FG,
            relief="flat",
            font=("Consolas", 9),
            wrap="word",
            state="disabled",
            padx=10,
            pady=8,
        )
        scroll = ttk.Scrollbar(log_frame, orient="vertical", command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.log_text.pack(side="left", fill="both", expand=True)

    def _toggle_all_eps(self) -> None:
        self.ep_entry.configure(state="disabled" if self.all_eps_var.get() else "normal")

    def _toggle_compress(self) -> None:
        enabled = self.compress_enabled_var.get()
        self.compress_scale.configure(state="normal" if enabled else "disabled")
        self._update_compress_preview()

    def _update_compress_preview(self) -> None:
        pct = int(self.compress_pct_var.get())
        self.compress_pct_label_var.set(f"{pct}%")
        if not self.compress_enabled_var.get():
            if self.est_size_mb:
                self.compress_preview_var.set(
                    f"Sem compactacao: tamanho estimado ~{self.est_size_mb:.0f} MB (100% da qualidade original)."
                )
            else:
                self.compress_preview_var.set("Sem compactacao: mantem 100% da qualidade original.")
            return

        if pct <= 25:
            q_note = "Qualidade excelente (perda quase imperceptivel, mantem resolucao)"
        elif pct <= 45:
            q_note = "Boa qualidade (otima relacao entre tamanho e nitidez)"
        elif pct <= 65:
            q_note = "Qualidade media (reducao visivel em cenas rapidas, pode ir a 720p/540p)"
        else:
            q_note = "Alta compactacao (perda notavel de nitidez, reduz para 540p/480p)"

        if self.est_size_mb:
            target_mb = self.est_size_mb * (1.0 - pct / 100.0)
            size_note = f"~{self.est_size_mb:.0f} MB -> ~{target_mb:.0f} MB (-{pct}%)"
        else:
            ex_out = 500 * (1.0 - pct / 100.0)
            size_note = f"Reduz -{pct}% (ex.: 500 MB -> ~{ex_out:.0f} MB)"
        self.compress_preview_var.set(f"{size_note} | {q_note}")

    def _append_log(self, text: str) -> None:
        self.log_text.configure(state="normal")
        self.log_text.insert("end", text + "\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _set_busy(self, busy: bool, indeterminate: bool = False) -> None:
        self.is_busy = busy
        state_idle = "disabled" if busy else "normal"
        self.download_btn.configure(state=state_idle)
        self.analyze_btn.configure(state=state_idle)
        self.paste_btn.configure(state=state_idle)
        self.cancel_btn.configure(state="normal" if busy else "disabled")
        if busy and indeterminate:
            self.progress.configure(mode="indeterminate")
            self.progress.start(12)
        else:
            self.progress.stop()
            self.progress.configure(mode="determinate")
            if not busy:
                self.progress["value"] = 0

    def _drain_queue(self) -> None:
        try:
            while True:
                kind, payload = self.ui_queue.get_nowait()
                if kind == "log":
                    self._append_log(str(payload))
                elif kind == "progress":
                    pct, detail = payload  # type: ignore[misc]
                    if pct is None:
                        if str(self.progress.cget("mode")) != "indeterminate":
                            self.progress.configure(mode="indeterminate")
                            self.progress.start(12)
                    else:
                        if str(self.progress.cget("mode")) != "determinate":
                            self.progress.stop()
                            self.progress.configure(mode="determinate")
                        self.progress["value"] = max(0.0, min(100.0, float(pct)))
                    self.status_var.set(str(detail))
                elif kind == "summary":
                    self.anime_info_var.set(str(payload))
                elif kind == "analyzed":
                    info = payload  # type: ignore[assignment]
                    self.anime_info_var.set(info["summary"])
                    self.est_size_mb = info.get("est_size_mb")
                    self._update_compress_preview()
                    if info.get("default_ep") and not self.ep_var.get().strip():
                        self.ep_var.set(info["default_ep"])
                    if info.get("audios"):
                        self.audio_cb.configure(values=info["audios"])
                    self.status_var.set("Analise concluida. Pronto para baixar.")
                    self._set_busy(False)
                elif kind == "done":
                    self._set_busy(False)
                    self.progress["value"] = 100
                    self.status_var.set(str(payload))
                elif kind == "error":
                    self._set_busy(False)
                    self.status_var.set("Erro: " + str(payload))
                    messagebox.showerror("Universal Video Downloader", str(payload))
                elif kind == "cancelled":
                    self._set_busy(False)
                    self.status_var.set("Download cancelado.")
        except queue.Empty:
            pass
        self.root.after(80, self._drain_queue)

    def on_paste(self) -> None:
        try:
            clip = self.root.clipboard_get().strip()
        except tk.TclError:
            messagebox.showwarning("Video Downloader", "Area de transferencia vazia.")
            return
        if not clip:
            return
        self.url_var.set(clip)
        self.ep_var.set("")
        if clip.lower().startswith(("http://", "https://")):
            self.on_analyze()

    def on_browse(self) -> None:
        chosen = filedialog.askdirectory(initialdir=self.out_var.get() or str(Path.home()))
        if chosen:
            self.out_var.set(chosen)

    def on_open_folder(self) -> None:
        out = Path(self.out_var.get().strip() or (Path.home() / "Downloads" / "Videos"))
        out.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            os.startfile(str(out))  # type: ignore[attr-defined]

    def on_analyze(self) -> None:
        url = self.url_var.get().strip()
        if not url:
            messagebox.showwarning("Video Downloader", "Cole um link primeiro.")
            return
        if self.is_busy:
            return
        cancel_ev = threading.Event()
        self.active_ctx = dl.DownloadContext(
            on_log=lambda m: self.ui_queue.put(("log", m)),
            cancel_event=cancel_ev,
        )
        self._set_busy(True, indeterminate=True)
        self.status_var.set("Analisando link...")
        self.worker_thread = threading.Thread(
            target=self._analyze_worker,
            args=(url, self.active_ctx),
            daemon=True,
        )
        self.worker_thread.start()

    def _analyze_worker(self, url: str, ctx: dl.DownloadContext) -> None:
        try:
            info = universal_dl.analyze_any_url(url, ctx=ctx)
            self.ui_queue.put(("analyzed", info))
        except InterruptedError:
            self.ui_queue.put(("cancelled", None))
        except Exception as exc:
            self.ui_queue.put(("error", str(exc)))

    def on_download(self) -> None:
        url = self.url_var.get().strip()
        if not url:
            messagebox.showwarning("Video Downloader", "Cole um link primeiro.")
            return
        if self.is_busy:
            return

        cancel_ev = threading.Event()
        self.active_ctx = dl.DownloadContext(
            on_log=lambda m: self.ui_queue.put(("log", m)),
            on_progress=lambda pct, txt: self.ui_queue.put(("progress", (pct, txt))),
            cancel_event=cancel_ev,
        )
        self._set_busy(True, indeterminate=True)
        self.status_var.set("Iniciando download...")
        self.worker_thread = threading.Thread(
            target=self._download_worker,
            args=(url, self.active_ctx),
            daemon=True,
        )
        self.worker_thread.start()

    def _download_worker(self, url: str, ctx: dl.DownloadContext) -> None:
        try:
            dl.check_dependencies()
            out_dir = Path(self.out_var.get().strip() or (Path.home() / "Downloads" / "Videos"))
            comp_pct = float(self.compress_pct_var.get()) if self.compress_enabled_var.get() else None
            raw_audio = self.audio_var.get().strip()
            audio_pref = None if raw_audio in ("", "padrao") else raw_audio

            if not universal_dl.is_aniwaves_url(url):
                self.ui_queue.put(("summary", "Baixando via motor universal..."))
                final_file = universal_dl.download_any_url(
                    url=url,
                    out_dir=out_dir,
                    quality=self.quality_var.get(),
                    audio_pref=audio_pref,
                    sub_spec=self.sub_var.get().strip() or "none",
                    embed_subs=self.embed_subs_var.get(),
                    fragments=4,
                    overwrite=self.overwrite_var.get(),
                    max_size_mb=None,
                    ctx=ctx,
                    compress_pct=comp_pct,
                )
                self.ui_queue.put(("done", f"Concluido! Salvo em {final_file}"))
                return

            ctx.log(f"[info] Lendo {url} ...")
            origin, anime_id, anime_title, url_ep_slug = dl.parse_watch_page(url)
            episodes = dl.fetch_episodes(origin, anime_id, referer=url)

            ep_spec = self.ep_var.get().strip() or None
            dl_all = self.all_eps_var.get()
            target_eps = dl.select_episodes(episodes, ep_spec, dl_all, url_ep_slug)
            if not target_eps:
                if len(episodes) == 1:
                    target_eps = episodes
                else:
                    raise RuntimeError(
                        f"Este link tem {len(episodes)} episodios ({episodes[0].num} a {episodes[-1].num}). "
                        "Informe o episodio (ex: 1 ou 1-5) ou marque 'Baixar todos'."
                    )

            args = argparse.Namespace(
                url=url,
                ep=ep_spec,
                all=dl_all,
                type=self.type_var.get(),
                server=self.server_var.get(),
                quality=self.quality_var.get(),
                audio=audio_pref,
                sub=self.sub_var.get().strip() or "none",
                embed_subs=self.embed_subs_var.get(),
                out=str(out_dir),
                fragments=4,
                max_size_mb=None,
                compress_pct=comp_pct,
                overwrite=self.overwrite_var.get(),
                list=False,
            )

            self.ui_queue.put(("summary", f"{anime_title} — baixando {len(target_eps)} episodio(s)..."))

            for idx, ep in enumerate(target_eps, start=1):
                ctx.check_cancelled()
                ctx.log(f"\n[{idx}/{len(target_eps)}] Preparando episodio {ep.num}...")
                dl.download_episode(origin, anime_title, ep, url, args, ctx=ctx)

            self.ui_queue.put(("done", f"Concluido! {len(target_eps)} episodio(s) salvo(s) em {args.out}"))
        except InterruptedError:
            self.ui_queue.put(("log", "[cancelado] Operacao interrompida pelo usuario."))
            self.ui_queue.put(("cancelled", None))
        except Exception as exc:
            self.ui_queue.put(("log", f"[erro] {exc}"))
            self.ui_queue.put(("error", str(exc)))

    def on_cancel(self) -> None:
        if self.active_ctx:
            self.status_var.set("Cancelando...")
            self.active_ctx.cancel()


def main() -> int:
    root = tk.Tk()
    VideoDownloaderApp(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
