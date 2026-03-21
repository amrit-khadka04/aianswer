"""
Overlay UI for AI Interview Assistant.

Key feature: the window is INVISIBLE during screen sharing / recording
but fully visible on the physical monitor.

This is achieved via the Windows API call:
    SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)
which requires Windows 10 version 2004 (build 19041) or later.
"""

import ctypes
import ctypes.wintypes
import platform
import sys
import tkinter as tk
from datetime import datetime
from tkinter import messagebox, scrolledtext, ttk

# ---------------------------------------------------------------------------
# Windows constants
# ---------------------------------------------------------------------------
WDA_NONE = 0x00000000
WDA_EXCLUDEFROMCAPTURE = 0x00000011   # invisible in screen capture / share
_GA_ROOT = 2                          # GetAncestor flag: walk to root window


# ---------------------------------------------------------------------------
# Module-level helper: apply screen-capture exclusion to any tkinter widget
# ---------------------------------------------------------------------------

def _exclude_from_capture(widget: tk.BaseWidget) -> bool:
    """
    Apply WDA_EXCLUDEFROMCAPTURE to *widget* so it is invisible in any screen
    capture / recording tool (Google Meet, Microsoft Teams, OBS, etc.).

    Returns True on success, False otherwise.

    Important: tkinter's winfo_id() returns the handle of an *inner* child
    window, not the real Win32 top-level window.  SetWindowDisplayAffinity
    requires a top-level handle, so we use GetAncestor(GA_ROOT) to walk up
    to the true root HWND before calling the API.
    """
    if platform.system() != "Windows":
        return False

    try:
        user32 = ctypes.windll.user32

        # Set proper argument / return types for correctness.
        user32.GetAncestor.argtypes = [ctypes.wintypes.HWND, ctypes.wintypes.UINT]
        user32.GetAncestor.restype  = ctypes.wintypes.HWND
        user32.SetWindowDisplayAffinity.argtypes = [
            ctypes.wintypes.HWND, ctypes.wintypes.DWORD
        ]
        user32.SetWindowDisplayAffinity.restype = ctypes.wintypes.BOOL

        widget.update()          # ensure the HWND has been allocated
        inner_hwnd = widget.winfo_id()

        # Walk up to the actual Win32 top-level window.
        top_hwnd = user32.GetAncestor(inner_hwnd, _GA_ROOT)
        hwnd = top_hwnd if top_hwnd else inner_hwnd

        return bool(user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE))
    except Exception as exc:
        print(f"[UI] _exclude_from_capture: {exc}")
        return False


# ---------------------------------------------------------------------------
# Draggable frameless window mixin
# ---------------------------------------------------------------------------

class _DraggableMixin:
    """Enables dragging a frameless (overrideredirect) window."""

    def _bind_drag(self, widget):
        widget.bind("<Button-1>", self._drag_start)
        widget.bind("<B1-Motion>", self._drag_move)

    def _drag_start(self, event):
        self._drag_x = event.x
        self._drag_y = event.y

    def _drag_move(self, event):
        x = self.winfo_x() + event.x - self._drag_x
        y = self.winfo_y() + event.y - self._drag_y
        self.geometry(f"+{x}+{y}")


# ---------------------------------------------------------------------------
# Settings dialog
# ---------------------------------------------------------------------------

