from collections import deque
from dataclasses import asdict
from datetime import datetime, timedelta
import os
from queue import Empty, Queue
from threading import Event, Thread
from time import monotonic
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from urllib.parse import urlencode

from monitoring import Monitor
from notifications import notify_flat
from parsing import collect
from sources import CITIES, Filters, SOURCES, catalog, source_supported
from tracker import ROOT, TEMPLATE, run


DEFAULT_INTERVAL = 5
INTERVALS = (1, 5, 10, 15, 30, 60, 180, 360)
BG, CARD, HERO = "#FAF7F4", "#FFFFFF", "#F8EAE6"
INK, SOFT, ACCENT = "#403445", "#706371", "#674D74"
TINT, GREEN, LINE = "#EEE6F0", "#3E7564", "#E8DFDD"


def label(parent, text="", *, size=10, color=INK, bold=False, **opts):
    return tk.Label(parent, text=text, bg=parent.cget("bg"), fg=color, bd=0, anchor="w",
                    font=("Segoe UI", size, "bold" if bold else "normal"), **opts)


def button(parent, text, command, style="Soft.TButton"):
    return ttk.Button(parent, text=text, command=command, style=style, cursor="hand2")


def styles(root):
    s = ttk.Style(root)
    s.theme_use("clam")
    for name, back, fore, hover in (("Primary", ACCENT, "#FFFFFF", "#563E64"),
                                    ("Soft", TINT, ACCENT, "#E4D7E7"), ("Link", BG, ACCENT, TINT)):
        key = name + ".TButton"
        s.configure(key, font=("Segoe UI", 10, "bold"), padding=(13, 8), foreground=fore,
                    background=back, borderwidth=0, lightcolor=back, darkcolor=back, relief="flat")
        s.map(key, background=[("pressed", hover), ("active", hover)], foreground=[("disabled", SOFT)])
    s.configure("TCheckbutton", font=("Segoe UI", 10), background=BG, foreground=INK)
    s.map("TCheckbutton", background=[("active", BG)])
    for name in ("TCombobox", "TEntry", "TSpinbox"):
        s.configure(name, padding=4, fieldbackground=CARD, foreground=INK)


def amount(value):
    return f"{value:,g}".replace(",", " ") if value < 1_000_000 else f"{value / 1_000_000:g}".replace(".", ",") + " млн"


