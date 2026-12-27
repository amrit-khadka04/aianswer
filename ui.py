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
_GWL_EXSTYLE = -20
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_APPWINDOW = 0x00040000
_WS_EX_NOACTIVATE = 0x08000000
_SWP_NOMOVE = 0x0002
_SWP_NOSIZE = 0x0001
_SWP_NOACTIVATE = 0x0010
_SWP_FRAMECHANGED = 0x0020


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
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.GetAncestor.argtypes = [ctypes.wintypes.HWND, ctypes.wintypes.UINT]
        user32.GetAncestor.restype = ctypes.wintypes.HWND
        user32.SetWindowDisplayAffinity.argtypes = [
            ctypes.wintypes.HWND, ctypes.wintypes.DWORD
        ]
        user32.SetWindowDisplayAffinity.restype = ctypes.wintypes.BOOL

        widget.update()
        inner_hwnd = widget.winfo_id()
        top_hwnd = user32.GetAncestor(inner_hwnd, _GA_ROOT)
        hwnd = top_hwnd if top_hwnd else inner_hwnd
        return bool(user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE))
    except Exception as exc:
        print(f"[UI] _exclude_from_capture: {exc}")
        return False


def _hide_from_taskbar(widget: tk.BaseWidget) -> bool:
    """Keep the overlay out of the taskbar and from taking focus."""
    if platform.system() != "Windows":
        return False

    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        # Obtain the HWND before mapping the window so it cannot activate first.
        inner_hwnd = widget.winfo_id()
        user32.GetAncestor.argtypes = [ctypes.wintypes.HWND, ctypes.wintypes.UINT]
        user32.GetAncestor.restype = ctypes.wintypes.HWND
        hwnd = user32.GetAncestor(inner_hwnd, _GA_ROOT) or inner_hwnd

        get_style = user32.GetWindowLongPtrW
        set_style = user32.SetWindowLongPtrW
        get_style.argtypes = [ctypes.wintypes.HWND, ctypes.c_int]
        get_style.restype = ctypes.c_ssize_t
        set_style.argtypes = [ctypes.wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
        set_style.restype = ctypes.c_ssize_t

        style = get_style(hwnd, _GWL_EXSTYLE)
        style = ((style | _WS_EX_TOOLWINDOW | _WS_EX_NOACTIVATE)
                 & ~_WS_EX_APPWINDOW)
        ctypes.set_last_error(0)
        set_style(hwnd, _GWL_EXSTYLE, style)
        if ctypes.get_last_error():
            return False

        user32.SetWindowPos.argtypes = [
            ctypes.wintypes.HWND, ctypes.wintypes.HWND,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ctypes.wintypes.UINT,
        ]
        user32.SetWindowPos.restype = ctypes.wintypes.BOOL
        return bool(user32.SetWindowPos(
            hwnd, 0, 0, 0, 0, 0,
            _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOACTIVATE | _SWP_FRAMECHANGED,
        ))
    except Exception as exc:
        print(f"[UI] _hide_from_taskbar: {exc}")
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

    _BG = "#09111f"
    _ENTRY_BG = "#101d31"
    _FG = "#f4f7fe"
    _MUTED = "#b8c7dc"

    def __init__(self, parent, config):
        super().__init__(parent)
        self.config_obj = config
        self.result = False

        self.title("Settings – AI Interview Assistant")
        self.configure(bg=self._BG)
        self.resizable(False, False)
        # We only specify position, not size, so the dialog auto-sizes to fit all its contents
        self.geometry(f"+{parent.winfo_x() + 40}+{parent.winfo_y() + 40}")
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
            "llama-3.1-8b-instant",
            "openai/gpt-oss-20b",
            "openai/gpt-oss-120b",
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

        tk.Label(frm,
                 text="  Changing the audio source takes effect after Stop and Start.",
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
        tk.Label(frm,
                 text="  Splits audio for transcription; the full scenario is kept across chunks.",
                 font=("Segoe UI", 8), fg=self._MUTED, bg=self._BG).pack(anchor="w")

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

        # --- Automatic answer delay -----------------------------------
        self._lbl(frm, "Wait after speech before answering (seconds):").pack(
            fill="x", pady=(12, 2))
        self._answer_pause_var = tk.DoubleVar(
            value=self.config_obj.get("answer_pause_duration", 3.0))
        answer_row = tk.Frame(frm, bg=self._BG)
        answer_row.pack(fill="x")
        tk.Scale(answer_row, from_=1.5, to=10.0, resolution=0.5,
                 orient="horizontal", variable=self._answer_pause_var,
                 bg=self._BG, fg=self._FG,
                 troughcolor="#2d3748", highlightthickness=0,
                 sliderlength=15).pack(side="left", fill="x", expand=True)
        tk.Label(answer_row, textvariable=self._answer_pause_var, width=4,
                 font=("Segoe UI", 10), fg=self._FG, bg=self._BG).pack(side="left")
        tk.Label(frm,
                 text="  For longer pauses, use Hold scenario and click Answer now when finished.",
                 font=("Segoe UI", 8), fg=self._MUTED, bg=self._BG).pack(anchor="w")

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
        self.config_obj.set("answer_pause_duration", round(self._answer_pause_var.get(), 1))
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
    _BG = "#070b14"
    _TITLE_BG = "#0d1728"
    _BAR_BG = "#101d31"
    _CONTENT_BG = "#111e33"
    _HIST_BG = "#091321"
    _FG = "#f4f7fe"
    _MUTED = "#b2c2d8"
    _Q_COLOR = "#ffd166"
    _A_COLOR = "#70e6b1"
    _S_COLOR = "#63c5ff"
    _ACCENT = "#3b9eff"
    _BORDER = "#2a3b58"
    _SURFACE = "#111c2e"

    _HISTORY_DIVIDER = "──────────────────────────"

    def __init__(self, config, on_start, on_stop, on_settings, on_test=None,
                 on_hold_scenario=None, on_answer_now=None, on_clear=None,
                 test_mode=False):
        super().__init__()
        self._cfg = config
        self._allow_start_without_key = test_mode
        self._on_start_cb = on_start
        self._on_stop_cb = on_stop
        self._on_settings_cb = on_settings
        self._on_test_cb = on_test
        self._on_hold_scenario_cb = on_hold_scenario
        self._on_answer_now_cb = on_answer_now
        self._on_clear_cb = on_clear
        self.is_running = False

        # Track the last displayed Q/A to detect when the question changes
        self._last_question: str = ""
        self._last_answer: str = ""

        self._setup_window()
        self.bind("<Map>", lambda _event: _hide_from_taskbar(self), add="+")
        _hide_from_taskbar(self)
        self._build_ui()
        self._apply_capture_exclusion()

    # ------------------------------------------------------------------
    # Window setup
    # ------------------------------------------------------------------

    def _setup_window(self):
        self.title("AI Interview Assistant")
        # Keep the custom content bar, but retain the native frame so the
        # window can be resized from its edges and corners.
        self.overrideredirect(False)
        self.resizable(True, True)

        w = self._cfg.get("window_width", 560)
        h = self._cfg.get("window_height", 540)
        x = self._cfg.get("window_x", 50)
        y = self._cfg.get("window_y", 50)
        self.geometry(f"{w}x{h}+{x}+{y}")

        self.configure(bg=self._BG)
        self.wm_attributes("-topmost", True)
        self.wm_attributes("-alpha", self._cfg.get("window_alpha", 0.90))
        self.minsize(820, 520)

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
            err = ctypes.get_last_error()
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
        title_bar = tk.Frame(self, bg=self._TITLE_BG, height=54)
        title_bar.pack(fill="x")
        title_bar.pack_propagate(False)

        tk.Frame(title_bar, bg=self._ACCENT, width=4).pack(side="left", fill="y")
        brand = tk.Frame(title_bar, bg=self._TITLE_BG)
        brand.pack(side="left", fill="y", padx=14)
        icon_lbl = tk.Label(brand, text="AI INTERVIEW ASSISTANT",
                    font=("Bahnschrift SemiBold", 12),
                    fg=self._FG, bg=self._TITLE_BG, anchor="w")
        icon_lbl.pack(anchor="w", pady=(8, 0))
        subtitle_lbl = tk.Label(brand, text="LIVE ASSISTANCE CONSOLE",
                    font=("Cascadia Mono", 8, "bold"),
                    fg=self._S_COLOR, bg=self._TITLE_BG, anchor="w")
        subtitle_lbl.pack(anchor="w")

        self._bind_drag(title_bar)
        self._bind_drag(brand)
        self._bind_drag(icon_lbl)
        self._bind_drag(subtitle_lbl)

        # Window control buttons
        ctrl_btns = tk.Frame(title_bar, bg=self._TITLE_BG)
        ctrl_btns.pack(side="right", padx=6)

        tk.Label(title_bar, text="PRIVATE OVERLAY", font=("Cascadia Mono", 8, "bold"),
             fg="#8ce8c2", bg="#123b35", padx=9, pady=4).pack(side="right", padx=10)

        self._settings_btn = self._icon_btn(ctrl_btns, "⚙", self._on_settings_cb)
        self._settings_btn.pack(side="left", padx=2)

        self._icon_btn(ctrl_btns, "─", self.iconify).pack(side="left", padx=2)
        self._icon_btn(ctrl_btns, "✕", self._on_close,
                       hover_bg="#c0392b").pack(side="left", padx=2)

        # ── Thin divider ──────────────────────────────────────────────
        tk.Frame(self, bg=self._BORDER, height=1).pack(fill="x")

        # ── Status bar ───────────────────────────────────────────────
        status_bar = tk.Frame(self, bg=self._BAR_BG, height=38)
        status_bar.pack(fill="x")
        status_bar.pack_propagate(False)

        self._status_dot = tk.Label(status_bar, text="●", font=("Segoe UI", 11),
                                    fg=self._S_COLOR, bg=self._BAR_BG)
        self._status_dot.pack(side="left", padx=(14, 5), pady=7)
        self._status_lbl = tk.Label(
            status_bar, text="⏸  Ready – press ▶ Start to begin",
            font=("Cascadia Mono", 9), fg=self._S_COLOR, bg=self._BAR_BG,
            anchor="w",
        )
        self._status_lbl.pack(side="left", fill="x", expand=True, pady=7)
        tk.Label(status_bar, text="STATUS", font=("Cascadia Mono", 8, "bold"),
                 fg=self._MUTED, bg=self._BAR_BG).pack(side="right", padx=14)

        # ── Control bar (packed before the expanding middle so it is
        #    always visible at the bottom of the window) ────────────────
        # With side="bottom", widgets stack upward, so the border frame
        # is packed after ctrl to sit directly above the buttons.
        ctrl = tk.Frame(self, bg=self._BAR_BG)
        ctrl.pack(fill="x", side="bottom")

        tk.Frame(self, bg=self._BORDER, height=1).pack(fill="x", side="bottom")

        bs = {"font": ("Bahnschrift SemiBold", 10), "relief": "flat",
              "cursor": "hand2", "padx": 14, "pady": 8, "bd": 0,
              "activeforeground": "white", "disabledforeground": "#71829a"}

        self._start_btn = tk.Button(
            ctrl, text="▶  START", fg="white", bg="#00a878",
            activebackground="#008c65", command=self._on_start, **bs,
        )
        self._start_btn.pack(side="left", padx=(14, 4), pady=8)

        self._test_btn = tk.Button(
            ctrl, text="TEST", fg=self._FG, bg="#254664",
            activebackground="#2d5a82", command=self._on_test, **bs,
        )
        self._test_btn.pack(side="left", padx=4, pady=8)

        self._stop_btn = tk.Button(
            ctrl, text="■  STOP", fg="white", bg="#d94c5b",
            activebackground="#b93d4a", command=self._on_stop,
            state="disabled", **bs,
        )
        self._stop_btn.pack(side="left", padx=4, pady=8)

        tk.Button(ctrl, text="CLEAR", fg=self._FG, bg="#1a2a3e",
                  activebackground="#263b55", command=self._on_clear, **bs,
                  ).pack(side="left", padx=4, pady=8)

        # Opacity slider
        op_frame = tk.Frame(ctrl, bg=self._BAR_BG)
        op_frame.pack(side="right", padx=14, pady=7)

        tk.Label(op_frame, text="DISPLAY", font=("Cascadia Mono", 8, "bold"),
                 fg=self._MUTED, bg=self._BAR_BG).pack(side="left")

        self._alpha_var = tk.DoubleVar(value=self._cfg.get("window_alpha", 0.90))
        tk.Scale(op_frame, from_=0.3, to=1.0, resolution=0.05,
                 orient="horizontal", variable=self._alpha_var,
                 bg=self._BAR_BG, fg=self._FG,
                 troughcolor="#263b55", highlightthickness=0,
                 sliderlength=16, length=96,
                 command=self._on_opacity).pack(side="left")

        # Keep long scenarios together until the user requests an answer.
        scenario_ctrl = tk.Frame(self, bg=self._BAR_BG)
        scenario_ctrl.pack(fill="x", side="bottom")
        self._hold_scenario_var = tk.BooleanVar(value=False)
        self._hold_scenario_btn = tk.Checkbutton(
            scenario_ctrl, text="Hold scenario", variable=self._hold_scenario_var,
            command=self._on_hold_scenario, state="disabled",
            font=("Bahnschrift SemiBold", 10), fg=self._FG, bg=self._BAR_BG,
            activeforeground=self._FG, activebackground=self._BAR_BG,
            selectcolor=self._SURFACE, cursor="hand2",
        )
        self._hold_scenario_btn.pack(side="left", padx=(14, 6), pady=7)
        self._answer_now_btn = tk.Button(
            scenario_ctrl, text="ANSWER NOW", fg="white", bg=self._ACCENT,
            activebackground="#197ddf", command=self._on_answer_now,
            state="disabled", **bs,
        )
        self._answer_now_btn.pack(side="left", padx=4, pady=6)
        self._scenario_hint = tk.Label(
            scenario_ctrl, text="Hold for long questions; answer when finished.",
            font=("Segoe UI", 9), fg=self._MUTED, bg=self._BAR_BG,
        )
        self._scenario_hint.pack(side="left", padx=12)

        # ── Main content area ─────────────────────────────────────────
        self._middle = tk.Frame(self, bg=self._BG)
        self._middle.pack(fill="both", expand=True)

        # Keep history beside the answer so it remains visible while new
        # interview questions and answers are being processed.
        panels = tk.Frame(self._middle, bg=self._BG)
        panels.pack(fill="both", expand=True)

        hist_panel = tk.Frame(panels, bg=self._HIST_BG, width=310)
        hist_panel.pack(side="left", fill="y")
        hist_panel.pack_propagate(False)

        tk.Frame(panels, bg=self._BORDER, width=1).pack(side="left", fill="y")

        # Current question and answer section
        upper = tk.Frame(panels, bg=self._BG)
        upper.pack(side="left", fill="both", expand=True)

        content = tk.Frame(upper, bg=self._BG)
        content.pack(fill="both", expand=True, padx=16, pady=(14, 10))

        # Question section
        q_hdr = tk.Frame(content, bg=self._SURFACE)
        q_hdr.pack(fill="x")
        tk.Label(q_hdr, text="01 // CURRENT QUESTION",
                 font=("Cascadia Mono", 9, "bold"),
                 fg=self._Q_COLOR, bg=self._SURFACE).pack(side="left", padx=12, pady=7)

        self._q_var = tk.StringVar(value="Listening for question…")
        self._question_box = scrolledtext.ScrolledText(
            content, font=("Segoe UI Semibold", 11),
            fg="#fff0bd", bg=self._SURFACE, relief="flat", bd=0,
            wrap="word", width=46, height=4, state="disabled", padx=12, pady=9,
            highlightthickness=1, highlightbackground=self._BORDER,
            highlightcolor=self._Q_COLOR, selectbackground="#314766",
        )
        self._question_box.pack(fill="x", pady=(0, 12))
        self._q_var.trace_add("write", self._refresh_question)
        self._refresh_question()

        # Answer section
        a_hdr = tk.Frame(content, bg=self._CONTENT_BG)
        a_hdr.pack(fill="x")
        tk.Label(a_hdr, text="02 // SUGGESTED ANSWER",
                 font=("Cascadia Mono", 9, "bold"),
                 fg=self._A_COLOR, bg=self._CONTENT_BG).pack(side="left", padx=12, pady=7)

        # Answer box with scrollbar
        ans_frame = tk.Frame(content, bg=self._BORDER, bd=0, relief="flat")
        ans_frame.pack(fill="both", expand=True, pady=(0, 2))

        ans_scroll = tk.Scrollbar(ans_frame, orient="vertical",
                                  bg="#385170", troughcolor=self._CONTENT_BG,
                                  relief="flat", width=10)
        ans_scroll.pack(side="right", fill="y", padx=(0, 1), pady=1)

        self._answer_box = tk.Text(
            ans_frame,
            font=("Segoe UI", 11),
            fg="#effff7", bg=self._CONTENT_BG,
            insertbackground=self._A_COLOR,
            selectbackground="#314766",
            relief="flat", bd=0,
            padx=14, pady=12,
            state="disabled",
            wrap="word",
            width=46,
            height=8,
            yscrollcommand=ans_scroll.set,
        )
        self._answer_box.pack(side="left", fill="both", expand=True, padx=1, pady=1)
        ans_scroll.config(command=self._answer_box.yview)

        # ── Conversation History panel ────────────────────────────────
        hist_header = tk.Frame(hist_panel, bg="#0e1b2d", height=42)
        hist_header.pack(fill="x")
        hist_header.pack_propagate(False)

        tk.Label(hist_header, text="ACTIVITY LOG",
                 font=("Cascadia Mono", 9, "bold"),
                 fg=self._S_COLOR, bg="#0e1b2d").pack(side="left", padx=12, pady=10)

        self._hist_count_var = tk.StringVar(value="0 exchanges")
        tk.Label(hist_header, textvariable=self._hist_count_var,
                 font=("Cascadia Mono", 8),
                 fg="#9db0c9", bg="#0e1b2d").pack(side="right", padx=12, pady=10)

        hist_body = tk.Frame(hist_panel, bg=self._HIST_BG)
        hist_body.pack(fill="both", expand=True)

        hist_scroll = tk.Scrollbar(hist_body, orient="vertical",
                                   bg="#385170", troughcolor=self._HIST_BG,
                                   relief="flat", width=10)
        hist_scroll.pack(side="right", fill="y", padx=(0, 1), pady=1)

        self._history_box = tk.Text(
            hist_body,
            font=("Segoe UI", 10),
            fg="#c8d5e8", bg=self._HIST_BG,
            relief="flat", bd=0,
            padx=12, pady=10,
            state="disabled",
            height=10,
            wrap="word",
            yscrollcommand=hist_scroll.set,
            spacing1=2, spacing3=2,
        )
        self._history_box.pack(side="left", fill="both", expand=True)
        hist_scroll.config(command=self._history_box.yview)

        # Configure text tags for history formatting
        self._history_box.tag_configure(
            "ts_tag", foreground="#8ca3c2",
            font=("Cascadia Mono", 8))
        self._history_box.tag_configure(
            "q_tag", foreground="#ffe08a",
            font=("Segoe UI Semibold", 10))
        self._history_box.tag_configure(
            "a_tag", foreground="#9af0c7",
            font=("Segoe UI", 10))
        self._history_box.tag_configure(
            "div_tag", foreground="#46627f",
            font=("Cascadia Mono", 8))

        self._history_count = 0

    # ------------------------------------------------------------------
    # Helper widget factories
    # ------------------------------------------------------------------

    def _icon_btn(self, parent, text, cmd, hover_bg="#30363d"):
        btn = tk.Button(parent, text=text, font=("Segoe UI Symbol", 11, "bold"),
                        fg=self._FG, bg=self._TITLE_BG,
                        activeforeground="white", activebackground=hover_bg,
                        bd=0, relief="flat", cursor="hand2", width=3,
                        padx=3, pady=5,
                        command=cmd)
        btn.bind("<Enter>", lambda _: btn.configure(bg=hover_bg))
        btn.bind("<Leave>", lambda _: btn.configure(bg=self._TITLE_BG))
        return btn

    # ------------------------------------------------------------------
    # Event handlers
    # ------------------------------------------------------------------

    def _on_start(self):
        if not self._allow_start_without_key and not self._cfg.get("groq_api_key"):
            messagebox.showwarning(
                "API Key Required",
                "Please open Settings (⚙) and enter your Groq API key first.",
            )
            self._on_settings_cb()
            return
        self.is_running = True
        self._start_btn.configure(state="disabled")
        self._stop_btn.configure(state="normal")
        self._hold_scenario_btn.configure(
            state="normal" if self._on_hold_scenario_cb else "disabled")
        self._answer_now_btn.configure(
            state="normal" if self._on_answer_now_cb else "disabled")
        self._set_status("🎙  Recording and analysing…", "#f87171")
        self._on_start_cb()

    def _on_test(self):
        if self.is_running or not self._on_test_cb:
            return
        self._on_clear()
        self.is_running = True
        self._start_btn.configure(state="disabled")
        self._test_btn.configure(state="disabled")
        self._stop_btn.configure(state="normal")
        self._hold_scenario_btn.configure(
            state="normal" if self._on_hold_scenario_cb else "disabled")
        self._answer_now_btn.configure(
            state="normal" if self._on_answer_now_cb else "disabled")
        self._set_status("🧪  Starting local test – no audio or network used", "#a78bfa")
        self._on_test_cb()

    def _on_stop(self):
        self.is_running = False
        self._start_btn.configure(state="normal")
        self._test_btn.configure(state="normal")
        self._stop_btn.configure(state="disabled")
        self._hold_scenario_btn.configure(state="disabled")
        self._answer_now_btn.configure(state="disabled")
        self._set_status("⏸  Stopped", self._S_COLOR)
        self._on_stop_cb()

    def _on_hold_scenario(self):
        if not self.is_running or not self._on_hold_scenario_cb:
            return
        holding = self._hold_scenario_var.get()
        self._scenario_hint.configure(
            text=("Holding: click Answer now when the scenario is complete."
                  if holding else "Hold for long questions; answer when finished."),
            fg=self._Q_COLOR if holding else self._MUTED,
        )
        self._on_hold_scenario_cb(holding)

    def _on_answer_now(self):
        if self.is_running and self._on_answer_now_cb:
            self._on_answer_now_cb()

    def _on_clear(self):
        self._q_var.set("Listening for question…")
        self._ui_answer("")
        self._ui_history_clear()
        self._last_question = ""
        self._last_answer = ""
        if self._on_clear_cb:
            self._on_clear_cb()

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
                self._status_dot.configure(fg=color)
        self.after(0, _do)

    def _refresh_question(self, *_args):
        """Keep lengthy scenarios scrollable without displacing the answer."""
        self._question_box.configure(state="normal")
        self._question_box.delete("1.0", "end")
        self._question_box.insert("1.0", self._q_var.get())
        self._question_box.see("1.0")
        self._question_box.configure(state="disabled")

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