class SettingsDialog(tk.Toplevel):
    """Modal settings dialog."""

    _BG = "#1a1a2e"
    _ENTRY_BG = "#16213e"
    _FG = "#e2e8f0"
    _MUTED = "#94a3b8"

    def __init__(self, parent, config):
        super().__init__(parent)
        self.config_obj = config
        self.result = False

        self.title("Settings – AI Interview Assistant")
        self.configure(bg=self._BG)
        self.resizable(False, False)
        self.geometry(f"460x430+{parent.winfo_x() + 40}+{parent.winfo_y() + 40}")
        self.transient(parent)
        self.grab_set()

        self._build_ui()

        # Hide from screen capture so settings (including API key) are not
        # visible when the user shares their screen.
        _exclude_from_capture(self)

    # ------------------------------------------------------------------

    def _lbl(self, parent, text):
        return tk.Label(parent, text=text, font=("Segoe UI", 9, "bold"),
                        fg=self._MUTED, bg=self._BG, anchor="w")

    def _entry(self, parent, var, show=None):
        e = tk.Entry(parent, textvariable=var, font=("Segoe UI", 10),
                     fg=self._FG, bg=self._ENTRY_BG,
                     insertbackground="white", relief="flat", bd=6)
        if show:
            e.configure(show=show)
        return e

    def _combo(self, parent, var, values):
        style = ttk.Style()
        style.theme_use("default")
        style.configure("Dark.TCombobox",
                        fieldbackground=self._ENTRY_BG,
                        background=self._ENTRY_BG,
                        foreground=self._FG,
                        selectbackground=self._ENTRY_BG,
                        selectforeground=self._FG)
        c = ttk.Combobox(parent, textvariable=var, values=values,
                         state="readonly", style="Dark.TCombobox")
        return c

    # ------------------------------------------------------------------

    def _build_ui(self):
        tk.Label(self, text="⚙  Settings", font=("Segoe UI", 13, "bold"),
                 fg=self._FG, bg=self._BG).pack(pady=(16, 8))

        frm = tk.Frame(self, bg=self._BG)
        frm.pack(fill="both", expand=True, padx=22)

        # --- API key ---------------------------------------------------
        self._lbl(frm, "Groq API Key:").pack(fill="x", pady=(8, 2))

        key_row = tk.Frame(frm, bg=self._ENTRY_BG, bd=1, relief="flat")
        key_row.pack(fill="x")

        self._api_key_var = tk.StringVar(value=self.config_obj.get("groq_api_key", ""))
        self._key_entry = tk.Entry(
            key_row, textvariable=self._api_key_var,
            font=("Segoe UI", 10), fg=self._FG, bg=self._ENTRY_BG,
            insertbackground="white", relief="flat", bd=6, show="*",
        )
        self._key_entry.pack(side="left", fill="x", expand=True)

        show_var = tk.BooleanVar(value=False)

        def _toggle_show():
            self._key_entry.configure(show="" if show_var.get() else "*")

        tk.Checkbutton(key_row, text="Show", variable=show_var,
                       command=_toggle_show, fg=self._MUTED, bg=self._ENTRY_BG,
                       activebackground=self._ENTRY_BG,
                       selectcolor=self._ENTRY_BG, relief="flat").pack(side="right", padx=6)

        tk.Label(frm, text="  Get your free key at https://console.groq.com",
                 font=("Segoe UI", 8), fg="#60a5fa", bg=self._BG).pack(anchor="w")

        # --- LLM model ------------------------------------------------
        self._lbl(frm, "LLM Model:").pack(fill="x", pady=(12, 2))
        self._llm_var = tk.StringVar(value=self.config_obj.get("llm_model"))
        self._combo(frm, self._llm_var, [
            "llama-3.3-70b-versatile",
            "llama3-8b-8192",
            "llama3-70b-8192",
            "mixtral-8x7b-32768",
        ]).pack(fill="x")

        # --- Whisper model --------------------------------------------
        self._lbl(frm, "Whisper Model:").pack(fill="x", pady=(12, 2))
        self._whisper_var = tk.StringVar(value=self.config_obj.get("whisper_model"))
        self._combo(frm, self._whisper_var, [
            "whisper-large-v3",
            "whisper-large-v3-turbo",
        ]).pack(fill="x")

        # --- Audio source ---------------------------------------------
        self._lbl(frm, "Audio Source:").pack(fill="x", pady=(12, 2))
        self._src_var = tk.StringVar(value=self.config_obj.get("audio_source", "loopback"))
        self._combo(frm, self._src_var, [
            "loopback",
            "both",
            "microphone",
        ]).pack(fill="x")
        tk.Label(frm,
                 text="  'loopback' captures system audio only (interviewer's voice – recommended)",
                 font=("Segoe UI", 8), fg=self._MUTED, bg=self._BG).pack(anchor="w")

        # --- Chunk duration -------------------------------------------
        self._lbl(frm, "Max Audio Chunk Duration (seconds):").pack(fill="x", pady=(12, 2))
        self._chunk_var = tk.IntVar(value=self.config_obj.get("chunk_duration", 15))
        row = tk.Frame(frm, bg=self._BG)
        row.pack(fill="x")
        tk.Scale(row, from_=5, to=30, orient="horizontal",
                 variable=self._chunk_var,
                 bg=self._BG, fg=self._FG,
                 troughcolor="#2d3748", highlightthickness=0,
                 sliderlength=15).pack(side="left", fill="x", expand=True)
        tk.Label(row, textvariable=self._chunk_var, width=3,
                 font=("Segoe UI", 10), fg=self._FG, bg=self._BG).pack(side="left")

        # --- Silence duration -----------------------------------------
        self._lbl(frm, "Silence Duration (seconds — pause that marks end of sentence):").pack(
            fill="x", pady=(12, 2))
        self._silence_dur_var = tk.DoubleVar(
            value=self.config_obj.get("silence_duration", 1.5))
        row2 = tk.Frame(frm, bg=self._BG)
        row2.pack(fill="x")
        tk.Scale(row2, from_=0.5, to=3.0, resolution=0.1, orient="horizontal",
                 variable=self._silence_dur_var,
                 bg=self._BG, fg=self._FG,
                 troughcolor="#2d3748", highlightthickness=0,
                 sliderlength=15).pack(side="left", fill="x", expand=True)
        tk.Label(row2, textvariable=self._silence_dur_var, width=4,
                 font=("Segoe UI", 10), fg=self._FG, bg=self._BG).pack(side="left")

        # --- Buttons --------------------------------------------------
        btn_frm = tk.Frame(self, bg=self._BG)
        btn_frm.pack(fill="x", padx=22, pady=16)

        tk.Button(btn_frm, text="✕  Cancel",
                  font=("Segoe UI", 9), fg=self._FG, bg="#2d3748",
                  activebackground="#4a5568", relief="flat",
                  padx=14, pady=8, cursor="hand2",
                  command=self.destroy).pack(side="right")

        tk.Button(btn_frm, text="✓  Save",
                  font=("Segoe UI", 9, "bold"), fg="white", bg="#10b981",
                  activebackground="#059669", relief="flat",
                  padx=14, pady=8, cursor="hand2",
                  command=self._save).pack(side="right", padx=(0, 8))

    def _save(self):
        key = self._api_key_var.get().strip()
        if not key:
            messagebox.showwarning("API Key Required",
                                   "Please enter your Groq API key.", parent=self)
            return
        self.config_obj.set("groq_api_key", key)
        self.config_obj.set("llm_model", self._llm_var.get())
        self.config_obj.set("whisper_model", self._whisper_var.get())
        self.config_obj.set("audio_source", self._src_var.get())
        self.config_obj.set("chunk_duration", self._chunk_var.get())
        self.config_obj.set("silence_duration", round(self._silence_dur_var.get(), 1))
        self.result = True
        self.destroy()