class Window:
    def __init__(self, root, data, save, import_pages, folder=ROOT):
        self.root, self.data, self.save, self.import_pages = root, data, save, import_pages
        self.session = Monitor(folder)
        self.messages = Queue()
        self.history = deque(maxlen=450)
        self.job = None
        self.stop = Event()
        self.paused = not bool(data["sources"])
        self.closing = self.again = self.backlog = False
        self.next_at = self.retry_at = 0
        self.journal = self.editor = None
        self.parsing = None
        self.errors = []
        self.counts = (0, 0)

        root.title("Домик · Мониторинг квартир")
        root.configure(bg=BG)
        root.iconbitmap(str(TEMPLATE.with_name("cottage.ico")))
        styles(root)
        body = tk.Frame(root, bg=BG, padx=20, pady=16)
        body.pack(fill="both", expand=True)
        hero = tk.Frame(body, bg=HERO, padx=16, pady=5)
        hero.pack(fill="x")
        raw = tk.PhotoImage(file=str(TEMPLATE.with_name("cottage.png")))
        scale = max(1, round(2.7 / float(root.tk.call("tk", "scaling"))))
        self.picture = raw.subsample(scale)
        tk.Label(hero, image=self.picture, bg=HERO, bd=0).pack(side="right", padx=3)
        intro = tk.Frame(hero, bg=HERO)
        intro.pack(side="left", fill="y", expand=True, anchor="w")
        group = tk.Frame(intro, bg=HERO)
        group.pack(anchor="w", expand=True)
        label(group, "Домик", size=29, bold=True).pack(anchor="w")
        label(group, "Мониторинг квартир", size=12, color=SOFT).pack(anchor="w", pady=(0, 3))

        card = tk.Frame(body, bg=CARD, padx=16, pady=12, highlightbackground=LINE, highlightthickness=1)
        card.pack(fill="x", pady=(12, 0))
        strip = tk.Frame(card, bg=CARD)
        strip.pack(fill="x")
        self.lamp = label(strip, "●", color=GREEN, size=13)
        self.lamp.pack(side="left", padx=(0, 7))
        self.state = label(strip, "Начинаю мониторинг", size=13, bold=True)
        self.state.pack(side="left")
        self.counter = label(strip, "Новых: 0", color=ACCENT, bold=True)
        self.counter.pack(side="right")
        self.detail = label(card, color=SOFT, justify="left")
        self.detail.pack(fill="x", pady=(4, 0))
        self.book_status = label(card, color=SOFT, justify="left")
        self.book_status.pack(fill="x", pady=(2, 0))
        self.show_counts()

        conditions = tk.Frame(body, bg=BG)
        conditions.pack(fill="x", pady=(12, 2))
        self.city = label(conditions, size=14, bold=True)
        self.city.pack(side="left")
        button(conditions, "Настройки", self.edit, "Link.TButton").pack(side="right")
        self.summary = label(body, justify="left")
        self.summary.pack(fill="x")
        self.sites = label(body, color=SOFT, justify="left", size=9)
        self.sites.pack(fill="x", pady=(5, 12))
        self.show_filters()

        actions = tk.Frame(body, bg=BG)
        actions.pack(fill="x", pady=(0, 9))
        button(actions, "Парсинг квартир", self.open_parsing, "Primary.TButton").pack(side="left", padx=(0, 6))
        button(actions, "Открыть таблицу", lambda: self.open(self.session.book)).pack(side="left", padx=(0, 6))
        self.pause_button = button(actions, "Продолжить" if self.paused else "Пауза", self.toggle)
        self.pause_button.pack(side="left")
        self.more = button(actions, "Ещё ▾", self.menu, "Link.TButton")
        self.more.pack(side="right")
        footer = tk.Frame(body, bg=BG)
        footer.pack(fill="x")
        label(footer, f"Начало · {self.session.started:%d.%m.%Y в %H:%M}", color=SOFT, size=9).pack(side="left")
        button(footer, "Журнал", self.show_log, "Link.TButton").pack(side="right")
        self.detail.bind("<Configure>", lambda e: self.detail.configure(wraplength=max(100, e.width-2)))
        self.summary.bind("<Configure>", lambda e: self.summary.configure(wraplength=max(100, e.width-2)))
        root.update_idletasks()
        width = min(max(root.winfo_reqwidth(), root.winfo_pixels("365p")), root.winfo_screenwidth()-28)
        root.geometry(f"{width}x{root.winfo_reqheight()+12}")
        root.minsize(width, root.winfo_reqheight())
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.log(f"Книга мониторинга · {self.session.book.name}")
        root.after_idle(self.tick)

    def show_filters(self):
        f = Filters(**self.data["filters"])
        self.city.config(text=f.city)
        parts = [f"До {amount(f.price)} ₸" if f.price else "", f"от {f.area:g} м²" if f.area else "",
                 f"этаж от {f.floor}" if f.floor else "", f"в доме от {f.floors} этажей" if f.floors else "",
                 f"с {f.year} г." if f.year else ""]
        self.summary.config(text="  ·  ".join(p for p in parts if p) or "Любые квартиры с указанной ценой")
        self.sites.config(text="  ·  ".join(self.data["sources"]) or "Выберите площадки в настройках")

    def show_counts(self):
        found, waiting = self.counts
        self.counter.config(text=f"Новых: {found}")
        msg = f"В Excel: {found-waiting}"
        if waiting:
            msg += f"  ·  ждут записи: {waiting}. Закройте книгу для записи."
        self.book_status.config(text=msg)

    def log(self, text):
        row = datetime.now().strftime("%H:%M:%S") + "   " + text
        self.history.append(row)
        if self.journal and self.journal.winfo_exists():
            self.logbox.config(state="normal")
            self.logbox.insert("end", row+"\n")
            if int(self.logbox.index("end-1c").split(".")[0]) > 452:
                self.logbox.delete("1.0", "2.0")
            self.logbox.see("end")
            self.logbox.config(state="disabled")

    def show_log(self):
        if self.journal and self.journal.winfo_exists():
            self.journal.lift()
            return
        self.journal = tk.Toplevel(self.root)
        self.journal.title("Журнал мониторинга")
        self.logbox = tk.Text(self.journal, width=78, height=18, wrap="word", bg=CARD, fg=INK,
                              font=("Segoe UI", 10), padx=12, pady=8)
        scroll = ttk.Scrollbar(self.journal, orient="vertical", command=self.logbox.yview)
        self.logbox.config(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.logbox.pack(fill="both", expand=True)
        self.logbox.insert("end", "\n".join(self.history)+"\n")
        self.logbox.see("end")
        self.logbox.config(state="disabled")

    def open(self, path):
        try:
            os.startfile(path)
        except OSError as exc:
            messagebox.showerror("Открыть", str(exc), parent=self.root)

    def menu(self):
        if hasattr(self, "more_menu"):
            self.more_menu.destroy()
        m = self.more_menu = tk.Menu(self.root, tearoff=False, font=("Segoe UI", 10))
        m.add_command(label="Проверить сейчас", command=self.check_now, state="disabled" if self.job else "normal")
        m.add_command(label="Папка с таблицами", command=lambda: self.open(self.session.folder))
        m.add_separator()
        idle = "disabled" if self.job else "normal"
        m.add_command(label="Собрать текущую выдачу в Квартиры.xlsx", command=lambda: self.legacy("scan"), state=idle)
        m.add_command(label="Импорт HTML OLX в Квартиры.xlsx", command=lambda: self.legacy("html"), state=idle)
        m.add_command(label="Записать очередь в Excel", command=lambda: self.legacy("flush"), state=idle)
        try:
            m.tk_popup(self.more.winfo_rootx(), self.more.winfo_rooty()+self.more.winfo_height())
        finally:
            m.grab_release()

    def open_parsing(self):
        if self.closing:
            return
        if self.parsing and self.parsing.winfo_exists():
            self.parsing.deiconify()
            self.parsing.lift()
        else:
            self.parsing = ParsingDialog(self.root, self.data, self.session.folder, self.open)

    def launch(self, kind, work):
        self.job = kind
        self.stop = Event()
        def worker():
            try:
                result = work(lambda name, value: self.messages.put((name, value)))
                self.messages.put(("finished", (kind, result, None)))
            except Exception as exc:
                self.messages.put(("finished", (kind, None, str(exc))))
        Thread(target=worker, name="kv-"+kind, daemon=True).start()

    def check_now(self):
        if self.job or not self.data["sources"]:
            return
        f = Filters(**self.data["filters"])
        sources = list(self.data["sources"])
        self.detail.config(text="Открываю каталоги…")
        self.state.config(text="Проверяю площадки")
        self.lamp.config(fg=GREEN)
        self.launch("monitor", lambda tell: self.session.cycle(f, sources, tell, self.stop))

    def legacy(self, action):
        if self.job:
            return
        paths = ()
        if action == "html":
            paths = filedialog.askopenfilenames(parent=self.root, title="Сохранённые объявления OLX",
                                                filetypes=[("Страница HTML", "*.html *.htm")])
            if not paths:
                return
        f = Filters(**self.data["filters"])
        sources = list(self.data["sources"])
        def work(tell):
            log = lambda msg: tell("log", msg)
            if paths:
                self.import_pages(paths, f, log)
            else:
                run(f, sources, log, export_only=action == "flush")
            if action == "flush":
                self.session.retry(tell)
        self.launch("manual", work)
        self.show_log()

    def tick(self):
        try:
            while True:
                name, value = self.messages.get_nowait()
                if name == "source":
                    site, baseline = value
                    self.detail.config(text=f"{site} · " + ("запоминаю исходную выдачу" if baseline else "ищу новые объявления"))
                elif name == "new_flat":
                    if self.data.get("notifications", True):
                        try:
                            notify_flat(value)
                        except (ImportError, OSError, RuntimeError, ValueError) as exc:
                            self.log(f"Уведомление Windows · {exc}")
                elif name == "counts":
                    self.counts = value
                    self.show_counts()
                elif name == "backlog":
                    self.backlog = value
                elif name == "finished":
                    kind, result, error = value
                    self.job = None
                    self.retry_at = monotonic()+20
                    if error:
                        self.log("Ошибка · "+error)
                    if kind == "monitor":
                        self.errors = [error] if error else (result or [])
                        self.next_at = 0 if self.again else monotonic()+self.data["interval"]*60
                        self.again = False
                else:
                    self.log(value)
        except Empty:
            pass
        if self.closing and not self.job and not (self.parsing and self.parsing.running):
            self.root.destroy()
            return
        if not self.job and not self.closing:
            if not self.paused and monotonic() >= self.next_at:
                self.check_now()
            elif self.backlog and monotonic() >= self.retry_at:
                self.launch("retry", self.session.retry)
            else:
                self.idle_status()
        self.root.after(250, self.tick)

    def idle_status(self):
        if self.paused:
            self.state.config(text="На паузе")
            self.detail.config(text="Нажмите «Продолжить», чтобы проверять площадки.")
            self.lamp.config(fg="#B18561")
        else:
            when = datetime.now()+timedelta(seconds=max(0,self.next_at-monotonic()))
            self.state.config(text="Мониторинг включён")
            hint = f"Следующая проверка в {when:%H:%M}"
            if self.errors:
                hint += "  ·  Ошибки в журнале: " + ", ".join(self.errors)
            self.detail.config(text=hint)
            self.lamp.config(fg="#A16B34" if self.errors else GREEN)

    def toggle(self):
        if self.closing:
            return
        if self.paused and not self.data["sources"]:
            self.edit()
            return
        self.paused = not self.paused
        self.pause_button.config(text="Продолжить" if self.paused else "Пауза")
        if self.paused:
            if self.job == "monitor":
                self.stop.set()
                self.state.config(text="Ставлю на паузу…")
            self.log("Мониторинг приостановлен")
        else:
            self.next_at = 0
            self.again = self.job == "monitor"
            self.log("Мониторинг возобновлён")

    def edit(self):
        if self.editor and self.editor.winfo_exists():
            self.editor.lift()
            return
        self.editor = FilterDialog(self.root, self.data, self.apply)

    def apply(self, data):
        self.save(data)
        self.data = data
        self.show_filters()
        self.next_at = 0
        if self.job == "monitor":
            self.again = True
            self.stop.set()
        self.log("Настройки мониторинга сохранены")

    def close(self):
        self.closing = True
        self.stop.set()
        if self.parsing and self.parsing.running:
            self.parsing.stop.set()
        self.pause_button.state(["disabled"])
        self.state.config(text="Завершаю работу…")
        self.detail.config(text="Сохраняю очередь найденных квартир.")


class FilterDialog(tk.Toplevel):
    def __init__(self, root, data, apply, *, parsing=False):
        super().__init__(root)
        self.title("Парсинг квартир" if parsing else "Настройки мониторинга")
        self.transient(root)
        self.configure(bg=BG)
        self.apply = apply
        pane = self.form = tk.Frame(self, bg=BG, padx=20, pady=14)
        pane.pack(fill="both", expand=True)
        label(pane, "Разовый поиск" if parsing else "Условия поиска", size=16, bold=True).grid(
            row=0, column=0, columnspan=2, sticky="w")
        self.fields = {}
        specs = (("city","Город"),("price","Цена до, ₸"),("area","Площадь от, м²"),("year","Год постройки от"),
                 ("floor","Этаж квартиры от"),("floors","Этажей в доме от"),("pages","Страниц с каждого сайта"))
        if not parsing:
            specs += (("interval", "Интервал, мин"),)
        for i, (key, title) in enumerate(specs):
            row, col = divmod(i, 2)
            value = data["interval"] if key == "interval" else data["filters"][key]
            if key == "price":
                value = f"{value:,}".replace(",", " ")
            var = self.fields[key] = tk.StringVar(value=value)
            pane.columnconfigure(col, weight=1, uniform="inputs")
            label(pane, title, color=SOFT).grid(row=row*2+1,column=col,sticky="w",padx=(0,8),pady=(7,2))
            if key in ("city", "interval"):
                widget = ttk.Combobox(pane,textvariable=var,values=list(CITIES) if key=="city" else INTERVALS,
                                      state="readonly",width=17,height=15 if key=="city" else 10)
                if key == "city":
                    widget.bind("<<ComboboxSelected>>", lambda _: self.update_site_hint())
            else:
                widget = ttk.Entry(pane,textvariable=var,width=17)
            widget.grid(row=row*2+2,column=col,sticky="ew",padx=(0,9))
        label(pane, "0 в параметрах квартиры снимает ограничение.", size=9, color=SOFT).grid(
            row=9,column=0,columnspan=2,sticky="w",pady=(6,8))
        label(pane, "Где искать", bold=True).grid(row=10,column=0,columnspan=2,sticky="w")
        sites = tk.Frame(pane,bg=BG)
        sites.grid(row=11,column=0,columnspan=2,sticky="w")
        self.selected = {}
        for i, site in enumerate(SOURCES):
            var = self.selected[site] = tk.BooleanVar(value=site in data["sources"])
            ttk.Checkbutton(sites,text=site,variable=var).grid(row=i//2,column=i%2,sticky="w",padx=(0,20))
        self.site_hint = label(sites, size=9, color=SOFT, wraplength=320, justify="left")
        self.update_site_hint()
        if parsing:
            self.include_photos = tk.BooleanVar(self, value=True)
            ttk.Checkbutton(pane,text="Добавить миниатюры в Excel",variable=self.include_photos).grid(
                row=12,column=0,columnspan=2,sticky="w",pady=(8,0))
            self.only_new = tk.BooleanVar(self, value=False)
            ttk.Checkbutton(pane,text="Только новые объявления",variable=self.only_new).grid(
                row=13,column=0,columnspan=2,sticky="w",pady=(4,0))
            label(pane,"За последние 3 дня по дате публикации.",size=9,color=SOFT).grid(
                row=14,column=0,columnspan=2,sticky="w",padx=(21,0))
        else:
            self.notifications = tk.BooleanVar(self, value=data.get("notifications", True))
            ttk.Checkbutton(pane,text="Уведомлять о новых квартирах",variable=self.notifications).grid(
                row=12,column=0,columnspan=2,sticky="w",pady=(8,0))
        actions=tk.Frame(pane,bg=BG)
        actions.grid(row=17,column=0,columnspan=2,sticky="e",pady=(12,0))
        button(actions,"Отмена",self.dismiss,"Link.TButton").pack(side="left",padx=6)
        button(actions,"Собрать Excel" if parsing else "Сохранить",self.submit,"Primary.TButton").pack(side="left")
        self.bind("<Escape>",lambda _:self.dismiss())
        self.bind("<Return>",lambda _:self.submit() if self.form.winfo_ismapped() else None)
        self.protocol("WM_DELETE_WINDOW", self.dismiss)
        if not parsing:
            self.grab_set()

    def update_site_hint(self):
        city = self.fields["city"].get()
        missing = [s for s in SOURCES if not source_supported(s, city)]
        if missing:
            self.site_hint.config(text="Для этого города нет каталога: " + ", ".join(missing))
            self.site_hint.grid(row=2, column=0, columnspan=2, sticky="w", pady=(4, 0))
        else:
            self.site_hint.grid_remove()

    def dismiss(self):
        self.destroy()

    def read_filters(self):
        values = {}
        for key, var in self.fields.items():
            raw = var.get().strip()
            if key == "interval":
                continue
            if key == "city":
                values[key] = raw
            else:
                digits = "".join(raw.split()).replace(",", ".")
                try:
                    values[key] = float(digits) if key=="area" else int(digits)
                except ValueError:
                    raise ValueError("Проверьте числовые поля. Цену можно вводить с пробелами.") from None
        filters = Filters(**values)
        filters.validate()
        return filters

    def submit(self):
        try:
            f = self.read_filters()
            sources = [n for n,v in self.selected.items() if v.get()]
            if not sources:
                raise ValueError("Выберите хотя бы одну площадку.")
            if not any(source_supported(s, f.city) for s in sources):
                raise ValueError(f"Для города {f.city} выберите доступную площадку.")
            data = {"filters":asdict(f),"sources":sources}
            if "interval" in self.fields:
                data.update(interval=int(self.fields["interval"].get()), notifications=self.notifications.get())
            self.apply(data)
        except (ValueError,OSError) as exc:
            messagebox.showerror("Настройки", str(exc), parent=self)
            return
        if "interval" in self.fields:
            self.destroy()


class ParsingDialog(FilterDialog):
    def __init__(self, root, data, folder, open_file):
        super().__init__(root, data, self.start_search, parsing=True)
        self.folder, self.open_file = folder, open_file
        self.running = False
        self.stop = Event()
        self.krisha_files = ()
        tools = tk.Frame(self.form, bg=BG)
        tools.grid(row=15, column=0, columnspan=2, sticky="w", pady=(8,0))
        button(tools, "Открыть Крышу", self.open_krisha).pack(side="left")
        button(tools, "Выбрать HTML…", self.choose_krisha_files).pack(side="left", padx=(5,0))
        self.clear_files = button(tools, "Убрать", lambda: self.set_krisha_files(()), "Link.TButton")
        self.file_hint = label(self.form, size=9, color=SOFT, wraplength=320, justify="left")
        self.file_hint.grid(row=16, column=0, columnspan=2, sticky="w", pady=(3,0))
        self.set_krisha_files(())

    def open_krisha(self):
        try:
            filters = self.read_filters()
        except ValueError as exc:
            messagebox.showerror("Условия поиска", str(exc), parent=self)
            return
        url, params = catalog("Krisha.kz", filters, 1)
        params["sort_by"] = "add_date-desc"
        self.open_file(url + "?" + urlencode(params))

    def choose_krisha_files(self):
        files = filedialog.askopenfilenames(parent=self, title="Сохранённые страницы каталога Krisha.kz",
                    filetypes=[("Страницы Крыши", "*.html *.htm *.mhtml *.mht")])
        if files:
            self.set_krisha_files(files)

    def set_krisha_files(self, files):
        self.krisha_files = tuple(files)
        if files:
            self.selected["Krisha.kz"].set(True)
            self.clear_files.pack(side="left")
            self.file_hint.config(text=f"Выбрано страниц Крыши для импорта: {len(files)}")
        else:
            self.clear_files.pack_forget()
            self.file_hint.config(text="Если Крыша недоступна, откройте её в браузере и сохраните страницы поиска через Ctrl+S.")

    def update_site_hint(self):
        city = self.fields["city"].get()
        missing = [s for s in SOURCES if not source_supported(s, city)]
        if missing:
            self.site_hint.config(text="Для этого города нет каталога: " + ", ".join(missing))
            self.site_hint.grid(row=2, column=0, columnspan=2, sticky="w", pady=(4, 0))
        else:
            self.site_hint.grid_remove()

    def dismiss(self):
        if self.running:
            self.withdraw()
        else:
            super().dismiss()

    def start_search(self, data):
        if self.running:
            return
        filters = Filters(**data["filters"])
        sites = data["sources"]
        include_photos = self.include_photos.get()
        only_new = self.only_new.get()
        krisha_files = self.krisha_files
        self.stop.clear()
        self.running = True
        self.messages = Queue()
        self.form.pack_forget()
        panel = self.panel = tk.Frame(self, bg=BG, padx=18, pady=16)
        panel.pack(fill="both", expand=True)
        self.heading = label(panel, "Ищу квартиры…", size=16, bold=True)
        self.heading.pack(fill="x")
        area = filters.city + (" · за последние 3 дня" if only_new else "")
        label(panel, area, color=SOFT).pack(fill="x", pady=(0,10))
        self.site_status = {}
        for site in sites:
            row = tk.Frame(panel,bg=BG)
            row.pack(fill="x",pady=2)
            label(row,site,bold=True,width=10).pack(side="left", anchor="n")
            status = self.site_status[site] = label(row,"В очереди",color=SOFT,justify="left",wraplength=320)
            status.pack(side="left",fill="x",expand=True)
        self.summary = label(panel, color=SOFT, justify="left", wraplength=400)
        self.summary.pack(fill="x",pady=(8,4))
        self.controls = tk.Frame(panel,bg=BG)
        self.controls.pack(fill="x",pady=(6,0))
        self.cancel_button = button(self.controls,"Остановить поиск",self.cancel_search)
        self.cancel_button.pack(side="right")
        self.minsize(self.form.winfo_reqwidth(), 0)

        def worker():
            def progress(site, message):
                self.messages.put(("progress", (site, message.removeprefix(site+" · "))))
            try:
                result = collect(self.folder, filters, sites, progress, self.stop,
                                 include_photos=include_photos, only_new=only_new, krisha_files=krisha_files)
                self.messages.put(("done", result))
            except Exception as exc:
                self.messages.put(("error", str(exc)))
        Thread(target=worker, name="kv-parsing", daemon=True).start()
        self.after(100, self.poll)

    def cancel_search(self):
        self.stop.set()
        self.cancel_button.state(["disabled"])
        self.heading.config(text="Останавливаю поиск…")

    def poll(self):
        try:
            while True:
                kind, value = self.messages.get_nowait()
                if kind == "progress":
                    site, message = value
                    self.site_status[site].config(text=message)
                else:
                    self.finish(value if kind=="done" else None, value if kind=="error" else None)
                    return
        except Empty:
            self.after(120, self.poll)

    def finish(self, result, error):
        self.running = False
        self.cancel_button.destroy()
        if error:
            title, detail = "Ошибка поиска", error
        elif result.stopped:
            title, detail = "Поиск остановлен", "Найденные квартиры сохранены." if result.book else "Файл не создан."
            for status in self.site_status.values():
                if status.cget("text") == "В очереди":
                    status.config(text="Пропущено")
        elif not result.book:
            title, detail = "Поиск не завершён", "Не удалось проверить выбранные сайты. Попробуйте позже."
        else:
            title = "Часть сайтов недоступна" if result.failed else "Поиск завершён"
            detail = "" if result.found else "По заданным условиям совпадений нет."
        if result and result.book:
            if result.undated:
                detail += ("\n" if detail else "") + f"Пропущено без даты публикации: {result.undated}."
            detail = ((detail+"\n" if detail else "") + f"Квартир в Excel: {result.found}  ·  Миниатюр: {result.photos}\n"
                      f"С датой публикации: {result.dated}  ·  С просмотрами: {result.counted}\n{result.book.name}")
            button(self.controls,"Открыть Excel",lambda: self.open_file(result.book),"Primary.TButton").pack(side="right")
        self.heading.config(text=title)
        self.summary.config(text=detail)
        button(self.controls,"Изменить фильтры",self.show_form).pack(side="left")

    def show_form(self):
        self.panel.destroy()
        self.form.pack(fill="both", expand=True)
