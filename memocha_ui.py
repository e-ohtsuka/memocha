"""MemoCha's lightweight, dependency-free Tk UI components.

Widgets are event-driven. No animation, polling, or network work happens here.
"""
from __future__ import annotations

import tkinter as tk
from typing import Callable

import json
from pathlib import Path


def load_theme(path: Path | None = None) -> dict:
    """Load the exported GUI theme (never evaluates or executes JSON values).

    The colored sticky-note paper remains independent of this control-panel theme.
    Missing/invalid optional theme data falls back to safe defaults.
    """
    source = path or Path(__file__).with_name('design_theme.json')
    try:
        payload = json.loads(source.read_text(encoding='utf-8-sig'))
        if payload.get('schema_version') != 1:
            return {}
        return payload
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


_THEME = load_theme()
_C = _THEME.get('colors', {})
_O = _THEME.get('options', {})
if not isinstance(_C, dict):
    _C = {}
if not isinstance(_O, dict):
    _O = {}

def _hex(name: str, fallback: str) -> str:
    value = _C.get(name)
    return value if isinstance(value, str) and len(value) == 7 and value[0] == '#' and all(c in '0123456789abcdefABCDEF' for c in value[1:]) else fallback

FONT = _O.get('font_family', 'Yu Gothic UI') if isinstance(_O.get('font_family', 'Yu Gothic UI'), str) else 'Yu Gothic UI'
INK = _hex('text', '#F2F2F2')
MUTED = _hex('muted', '#BDBDBD')
BG = _hex('background', '#242424')
CARD = _hex('surface', '#363636')
SURFACE_ALT = _hex('surface_alt', '#484848')
BORDER = _hex('border', '#595959')
NAVY = CARD
BLUE = _hex('accent', '#008080')
HOVER = _hex('accent_hover', '#3471B8')
FIELD = _hex('field_background', '#303030')
SELECTION = _hex('selection', '#345C84')
DANGER = _hex('danger', '#BE5057')


def ui_font(size: int, weight: str = 'normal') -> tuple[str, int, str]:
    # Use one family for the entire control panel and avoid tiny, thin labels.
    return (FONT, max(10, size), weight)


def action_button(parent, text: str, command: Callable, primary: bool = False,
                  danger: bool = False, **pack_kwargs) -> tk.Button:
    base = NAVY if primary else CARD
    fg = '#FFFFFF' if primary else (DANGER if danger else INK)
    active = HOVER if primary else SURFACE_ALT
    button = tk.Button(parent, text=text, command=command, relief='flat', bd=0,
                       highlightthickness=1, highlightbackground=NAVY if primary else BORDER,
                       font=ui_font(10, 'bold' if primary else 'normal'),
                       bg=base, fg=fg, activebackground=active,
                       activeforeground='#FFFFFF' if primary else fg,
                       cursor='hand2', padx=15, pady=9)
    if pack_kwargs:
        button.pack(**pack_kwargs)
    return button


def field(parent: tk.Widget, value: tk.StringVar, secret: bool = False) -> tk.Entry:
    entry = tk.Entry(parent, textvariable=value, font=ui_font(10), relief='flat', bd=0,
                     bg=FIELD, fg=INK, insertbackground=INK,
                     highlightthickness=1, highlightbackground=BORDER,
                     highlightcolor=BLUE, show='●' if secret else '')
    entry.configure(width=38)
    return entry


def section(parent: tk.Widget, title: str, subtitle: str = '') -> tk.Frame:
    frame = tk.Frame(parent, bg=CARD, highlightthickness=1, highlightbackground=BORDER,
                     padx=17, pady=12)
    tk.Label(frame, text=title, bg=CARD, fg=INK, font=ui_font(11,'bold')).pack(anchor='w')
    if subtitle:
        tk.Label(frame, text=subtitle, bg=CARD, fg=MUTED, font=ui_font(9),
                 justify='left', wraplength=520).pack(anchor='w', pady=(4,8))
    return frame