# ---------------------------------------------------------------------------
# Main overlay window
# ---------------------------------------------------------------------------

class OverlayWindow(tk.Tk, _DraggableMixin):
    """
    Dark, always-on-top, frameless overlay.

    Invisible during screen sharing – SetWindowDisplayAffinity is applied
    after the window is fully realised so only the physical monitor shows it.
    """

    # Colour palette
    _BG       = "#0a0d14"
    _TITLE_BG = "#13172a"
    _BAR_BG   = "#13172a"
    _CONTENT_BG = "#0d1117"
    _HIST_BG  = "#080b10"
    _FG       = "#e2e8f0"
    _MUTED    = "#8b949e"
    _Q_COLOR  = "#fbbf24"   # amber  – question text
    _A_COLOR  = "#34d399"   # emerald – answer text
    _S_COLOR  = "#60a5fa"   # blue   – status text
    _ACCENT   = "#6366f1"   # indigo – accent

    _HISTORY_DIVIDER = "──────────────────────────"

    def __init__(self, config, on_start, on_stop, on_settings):
        super().__init__()
        self._cfg = config
        self._on_start_cb = on_start
        self._on_stop_cb = on_stop
        self._on_settings_cb = on_settings
        self.is_running = False

        # Track the last displayed Q/A to detect when the question changes
        self._last_question: str = ""
        self._last_answer: str = ""

        self._setup_window()
        self._build_ui()
        self._apply_capture_exclusion()

    # ------------------------------------------------------------------
    # Window setup
    # ------------------------------------------------------------------

    def _setup_window(self):
        self.title("AI Interview Assistant")
        self.overrideredirect(True)           # frameless

        w = self._cfg.get("window_width", 560)
        h = self._cfg.get("window_height", 540)
        x = self._cfg.get("window_x", 50)
        y = self._cfg.get("window_y", 50)
        self.geometry(f"{w}x{h}+{x}+{y}")

        self.configure(bg=self._BG)
        self.wm_attributes("-topmost", True)
        self.wm_attributes("-alpha", self._cfg.get("window_alpha", 0.90))
        self.minsize(420, 320)

    def _apply_capture_exclusion(self):
        """
        Make the window invisible in screen captures / screen sharing.

        Delegates to _exclude_from_capture() which uses GetAncestor to
        obtain the true Win32 top-level HWND before calling
        SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE).

        Requires Windows 10 version 2004 (build 19041) or later.
        On older Windows or non-Windows platforms a warning is shown.
        """
        if platform.system() != "Windows":
            self._set_status("ℹ Screen-capture exclusion requires Windows 10 2004+",
                             self._MUTED)
            return

        ok = _exclude_from_capture(self)
        if ok:
            self._set_status("🔒 Invisible to screen capture – visible only on your monitor",
                             "#a3e635")
        else:
            err = ctypes.GetLastError()
            self._set_status(
                f"⚠ Screen-capture protection unavailable (Win10 2004+ required, err={err})",
                "#f59e0b",
            )

        # Re-apply whenever the window is restored from minimized state,
        # since some Windows versions re-create the top-level HWND on deiconify.
        self.bind("<Map>", lambda _e: _exclude_from_capture(self), add="+")

    # ------------------------------------------------------------------
    # Widget construction
    # ------------------------------------------------------------------

    def _build_ui(self):
        # ── Title bar ─────────────────────────────────────────────────
        title_bar = tk.Frame(self, bg=self._TITLE_BG, height=40)
        title_bar.pack(fill="x")
        title_bar.pack_propagate(False)

        icon_lbl = tk.Label(title_bar, text="🤖  AI Interview Assistant",
                            font=("Segoe UI", 10, "bold"),
                            fg=self._FG, bg=self._TITLE_BG)
        icon_lbl.pack(side="left", padx=14)

        self._bind_drag(title_bar)
        self._bind_drag(icon_lbl)

        # Window control buttons
        ctrl_btns = tk.Frame(title_bar, bg=self._TITLE_BG)
        ctrl_btns.pack(side="right", padx=6)

        self._settings_btn = self._icon_btn(ctrl_btns, "⚙", self._on_settings_cb)
        self._settings_btn.pack(side="left", padx=2)

        self._icon_btn(ctrl_btns, "─", self.iconify).pack(side="left", padx=2)
        self._icon_btn(ctrl_btns, "✕", self._on_close,
                       hover_bg="#c0392b").pack(side="left", padx=2)

        # ── Thin divider ──────────────────────────────────────────────
        tk.Frame(self, bg="#1e2a42", height=1).pack(fill="x")

        # ── Status bar ───────────────────────────────────────────────
        status_bar = tk.Frame(self, bg=self._BAR_BG, height=30)
        status_bar.pack(fill="x")
        status_bar.pack_propagate(False)

        self._status_lbl = tk.Label(
            status_bar, text="⏸  Ready – press ▶ Start to begin",
            font=("Segoe UI", 8), fg=self._S_COLOR, bg=self._BAR_BG, padx=10,
        )
        self._status_lbl.pack(side="left", pady=4)

        # ── Control bar (packed before the expanding middle so it is
        #    always visible at the bottom of the window) ────────────────
        # With side="bottom", widgets stack upward, so the border frame
        # is packed after ctrl to sit directly above the buttons.
        ctrl = tk.Frame(self, bg=self._BAR_BG)
        ctrl.pack(fill="x", side="bottom")

        tk.Frame(self, bg="#1e2a42", height=1).pack(fill="x", side="bottom")

        bs = {"font": ("Segoe UI", 9), "relief": "flat",
              "cursor": "hand2", "padx": 12, "pady": 7, "bd": 0}

        self._start_btn = tk.Button(
            ctrl, text="▶  Start", fg="white", bg="#10b981",
            activebackground="#059669", command=self._on_start, **bs,
        )
        self._start_btn.pack(side="left", padx=(10, 4), pady=6)

        self._stop_btn = tk.Button(
            ctrl, text="⏹  Stop", fg="white", bg="#ef4444",
            activebackground="#dc2626", command=self._on_stop,
            state="disabled", **bs,
        )
        self._stop_btn.pack(side="left", padx=4, pady=6)

        tk.Button(ctrl, text="🗑  Clear", fg=self._FG, bg="#21262d",
                  activebackground="#30363d", command=self._on_clear, **bs,
                  ).pack(side="left", padx=4, pady=6)

        # Opacity slider
        op_frame = tk.Frame(ctrl, bg=self._BAR_BG)
        op_frame.pack(side="right", padx=10, pady=4)

        tk.Label(op_frame, text="Opacity:", font=("Segoe UI", 8),
                 fg=self._MUTED, bg=self._BAR_BG).pack(side="left")

        self._alpha_var = tk.DoubleVar(value=self._cfg.get("window_alpha", 0.90))
        tk.Scale(op_frame, from_=0.3, to=1.0, resolution=0.05,
                 orient="horizontal", variable=self._alpha_var,
                 bg=self._BAR_BG, fg=self._FG,
                 troughcolor="#30363d", highlightthickness=0,
                 sliderlength=14, length=80,
                 command=self._on_opacity).pack(side="left")

        # ── Main content area ─────────────────────────────────────────
        self._middle = tk.Frame(self, bg=self._BG)
        self._middle.pack(fill="both", expand=True)

        # Upper section: current Q/A ───────────────────────────────────
        upper = tk.Frame(self._middle, bg=self._BG)
        upper.pack(fill="both", expand=True)

        content = tk.Frame(upper, bg=self._BG)
        content.pack(fill="both", expand=True, padx=12, pady=(8, 4))

        # Question section
        q_hdr = tk.Frame(content, bg=self._BG)
        q_hdr.pack(fill="x", pady=(0, 2))
        tk.Label(q_hdr, text="❓", font=("Segoe UI", 9),
                 fg=self._Q_COLOR, bg=self._BG).pack(side="left")
        tk.Label(q_hdr, text=" CURRENT QUESTION:",
                 font=("Segoe UI", 8, "bold"),
                 fg=self._MUTED, bg=self._BG).pack(side="left")

        self._q_var = tk.StringVar(value="Listening for question…")
        tk.Label(content, textvariable=self._q_var,
                 font=("Segoe UI", 10, "italic"),
                 fg=self._Q_COLOR, bg=self._BG,
                 wraplength=520, justify="left", anchor="w").pack(fill="x", pady=(0, 6))

        tk.Frame(content, bg="#1e2a42", height=1).pack(fill="x")

        # Answer section
        a_hdr = tk.Frame(content, bg=self._BG)
        a_hdr.pack(fill="x", pady=(6, 2))
        tk.Label(a_hdr, text="💡", font=("Segoe UI", 9),
                 fg=self._A_COLOR, bg=self._BG).pack(side="left")
        tk.Label(a_hdr, text=" SUGGESTED ANSWER:",
                 font=("Segoe UI", 8, "bold"),
                 fg=self._MUTED, bg=self._BG).pack(side="left")

        # Answer box with scrollbar
        ans_frame = tk.Frame(content, bg=self._CONTENT_BG, bd=1, relief="flat")
        ans_frame.pack(fill="both", expand=True)

        ans_scroll = tk.Scrollbar(ans_frame, orient="vertical",
                                  bg="#21262d", troughcolor="#161b22",
                                  relief="flat", width=8)
        ans_scroll.pack(side="right", fill="y")

        self._answer_box = tk.Text(
            ans_frame,
            font=("Segoe UI", 10),
            fg=self._A_COLOR, bg=self._CONTENT_BG,
            insertbackground=self._A_COLOR,
            selectbackground="#21262d",
            relief="flat", bd=0,
            padx=10, pady=8,
            state="disabled",
            wrap="word",
            height=7,
            yscrollcommand=ans_scroll.set,
        )
        self._answer_box.pack(side="left", fill="both", expand=True)
        ans_scroll.config(command=self._answer_box.yview)

        # ── Conversation History panel ────────────────────────────────
        tk.Frame(self._middle, bg="#1e2a42", height=1).pack(fill="x")

        hist_header = tk.Frame(self._middle, bg=self._HIST_BG, height=24)
        hist_header.pack(fill="x")
        hist_header.pack_propagate(False)

        tk.Label(hist_header, text="📜  CONVERSATION HISTORY",
                 font=("Segoe UI", 8, "bold"),
                 fg=self._MUTED, bg=self._HIST_BG).pack(side="left", padx=10, pady=3)

        self._hist_count_var = tk.StringVar(value="0 exchanges")
        tk.Label(hist_header, textvariable=self._hist_count_var,
                 font=("Segoe UI", 7),
                 fg="#4b5563", bg=self._HIST_BG).pack(side="right", padx=10, pady=3)

        hist_body = tk.Frame(self._middle, bg=self._HIST_BG)
        hist_body.pack(fill="x")

        hist_scroll = tk.Scrollbar(hist_body, orient="vertical",
                                   bg="#21262d", troughcolor="#0a0d14",
                                   relief="flat", width=8)
        hist_scroll.pack(side="right", fill="y")

        self._history_box = tk.Text(
            hist_body,
            font=("Segoe UI", 8),
            fg=self._MUTED, bg=self._HIST_BG,
            relief="flat", bd=0,
            padx=10, pady=4,
            state="disabled",
            height=5,
            wrap="word",
            yscrollcommand=hist_scroll.set,
            spacing1=2, spacing3=2,
        )
        self._history_box.pack(side="left", fill="both", expand=True)
        hist_scroll.config(command=self._history_box.yview)

        # Configure text tags for history formatting
        self._history_box.tag_configure(
            "ts_tag", foreground="#3b4e6b",
            font=("Segoe UI", 7))
        self._history_box.tag_configure(
            "q_tag", foreground="#d4a017",
            font=("Segoe UI", 8, "bold"))
        self._history_box.tag_configure(
            "a_tag", foreground="#2ecc71",
            font=("Segoe UI", 8))
        self._history_box.tag_configure(
            "div_tag", foreground="#1e2a42",
            font=("Segoe UI", 6))

        self._history_count = 0

    # ------------------------------------------------------------------
    # Helper widget factories
    # ------------------------------------------------------------------

    def _icon_btn(self, parent, text, cmd, hover_bg="#30363d"):
        btn = tk.Button(parent, text=text, font=("Segoe UI", 11),
                        fg=self._FG, bg=self._TITLE_BG,
                        activeforeground="white", activebackground=hover_bg,
                        bd=0, relief="flat", cursor="hand2", width=3,
                        command=cmd)
        btn.bind("<Enter>", lambda _: btn.configure(bg=hover_bg))
        btn.bind("<Leave>", lambda _: btn.configure(bg=self._TITLE_BG))
        return btn

    # ------------------------------------------------------------------
    # Event handlers
    # ------------------------------------------------------------------

    def _on_start(self):
        if not self._cfg.get("groq_api_key"):
            messagebox.showwarning(
                "API Key Required",
                "Please open Settings (⚙) and enter your Groq API key first.",
            )
            self._on_settings_cb()
            return
        self.is_running = True
        self._start_btn.configure(state="disabled")
        self._stop_btn.configure(state="normal")
        self._set_status("🎙  Recording and analysing…", "#f87171")
        self._on_start_cb()

    def _on_stop(self):
        self.is_running = False
        self._start_btn.configure(state="normal")
        self._stop_btn.configure(state="disabled")
        self._set_status("⏸  Stopped", self._S_COLOR)
        self._on_stop_cb()

    def _on_clear(self):
        self._q_var.set("Listening for question…")
        self._ui_answer("")
        self._ui_history_clear()
        self._last_question = ""
        self._last_answer = ""

    def _on_settings_cb_wrap(self):
        self._on_settings_cb()

    def _on_opacity(self, val):
        alpha = float(val)
        self.wm_attributes("-alpha", alpha)
        self._cfg.set("window_alpha", alpha)

    def _on_close(self):
        self._cfg.set("window_x", self.winfo_x())
        self._cfg.set("window_y", self.winfo_y())
        self._cfg.set("window_width", self.winfo_width())
        self._cfg.set("window_height", self.winfo_height())
        self._on_stop_cb()
        self.destroy()

    # ------------------------------------------------------------------
    # Thread-safe UI update helpers
    # ------------------------------------------------------------------

    def _set_status(self, text, color=None):
        def _do():
            self._status_lbl.configure(text=text)
            if color:
                self._status_lbl.configure(fg=color)
        self.after(0, _do)

    def _ui_q(self, text):
        self.after(0, lambda: self._q_var.set(text))

    def _ui_answer(self, text):
        def _do():
            self._answer_box.configure(state="normal")
            self._answer_box.delete("1.0", "end")
            if text:
                self._answer_box.insert("1.0", text)
                self._answer_box.see("1.0")
            self._answer_box.configure(state="disabled")
        self.after(0, _do)

    def _ui_history_clear(self):
        def _do():
            self._history_box.configure(state="normal")
            self._history_box.delete("1.0", "end")
            self._history_box.configure(state="disabled")
            self._history_count = 0
            self._hist_count_var.set("0 exchanges")
        self.after(0, _do)

    def _append_qa_to_history(self, question: str, answer: str):
        """Append a Q/A pair to the scrollable history panel (thread-safe)."""
        ts = datetime.now().strftime("%H:%M")

        def _do():
            self._history_box.configure(state="normal")

            # Add a divider between entries
            if self._history_box.get("1.0", "end").strip():
                self._history_box.insert("end",
                                         f"\n{self._HISTORY_DIVIDER}\n",
                                         "div_tag")

            self._history_box.insert("end", f"[{ts}] ", "ts_tag")
            self._history_box.insert("end", f"❓  {question}\n", "q_tag")
            self._history_box.insert("end", f"      💡  {answer}\n", "a_tag")

            self._history_box.see("end")
            self._history_box.configure(state="disabled")

            self._history_count += 1
            n = self._history_count
            self._hist_count_var.set(f"{n} exchange" if n == 1 else f"{n} exchanges")

        self.after(0, _do)

    # ------------------------------------------------------------------
    # Public API (called from main controller)
    # ------------------------------------------------------------------

    def update_display(self, question: str, answer: str):
        """Update current Q/A display and append to history when Q changes."""
        if not question or not answer:
            return

        # Append the *previous* Q/A to history when the question changes
        if (self._last_question
                and self._last_answer
                and question != self._last_question):
            self._append_qa_to_history(self._last_question, self._last_answer)

        self._last_question = question
        self._last_answer = answer

        self._ui_q(question)
        self._ui_answer(answer)

    def append_transcript(self, text: str):
        """Append a raw transcript line to the history panel (thread-safe)."""
        def _do():
            self._history_box.configure(state="normal")
            self._history_box.insert("end", f"  🎙  {text}\n", "ts_tag")
            self._history_box.see("end")
            self._history_box.configure(state="disabled")
        self.after(0, _do)

    def set_status(self, text: str, color: str = None):
        self._set_status(text, color or self._S_COLOR)

    def show_error(self, message: str):
        self._set_status(f"❌  {message}", "#f87171")