class ToggleRow(tk.Frame):
    """An accessible checkmark toggle; no platform-dependent X glyphs."""
    def __init__(self, parent: tk.Widget, text: str, variable: tk.BooleanVar,
                 description: str = '', **kwargs):
        super().__init__(parent, bg=CARD, **kwargs)
        self.variable = variable
        self.disabled = False
        left = tk.Frame(self, bg=CARD)
        left.pack(side='left', fill='x', expand=True)
        self.title_label = tk.Label(left, text=text, bg=CARD, fg=INK, font=ui_font(10),
                                    anchor='w')
        self.title_label.pack(anchor='w')
        if description:
            tk.Label(left, text=description, bg=CARD, fg=MUTED, font=ui_font(9),
                     justify='left', anchor='w', wraplength=440).pack(anchor='w', pady=(3,0))
        self.switch = tk.Canvas(self, width=52, height=27, bg=CARD, bd=0,
                                highlightthickness=0, cursor='hand2')
        self.switch.pack(side='right', padx=(12,0))
        for widget in (self, left, self.title_label, self.switch):
            widget.bind('<Button-1>', self.toggle)
        self._trace = self.variable.trace_add('write', self._redraw)
        self._redraw()

    def destroy(self) -> None:
        # ダイアログを閉じた後にTcl側からこの行が参照されないよう監視を解除する。
        self.variable.trace_remove('write', self._trace)
        super().destroy()

    def toggle(self, _event=None) -> None:
        if not self.disabled:
            self.variable.set(not self.variable.get())

    def _redraw(self, *_args) -> None:
        if not self.switch.winfo_exists():
            return
        self.switch.delete('all')
        selected = self.variable.get()
        color = BLUE if selected else BORDER
        self.switch.create_oval(1,3,22,24,fill=color,outline=color)
        self.switch.create_rectangle(11,3,40,24,fill=color,outline=color)
        self.switch.create_oval(30,3,51,24,fill=color,outline=color)
        x = 37 if selected else 15
        self.switch.create_oval(x-10,4,x+10,23,fill='white',outline='white')
        if selected:
            self.switch.create_text(x,13,text='✓',font=ui_font(9,'bold'),fill=BLUE)


class ChoiceRow(tk.Frame):
    """Radio option with a clear checkmark in the selected state."""
    def __init__(self, parent: tk.Widget, label: str, variable: tk.StringVar, value: str):
        super().__init__(parent, bg=CARD, cursor='hand2', padx=1, pady=4)
        self.variable, self.value = variable, value
        self.mark = tk.Label(self, width=2, text='', bg=CARD, fg=BLUE,
                             font=ui_font(11, 'bold'))
        self.mark.pack(side='left', padx=(0,7))
        self.caption = tk.Label(self, text=label, bg=CARD, fg=INK, font=ui_font(10),
                                cursor='hand2')
        self.caption.pack(side='left')
        for w in (self, self.mark, self.caption):
            w.bind('<Button-1>', self.select)
        self._trace = self.variable.trace_add('write', self._refresh)
        self._refresh()

    def destroy(self) -> None:
        self.variable.trace_remove('write', self._trace)
        super().destroy()

    def select(self, _event=None):
        self.variable.set(self.value)

    def _refresh(self, *_):
        self.mark.configure(text='✓' if self.variable.get()==self.value else '○')


class ModernDialog(tk.Toplevel):
    """WM-owned modal. Native Windows stacking is intentional and reliable.

    The content uses MemoCha's custom theme. Only the title-bar frame is left
    to Windows so the settings window cannot become inaccessible behind its
    owner. No topmost polling or timer is used.
    """
    def __init__(self, parent: tk.Misc, title: str, caption: str,
                 width: int = 640, height: int = 600, *,
                 return_to: 'ModernDialog | None' = None):
        super().__init__(parent)
        self._parent = parent
        self._return_to = return_to
        # Keep only one settings page visible at a time. Nested pages return
        # to the previous page on close without competing for Z-order.
        if return_to is not None and return_to.winfo_exists():
            try:
                return_to.grab_release()
            except tk.TclError:
                pass
            return_to.withdraw()
        self.title('MemoCha | ' + title)
        self.configure(bg=BORDER)
        # Do NOT use overrideredirect for settings. On Windows it bypasses
        # normal owner/owned-window ordering and can trap a modal behind the
        # management window while grab_set prevents interacting with it.
        # Dimensions are specified in 96-DPI logical px. Keep them legible
        # after native-DPI activation, without extending off the screen.
        from memocha_dpi import to_device
        scale = getattr(parent, 'dpi_scale', 1.0)
        width = min(to_device(width, scale), max(360, self.winfo_screenwidth() - 48))
        height = min(to_device(height, scale), max(360, self.winfo_screenheight() - 72))
        x = max(0, parent.winfo_rootx() + max(0,(parent.winfo_width()-width)//2))
        y = max(0, min(parent.winfo_rooty() + to_device(40, scale),
                        self.winfo_screenheight() - height - 12))
        self.geometry(f'{width}x{height}+{x}+{y}')
        self.minsize(min(width, to_device(560, scale)), min(height, to_device(460, scale)))
        self.transient(parent)
        self.body = tk.Frame(self, bg=BG, padx=20, pady=17)
        self.body.pack(side='top', fill='both', expand=True, padx=1, pady=(0,1))
        self.bar = tk.Frame(self, bg=NAVY, padx=18, pady=13)
        self.bar.pack(side='top', fill='x', before=self.body, padx=1, pady=(1,0))
        heading = tk.Frame(self.bar, bg=NAVY)
        heading.pack(side='left', fill='x', expand=True)
        tk.Label(heading, text=title, bg=NAVY, fg=INK,
                 font=ui_font(14,'bold')).pack(anchor='w')
        tk.Label(heading, text=caption, bg=NAVY, fg=MUTED,
                 font=ui_font(9)).pack(anchor='w', pady=(2,0))
        close = tk.Button(self.bar, text='閉じる  ×', command=self.close,
                          bg=NAVY, fg=INK, activebackground=SURFACE_ALT,
                          activeforeground=INK, font=ui_font(9),
                          bd=0, highlightthickness=0, cursor='hand2', padx=8)
        close.pack(side='right')
        self._origin = None
        for w in (self.bar, heading):
            w.bind('<ButtonPress-1>', self._start_move)
            w.bind('<B1-Motion>', self._move)
        self.bind('<Escape>', lambda _e: self.close())
        self.protocol('WM_DELETE_WINDOW', self.close)
        if hasattr(parent,'grab_current') and parent.grab_current() is parent:
            parent.grab_release()
        self.grab_set()
        # Native owner relationship holds this window above the manager.
        # _present is one shot, not a polling timer or permanent topmost.
        self.after_idle(self._present)

    def _present(self) -> None:
        if not self.winfo_exists():
            return
        try:
            self.lift(self._parent)
            self.focus_force()
            # Windows' default titlebar can use the dark color scheme, without
            # replacing the window manager or requiring a third-party module.
            if self.tk.call('tk', 'windowingsystem') == 'win32':
                try:
                    import ctypes
                    from ctypes import wintypes
                    dark = ctypes.c_int(1)
                    # wm frame is the decorated top-level HWND, unlike the
                    # Tk child window returned by winfo_id on some versions.
                    hwnd = int(str(self.tk.call('wm', 'frame', self._w)), 0)
                    dwm = ctypes.windll.dwmapi.DwmSetWindowAttribute
                    dwm.argtypes = (wintypes.HWND, wintypes.DWORD,
                                    ctypes.c_void_p, wintypes.DWORD)
                    dwm.restype = ctypes.c_long
                    dwm(wintypes.HWND(hwnd), 20,
                        ctypes.byref(dark), ctypes.sizeof(dark))
                except (AttributeError, OSError, ValueError):
                    pass
        except tk.TclError:
            pass

    def _start_move(self, e):
        self._origin = (e.x_root-self.winfo_x(), e.y_root-self.winfo_y())

    def _move(self, e):
        if self._origin:
            self.geometry(f'+{e.x_root-self._origin[0]}+{e.y_root-self._origin[1]}')

    def footer(self) -> tk.Frame:
        frame = tk.Frame(self.body, bg=BG)
        frame.pack(side='bottom', fill='x', pady=(12,0))
        return frame

    def close(self) -> None:
        parent = self._parent
        try:
            self.grab_release()
        except tk.TclError:
            pass
        self.destroy()
        previous = self._return_to
        if previous is not None and previous.winfo_exists():
            previous.deiconify()
            previous.lift()
            try:
                previous.grab_set()
                previous.focus_force()
            except tk.TclError:
                pass
        elif parent.winfo_exists():
            # The top-level settings page is owned by the Tk root (manager),
            # not necessarily by another Toplevel.
            try:
                if parent.state() == 'normal':
                    parent.lift()
                    parent.focus_set()
            except tk.TclError:
                pass


class NotePopupMenu(tk.Toplevel):
    """A non-native context menu; colors expand in place on demand."""
    def __init__(self, owner: tk.Toplevel, colors: dict, current: str,
                 choose_color: Callable[[str],None], actions: list[tuple[str,str,Callable]]):
        super().__init__(owner)
        self.owner = owner
        self.withdraw()
        self.overrideredirect(True)
        self.configure(bg=BORDER)
        self._colors = colors
        self._color_action = choose_color
        self._actions = actions
        self._colors_open = False
        self.width=250
        self.inner=tk.Frame(self, bg=CARD, bd=0)
        self.inner.pack(fill='both', expand=True, padx=1, pady=1)
        tk.Label(self.inner, text='付箋の操作', bg=CARD, fg=MUTED,
                 font=ui_font(9,'bold'), padx=15, pady=9, anchor='w').pack(fill='x')
        self._divider()
        for label, symbol, callback in actions:
            if label == '---':
                self._divider()
            else:
                self._item(label, symbol, callback, danger='ゴミ箱' in label)
        self._divider()
        self._item('背景色を変更', '◉', self._toggle_colors)
        self.palette = tk.Frame(self.inner, bg=CARD, padx=12, pady=9)
        for idx,(name,(bg,_accent)) in enumerate(colors.items()):
            tile=tk.Frame(self.palette,bg=CARD)
            tile.grid(row=idx//5, column=idx%5, padx=6,pady=5)
            color=tk.Canvas(tile, width=28,height=28,bg=CARD,
                            bd=0, highlightthickness=0,cursor='hand2')
            color.pack()
            color.create_oval(3,3,25,25,fill=bg,outline=INK if name==current else BORDER,width=2 if name==current else 1)
            color.bind('<Button-1>',lambda _e,n=name:self._choose(n))
            # A text label is available via the operating system's widget name.
            color.configure(takefocus=True)
        self.bind('<Escape>',lambda _e:self.close())
        self.bind('<ButtonPress-1>',self._dismiss_outside, add='+')
        self.bind('<FocusOut>',self._lost_focus, add='+')
        self.protocol('WM_DELETE_WINDOW',self.close)

    def _divider(self):
        tk.Frame(self.inner,bg=BORDER,height=1).pack(fill='x',padx=11,pady=4)

    def _item(self, text: str, icon: str, callback: Callable, danger=False):
        fg=DANGER if danger else INK
        row=tk.Frame(self.inner,bg=CARD,cursor='hand2',height=37)
        row.pack(fill='x',padx=5)
        row.pack_propagate(False)
        glyph=tk.Label(row,text=icon,width=3,anchor='center',bg=CARD,fg=fg,font=ui_font(12))
        glyph.pack(side='left',padx=(6,3))
        caption=tk.Label(row,text=text,anchor='w',bg=CARD,fg=fg,font=ui_font(10),cursor='hand2')
        caption.pack(side='left',fill='x',expand=True)
        if text=='背景色を変更':
            tk.Label(row,text='▾',bg=CARD,fg=MUTED,font=ui_font(10)).pack(side='right',padx=10)
        def hover(on):
            color=SURFACE_ALT if on else CARD
            for widget in (row,glyph,caption):widget.configure(bg=color)
        for w in (row,glyph,caption):
            w.bind('<Enter>',lambda _e:hover(True))
            w.bind('<Leave>',lambda _e:hover(False))
            w.bind('<Button-1>',lambda _e:self._invoke(callback))

    def _invoke(self, callback):
        if getattr(callback, '__name__', '') != '_toggle_colors':
            self.close()
        callback()

    def _toggle_colors(self):
        self._colors_open=not self._colors_open
        if self._colors_open:
            self.palette.pack(fill='x')
        else:
            self.palette.pack_forget()
        self._position(self.winfo_x(),self.winfo_y())

    def _choose(self,name):
        self.close()
        self._color_action(name)

    def _position(self,x,y):
        self.update_idletasks()
        w=max(self.width,self.winfo_reqwidth())
        h=self.winfo_reqheight()
        screen_w=self.winfo_screenwidth()
        screen_h=self.winfo_screenheight()
        x=max(0,min(x,screen_w-w-6))
        y=max(0,min(y,screen_h-h-6))
        self.geometry(f'{w}x{h}+{x}+{y}')

    def show(self,x:int,y:int):
        self._position(x,y)
        self.deiconify()
        self.lift()
        self.focus_force()
        try:self.grab_set()
        except tk.TclError:pass

    def _dismiss_outside(self,e):
        x,y=e.x_root,e.y_root
        if not(self.winfo_rootx() <= x < self.winfo_rootx()+self.winfo_width() and
               self.winfo_rooty() <= y < self.winfo_rooty()+self.winfo_height()):
            self.close()

    def _lost_focus(self,_e):
        self.after_idle(self._check_focus)

    def _check_focus(self):
        if self.winfo_exists():
            focused=self.focus_displayof()
            if focused is None or not str(focused).startswith(str(self)):
                self.close()

    def close(self):
        try:self.grab_release()
        except tk.TclError:pass
        try:self.destroy()
        except tk.TclError:pass


def pin_photo(master, level: int, size: int = 31):
    """Antialiased gray-rim pin, white/blue/red filling, scaled once at creation."""
    from PIL import Image, ImageDraw, ImageTk
    scale = 4
    image = Image.new('RGBA', (size*scale,size*scale), (0,0,0,0))
    pen = ImageDraw.Draw(image)
    # Asymmetric diagonal pushpin; the same geometry for all three levels.
    coords = [(46,8),(51,6),(56,11),(71,26),(74,31),(72,36),(67,39),
              (62,38),(53,47),(49,64),(46,68),(41,64),(31,54),
              (11,74),(6,75),(4,71),(5,66),(25,47),(14,37),
              (12,32),(16,28),(34,24)]
    coords = [((x-1)*(size-2)*scale/76+scale, (y-2)*(size-2)*scale/76+scale) for x,y in coords]
    xy=[(int(x),int(y)) for x,y in coords]
    outline=max(2,round(size*0.115))*scale
    fill={0:'#FFFFFF',1:'#2F85E8',2:'#EB454B'}[level]
    pen.polygon(xy, fill=fill)
    pen.line(xy+[xy[0]], fill='#737A80',width=outline,joint='curve')
    radius=outline/2
    for x,y in xy:
        pen.ellipse((int(x-radius),int(y-radius),int(x+radius),int(y+radius)),fill='#737A80')
    # Keep the continuous gray rim visible on every level.
    # Do not repaint the silhouette after drawing the outline.
    # No white highlight: at 24 px it resembled a scratch in the colored pin.
    # OFF stays white; ON and TOP are solid blue/red with the same gray rim.
    resampling=getattr(Image,'Resampling',Image).LANCZOS
    return ImageTk.PhotoImage(image.resize((size,size),resampling),master=master)
