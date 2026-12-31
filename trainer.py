import ctypes
import queue
import re
import threading
import tkinter as tk
from tkinter import font as tkfont
from tkinter import messagebox, ttk

from domain import (
    ATTITUDE_NAMES,
    DEFAULT_LOCK_INTERVAL_MS,
    LESSON_BOOST_MAX,
    PARAM_MAX,
    PARAM_NAMES,
    POINT_MAX,
    RESOURCE_FIELDS,
    RESOURCE_MAX,
    STUDENT_TYPE_NAMES,
    SUBJECT_MAX,
    SUBJECT_NAMES,
    TEACHER_SUBJECT_MAX,
)
from game_backend import GAME_NAME, IL2CPPGame
from misc_data import BUILDING_INFO, TROPHY_GUIDE

TEACHER_SKILL_PLACEHOLDER = "请选择技能"

MISC_CAT_ORDER = ((0, "环境"), (1, "设施"), (2, "特殊"), (-1, "其他/非建造菜单项"))
MISC_RESEARCH_STATE_NAMES = {0: "未出现", 1: "已发现（可研究）", 2: "研究中", 3: "已完成研究"}


class Tooltip:
    def __init__(self, widget, text):
        self.widget = widget
        self.text = text
        self.window = None
        widget.bind("<Enter>", self.show)
        widget.bind("<Leave>", self.hide)
        widget.bind("<FocusIn>", self.show)
        widget.bind("<FocusOut>", self.hide)

    def show(self, _event=None):
        if self.window is not None:
            return
        self.window = tk.Toplevel(self.widget)
        self.window.wm_overrideredirect(True)
        self.window.wm_attributes("-topmost", True)
        x = self.widget.winfo_rootx() + self.widget.winfo_width() + 8
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
        self.window.wm_geometry(f"+{x}+{y}")
        tk.Label(
            self.window,
            text=self.text,
            justify="left",
            wraplength=420,
            background="#fff8dc",
            relief="solid",
            borderwidth=1,
            padx=9,
            pady=7,
        ).pack()

    def hide(self, _event=None):
        if self.window is not None:
            self.window.destroy()
            self.window = None


class GameWorker:
    def __init__(self):
        self.jobs = queue.Queue()
        self.results = queue.Queue()
        self.thread = threading.Thread(target=self._run, name="game-worker", daemon=True)
        self.thread.start()

    def _run(self):
        game = None
        while True:
            try:
                job = self.jobs.get(timeout=0.1)
            except queue.Empty:
                job = ()
            if job is None:
                try:
                    if game is not None:
                        game.close()
                except Exception as exc:
                    self.results.put(("close_error", str(exc)))
                    continue
                self.results.put(("closed", None))
                return
            if job:
                token, operation = job
                try:
                    if game is None:
                        game = IL2CPPGame()
                    result = operation(game)
                except Exception as exc:
                    self.results.put(("result", (token, None, exc)))
                else:
                    self.results.put(("result", (token, result, None)))
            if game is not None:
                for event in game.drain_events():
                    self.results.put(("event", event))


class ScrollPage(ttk.Frame):
    def __init__(self, parent, padding=10):
        super().__init__(parent)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.canvas = tk.Canvas(self, highlightthickness=0, background="#f5f6f8")
        self.canvas.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.canvas.configure(yscrollcommand=scrollbar.set)
        self.content = ttk.Frame(self.canvas, padding=padding)
        self.window = self.canvas.create_window((0, 0), window=self.content, anchor="nw")
        self.content.bind("<Configure>", self._content_size)
        self.canvas.bind("<Configure>", self._canvas_size)

    def _content_size(self, _event=None):
        height = max(self.content.winfo_reqheight(), self.canvas.winfo_height())
        self.canvas.itemconfigure(self.window, height=height)
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _canvas_size(self, event):
        self.canvas.itemconfigure(self.window, width=event.width)
        self._content_size()

    def wheel(self, event):
        if self.content.winfo_reqheight() <= self.canvas.winfo_height():
            return None
        delta = -int(event.delta / 120) if event.delta else (1 if event.num == 5 else -1)
        self.canvas.yview_scroll(delta, "units")
        return "break"


class TrainerApp(tk.Tk):
    def __init__(self):
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except (AttributeError, OSError):
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except (AttributeError, OSError):
                pass
        super().__init__()
        dpi_scale = self.winfo_fpixels("1i") / 96
        self.title("Pocket Academy 3 单机修改器")
        self.geometry(f"{round(1180 * dpi_scale)}x{round(780 * dpi_scale)}")
        self.minsize(960, 620)
        self.worker = GameWorker()
        self.snapshot = None
        self.student_id = None
        self.teacher_id = None
        self.checked_student_ids = set()
        self.checked_teacher_ids = set()
        self.student_headers = {}
        self.teacher_headers = {}
        self._people_initialized = set()
        self._tree_collapsed = {"student": set(), "teacher": set()}
        self._tree_row_meta = {"student": {}, "teacher": {}}
        self._busy = None
        self._connected = False
        self._closing = False
        self._job_serial = 0
        self._callbacks = {}
        self._scroll_pages = []
        self._lock_timer_id = None
        self._resource_lock_targets = {}
        self._resource_lock_failures = 0
        self.process_var = tk.StringVar(value="未连接")
        self.status_var = tk.StringVar(value="正在准备连接游戏……")
        self.backup_var = tk.StringVar(value="首次写入前自动备份存档；备份失败时不会写入")
        self.resource_vars = {key: tk.StringVar() for key, _label in RESOURCE_FIELDS}
        self.resource_lock_vars = {key: tk.BooleanVar(value=False) for key, _label in RESOURCE_FIELDS}
        self.high_speed_var = tk.BooleanVar(value=False)
        self.lesson_boost_var = tk.StringVar(value="0")
        self.student_type_var = tk.StringVar()
        self.student_attitude_var = tk.StringVar()
        self.student_dream_var = tk.StringVar(value="未设置")
        self.student_dream_score_var = tk.StringVar(value="-")
        self.student_param_vars = [tk.StringVar() for _ in PARAM_NAMES]
        self.student_subject_vars = [tk.StringVar() for _ in SUBJECT_NAMES]
        self.teacher_level_var = tk.StringVar()
        self.teacher_homeroom_var = tk.StringVar(value="-")
        self.teacher_advisor_var = tk.StringVar(value="-")
        self.teacher_subject_vars = [tk.StringVar() for _ in SUBJECT_NAMES]
        self.teacher_hint_var = tk.StringVar(value="/ -")
        self.teacher_batch_skill_var = tk.StringVar(value=TEACHER_SKILL_PLACEHOLDER)
        self.show_unowned_var = tk.BooleanVar(value=False)
        self.item_value_var = tk.StringVar()
        self.item_limit_var = tk.StringVar(value="/ -")
        self.item_summary_var = tk.StringVar(value="请勾选要修改的道具")
        self.checked_item_ids = set()
        self.misc_data = None
        self.misc_tree_meta = {}
        self.misc_only_missing_var = tk.BooleanVar(value=False)
        self.misc_tree_summary_var = tk.StringVar(value="请连接游戏后切换到本页或点击“刷新建筑与奖杯”")
        self.misc_detail_title_var = tk.StringVar(value="未选择项目")
        self.misc_detail_status_var = tk.StringVar(value="左侧树中 ✓/“已获取”表示已解锁，“✗”/“未获取”表示尚未获取；支持多选建筑批量修改。")
        self.misc_sel_summary_var = tk.StringVar(value="请先在左侧选择要修改的建筑")
        self.misc_queue_var = tk.StringVar(value="原生脚本队列：未读取")
        self.tooltips = []
        self._setup_style()
        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.bind_all("<MouseWheel>", self._route_wheel, add="+")
        self.bind_all("<Button-4>", self._route_wheel, add="+")
        self.bind_all("<Button-5>", self._route_wheel, add="+")
        self.after(50, self._poll_worker)
        self.after(100, self.connect)

    def _setup_style(self):
        available = set(tkfont.families())
        family = next(
            (name for name in ("LXGW WenKai", "霞鹜文楷", "Microsoft YaHei UI") if name in available),
            "TkDefaultFont",
        )
        self.font_base = tkfont.Font(family=family, size=9)
        self.font_heading = tkfont.Font(family=family, size=10, weight="bold")
        self.font_people_tree = tkfont.Font(family="Microsoft YaHei UI", size=10)
        for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):
            tkfont.nametofont(name).configure(family=family, size=9)
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure(".", font=self.font_base)
        style.configure("TFrame", background="#f5f6f8")
        style.configure("TLabel", background="#f5f6f8")
        style.configure("TCheckbutton", background="#f5f6f8")
        style.configure("TLabelframe", background="#f5f6f8")
        style.configure("TLabelframe.Label", background="#f5f6f8", font=self.font_heading, foreground="#1769aa")
        style.configure("TNotebook", background="#f5f6f8")
        style.configure("TNotebook.Tab", font=self.font_heading, padding=(8, 6))
        style.configure("People.Treeview", font=self.font_people_tree, rowheight=26)
        style.configure("People.Treeview.Heading", font=self.font_people_tree)
        style.configure("Accent.TButton", font=self.font_heading, foreground="#ffffff", background="#1769aa", padding=(12, 4))
        style.map("Accent.TButton", background=[("active", "#0d47a1"), ("disabled", "#9bb8d3")], foreground=[("disabled", "#e8edf2")])
        style.configure("Heading.TLabel", font=self.font_heading, foreground="#1769aa")
        style.configure("Hint.TLabel", foreground="#6b7280")
        style.configure("Status.Info.TLabel", foreground="#1769aa", background="#e8edf2")
        style.configure("Status.Ok.TLabel", foreground="#2e7d32", background="#e6f0e6")
        style.configure("Status.Error.TLabel", foreground="#c62828", background="#f7e6e6")

    def _build_ui(self):
        root = ttk.Frame(self, padding=10)
        root.pack(fill="both", expand=True)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(0, weight=1)
        self.notebook = ttk.Notebook(root)
        self.notebook.grid(row=0, column=0, sticky="nsew", pady=(0, 8))
        overview = self._scroll_page("概览")
        item_page = ttk.Frame(self.notebook, padding=8)
        self.notebook.add(item_page, text="道具")
        students = ttk.Frame(self.notebook, padding=8)
        self.notebook.add(students, text="学生")
        teachers = ttk.Frame(self.notebook, padding=8)
        self.notebook.add(teachers, text="老师")
        misc = ttk.Frame(self.notebook, padding=8)
        self.misc_page = misc
        self.notebook.add(misc, text="其他杂项")
        self._build_overview(overview)
        self._build_items(item_page)
        self._build_students(students)
        self._build_teachers(teachers)
        self._build_misc(misc)
        self.notebook.bind("<<NotebookTabChanged>>", self._on_notebook_tab_changed)
        self.status_label = ttk.Label(root, textvariable=self.status_var, style="Status.Info.TLabel", relief="sunken", anchor="w", padding=6)
        self.status_label.grid(row=1, column=0, sticky="ew")
        self.status_var.trace_add("write", self._recolor_status)

    def _scroll_page(self, title):
        page = ScrollPage(self.notebook)
        self.notebook.add(page, text=title)
        self._scroll_pages.append(page)
        page.content.columnconfigure(0, weight=1)
        return page.content

    def _build_overview(self, page):
        connection = ttk.LabelFrame(page, text="游戏连接", padding=10)
        connection.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        tools = ttk.Frame(connection)
        tools.pack(fill="x")
        ttk.Button(tools, text="重新连接", style="Accent.TButton", command=self.connect).pack(side="left")
        ttk.Button(tools, text="刷新名单", command=self.refresh).pack(side="left", padx=8)
        ttk.Button(tools, text="断开连接", command=self.disconnect).pack(side="left")
        ttk.Label(connection, textvariable=self.process_var, style="Heading.TLabel").pack(fill="x", pady=(8, 0))

        features = ttk.LabelFrame(page, text="游戏功能", padding=12)
        features.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        ttk.Checkbutton(features, text="解锁高速模式", variable=self.high_speed_var, command=self.apply_high_speed).pack(anchor="w")
        ttk.Label(features, text="解锁后可在游戏“设定 → 速度”中切换；不修改通关状态。", style="Hint.TLabel").pack(anchor="w", pady=(4, 0))
        lesson = ttk.Frame(features)
        lesson.pack(fill="x", pady=(8, 0))
        ttk.Label(lesson, text="特别授课固定提升").pack(side="left")
        ttk.Entry(lesson, textvariable=self.lesson_boost_var, width=8).pack(side="left", padx=(8, 4))
        ttk.Label(lesson, text=f"/ {LESSON_BOOST_MAX}").pack(side="left")
        ttk.Button(lesson, text="应用", command=self.apply_lesson_boost).pack(side="left", padx=(10, 0))
        ttk.Label(features, text="0 为原公式；1–100 为固定提升。断开修改器后恢复原公式。", style="Hint.TLabel").pack(anchor="w", pady=(4, 0))

        resources = ttk.LabelFrame(page, text="基础资源数据", padding=12)
        resources.grid(row=2, column=0, sticky="ew", pady=(0, 10))
        resources.columnconfigure(1, weight=1)
        for row, (key, label) in enumerate(RESOURCE_FIELDS):
            maximum = RESOURCE_MAX if key == "money" else POINT_MAX
            ttk.Label(resources, text=label, width=8).grid(row=row, column=0, padx=(0, 10), pady=6, sticky="w")
            ttk.Entry(resources, textvariable=self.resource_vars[key], width=20).grid(row=row, column=1, pady=6, sticky="ew")
            ttk.Label(resources, text=f"/ {maximum}").grid(row=row, column=2, padx=(8, 0), pady=6, sticky="w")
            ttk.Button(resources, text="应用", command=lambda k=key: self.apply_resource(k)).grid(row=row, column=3, padx=(10, 8), pady=6)
            ttk.Checkbutton(resources, text="锁定", variable=self.resource_lock_vars[key], command=lambda k=key: self.toggle_resource_lock(k)).grid(row=row, column=4, pady=6, sticky="w")
        ttk.Label(resources, text="输入框仅用于填写目标值，不显示当前值。勾选锁定时立即应用；锁定期间修改输入后，需点击“应用”更新锁定目标。", style="Hint.TLabel", wraplength=650, justify="left").grid(row=len(RESOURCE_FIELDS), column=0, columnspan=5, sticky="ew", pady=(8, 0))

        summary = ttk.LabelFrame(page, text="修改说明", padding=12)
        summary.grid(row=3, column=0, sticky="ew")
        ttk.Label(summary, textvariable=self.backup_var, style="Hint.TLabel", wraplength=650, justify="left").pack(fill="x")
        ttk.Label(summary, text="请进入正常游戏存档后连接。学生和老师页面可勾选多人，右侧展开当前人物；顶部按钮批量处理已勾选人物。取消资源锁定不会恢复修改前的数值。", style="Hint.TLabel", wraplength=650, justify="left").pack(fill="x", pady=(6, 0))

    def _build_items(self, page):
        page.columnconfigure(0, weight=1)
        page.rowconfigure(1, weight=1)
        tools = ttk.Frame(page)
        tools.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        ttk.Button(tools, text="刷新道具", command=self.refresh).pack(side="left")
        ttk.Button(tools, text="全部勾选", command=self.select_all_items).pack(side="left", padx=(8, 0))
        ttk.Button(tools, text="清空勾选", command=self.clear_item_selection).pack(side="left", padx=8)
        ttk.Checkbutton(tools, text="显示未拥有道具", variable=self.show_unowned_var, command=self.render_items).pack(side="left", padx=(8, 0))

        list_frame = ttk.Frame(page)
        list_frame.grid(row=1, column=0, sticky="nsew")
        list_frame.columnconfigure(0, weight=1)
        list_frame.rowconfigure(0, weight=1)
        self.item_tree = ttk.Treeview(
            list_frame,
            columns=("checked", "name", "status", "count", "maximum"),
            show="headings",
            selectmode="browse",
        )
        for column, title in zip(("checked", "name", "status", "count", "maximum"), ("选择", "道具名称", "状态", "当前数量", "上限")):
            self.item_tree.heading(column, text=title)
        self.item_tree.column("checked", width=52, minwidth=46, stretch=False, anchor="center")
        self.item_tree.column("name", width=280, minwidth=180, stretch=True, anchor="w")
        self.item_tree.column("status", width=90, minwidth=80, stretch=False, anchor="center")
        self.item_tree.column("count", width=100, minwidth=80, stretch=False, anchor="center")
        self.item_tree.column("maximum", width=90, minwidth=70, stretch=False, anchor="center")
        self.item_tree.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(list_frame, orient="vertical", command=self.item_tree.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.item_tree.configure(yscrollcommand=scroll.set)
        self.item_tree.bind("<Button-1>", self.toggle_item_check)

        editor = ttk.LabelFrame(page, text="批量修改勾选道具", padding=10)
        editor.grid(row=2, column=0, sticky="ew", pady=(10, 0))
        editor.columnconfigure(1, weight=1)
        ttk.Label(editor, text="目标数量").grid(row=0, column=0, sticky="w")
        ttk.Entry(editor, textvariable=self.item_value_var, width=12).grid(row=0, column=1, padx=8, sticky="ew")
        ttk.Label(editor, textvariable=self.item_limit_var).grid(row=0, column=2, sticky="w")
        ttk.Button(editor, text="应用数量", style="Accent.TButton", command=lambda: self.apply_items(False)).grid(row=0, column=3, padx=(8, 8))
        ttk.Button(editor, text="一键设为上限 - 1", command=lambda: self.apply_items(True)).grid(row=0, column=4)
        ttk.Label(page, textvariable=self.item_summary_var, style="Hint.TLabel").grid(row=3, column=0, sticky="w", pady=(8, 0))
        ttk.Label(page, text="数量输入范围为 0 到当前上限；“上限 - 1”会分别处理所有勾选道具，并预留 1 点增长空间。", style="Hint.TLabel").grid(row=4, column=0, sticky="w", pady=(4, 0))

    def _build_people_page(self, page, kind, batch_buttons):
        page.columnconfigure(1, weight=1)
        page.rowconfigure(0, weight=1)
        left = ttk.Frame(page)
        left.grid(row=0, column=0, sticky="nsw", padx=(0, 8))
        tools = ttk.Frame(left)
        tools.pack(fill="x", pady=(0, 6))
        ttk.Button(tools, text="全部勾选", command=lambda: self.select_all_people(kind)).pack(side="left")
        ttk.Button(tools, text="清空", command=lambda: self.clear_people(kind)).pack(side="left", padx=6)
        ttk.Button(tools, text="刷新", command=self.refresh).pack(side="left")
        list_frame = ttk.Frame(left)
        list_frame.pack(fill="both", expand=True)
        tree = ttk.Treeview(list_frame, columns=("name",), show="headings", selectmode="browse", style="People.Treeview")
        tree.heading("name", text="▼ 展开  ☑ 勾选  名称", anchor="w")
        tree.column("name", width=275, minwidth=210, stretch=True, anchor="w")
        tree.tag_configure("group", background="#eef3f8")
        tree.pack(side="left", fill="both", expand=True)
        scroll = ttk.Scrollbar(list_frame, orient="vertical", command=tree.yview)
        scroll.pack(side="right", fill="y")
        tree.configure(yscrollcommand=scroll.set)
        tree.bind("<Button-1>", lambda event: self.on_people_tree_click(event, kind))
        setattr(self, f"{kind}_tree", tree)

        right = ttk.Frame(page)
        right.grid(row=0, column=1, sticky="nsew")
        batch = ttk.Frame(right)
        batch.pack(fill="x", pady=(0, 8))
        for text, command in batch_buttons:
            ttk.Button(batch, text=text, command=command).pack(side="left", padx=(0, 8))
        setattr(self, f"{kind}_batch", batch)
        panel = ScrollPage(right, padding=8)
        panel.pack(fill="both", expand=True)
        self._scroll_pages.append(panel)
        setattr(self, f"{kind}_panel", panel)
        return panel.content

    def _build_students(self, page):
        content = self._build_people_page(page, "student", (
            ("基础属性拉满到 999", self.maximize_students_params),
            ("学科成绩拉满到 100", self.maximize_students_subjects),
            ("一键完美适配目标志愿", self.fit_students_dream),
        ))
        self.student_detail = ttk.Frame(content)
        dream = ttk.LabelFrame(self.student_detail, text="目标志愿", padding=10)
        dream.pack(fill="x", pady=(0, 10))
        ttk.Label(dream, text="志愿").grid(row=0, column=0, sticky="w", padx=(0, 8))
        ttk.Label(dream, textvariable=self.student_dream_var, style="Heading.TLabel").grid(row=0, column=1, sticky="w")
        ttk.Label(dream, text="当前合格率").grid(row=0, column=2, sticky="w", padx=(20, 8))
        ttk.Label(dream, textvariable=self.student_dream_score_var).grid(row=0, column=3, sticky="w")

        type_frame = ttk.LabelFrame(self.student_detail, text="性格与状态", padding=10)
        type_frame.pack(fill="x", pady=(0, 10))
        ttk.Label(type_frame, text="学生性格").grid(row=0, column=0, sticky="w", padx=(0, 8))
        self.student_type_box = ttk.Combobox(type_frame, textvariable=self.student_type_var, values=STUDENT_TYPE_NAMES, state="readonly", width=16)
        self.student_type_box.grid(row=0, column=1, sticky="w")
        ttk.Label(type_frame, text="学生状态").grid(row=0, column=2, sticky="w", padx=(20, 8))
        ttk.Combobox(type_frame, textvariable=self.student_attitude_var, values=ATTITUDE_NAMES, state="readonly", width=16).grid(row=0, column=3, sticky="w")

        params = ttk.LabelFrame(self.student_detail, text="六项基础属性", padding=10)
        params.pack(fill="x", pady=(0, 10))
        self._entry_grid(params, PARAM_NAMES, self.student_param_vars, PARAM_MAX)
        self.add_help(
            params,
            f"运动、艺术、社交、魅力、IT、精神的游戏上限均为 {PARAM_MAX}。\n\n"
            f"小于 0 或大于 {PARAM_MAX} 的输入会被拒绝，不会写入游戏。",
        ).grid(row=0, column=6, rowspan=3, padx=(4, 0), sticky="ne")
        subjects = ttk.LabelFrame(self.student_detail, text="五项学科成绩", padding=10)
        subjects.pack(fill="x", pady=(0, 10))
        self._entry_grid(subjects, SUBJECT_NAMES, self.student_subject_vars, SUBJECT_MAX)
        ttk.Button(self.student_detail, text="应用当前学生修改", style="Accent.TButton", command=self.apply_student).pack(anchor="w", pady=(4, 4))
        ttk.Label(self.student_detail, text="顶部按钮处理全部已勾选学生；此处仅保存当前展开的学生。", style="Hint.TLabel").pack(anchor="w")

    def _build_teachers(self, page):
        content = self._build_people_page(page, "teacher", (
            ("学科能力拉满到 99999", lambda: self.maximize_teachers_subjects(99999)),
            ("学科能力拉满到 999", lambda: self.maximize_teachers_subjects(999)),
            ("批量装备老师技能", self.batch_apply_teacher_skill),
        ))
        self.teacher_batch_skill_combo = ttk.Combobox(
            self.teacher_batch,
            textvariable=self.teacher_batch_skill_var,
            state="readonly",
            width=20,
        )
        self.teacher_batch_skill_combo.pack(side="left")
        self.teacher_detail = ttk.Frame(content)
        level = ttk.LabelFrame(self.teacher_detail, text="授课能力", padding=10)
        level.pack(fill="x", pady=(0, 10))
        ttk.Label(level, text="授课等级").grid(row=0, column=0, sticky="w", padx=(0, 8))
        ttk.Entry(level, textvariable=self.teacher_level_var, width=10).grid(row=0, column=1, sticky="w")
        ttk.Label(level, textvariable=self.teacher_hint_var).grid(row=0, column=2, padx=(8, 0), sticky="w")
        ttk.Label(level, text="班导").grid(row=1, column=0, sticky="w", padx=(0, 8), pady=(6, 0))
        ttk.Label(level, textvariable=self.teacher_homeroom_var).grid(row=1, column=1, columnspan=2, sticky="w", pady=(6, 0))
        ttk.Label(level, text="顾问").grid(row=2, column=0, sticky="w", padx=(0, 8), pady=(6, 0))
        ttk.Label(level, textvariable=self.teacher_advisor_var).grid(row=2, column=1, columnspan=2, sticky="w", pady=(6, 0))
        subjects = ttk.LabelFrame(self.teacher_detail, text="五项学科能力", padding=10)
        subjects.pack(fill="x", pady=(0, 10))
        self._entry_grid(subjects, SUBJECT_NAMES, self.teacher_subject_vars, TEACHER_SUBJECT_MAX)

        skills = ttk.LabelFrame(self.teacher_detail, text="特殊技能", padding=10)
        skills.pack(fill="x", pady=(0, 10))
        skills.columnconfigure(0, weight=1)
        skill_list = ttk.Frame(skills)
        skill_list.grid(row=0, column=0, sticky="ew")
        skill_list.columnconfigure(0, weight=1)
        self.teacher_skill_tree = ttk.Treeview(
            skill_list,
            columns=("name", "owned", "active"),
            show="headings",
            selectmode="browse",
            height=8,
        )
        for column, title in zip(("name", "owned", "active"), ("技能名称", "拥有状态", "装备状态")):
            self.teacher_skill_tree.heading(column, text=title)
        self.teacher_skill_tree.column("name", width=300, minwidth=180, stretch=True, anchor="w")
        self.teacher_skill_tree.column("owned", width=110, minwidth=90, stretch=False, anchor="center")
        self.teacher_skill_tree.column("active", width=110, minwidth=90, stretch=False, anchor="center")
        self.teacher_skill_tree.grid(row=0, column=0, sticky="ew")
        scroll = ttk.Scrollbar(skill_list, orient="vertical", command=self.teacher_skill_tree.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.teacher_skill_tree.configure(yscrollcommand=scroll.set)
        skill_buttons = ttk.Frame(skills)
        skill_buttons.grid(row=1, column=0, sticky="w", pady=(8, 0))
        ttk.Button(skill_buttons, text="为当前老师装备选中技能", style="Accent.TButton", command=self.apply_current_teacher_skill).pack(side="left")

        ttk.Button(self.teacher_detail, text="应用当前老师修改", style="Accent.TButton", command=self.apply_teacher).pack(anchor="w", pady=(4, 4))
        ttk.Label(self.teacher_detail, text="特殊技能同时只能装备一个；此处仅修改当前展开的老师。批量装备请用上方下拉框选择技能后点击“批量装备老师技能”。", style="Hint.TLabel", wraplength=600, justify="left").pack(anchor="w")

    def _build_misc(self, page):
        page.columnconfigure(0, weight=3)
        page.columnconfigure(1, weight=2)
        page.rowconfigure(0, weight=1)

        left = ttk.Frame(page)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        left.columnconfigure(0, weight=1)
        left.rowconfigure(2, weight=1)

        tools = ttk.Frame(left)
        tools.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        ttk.Button(tools, text="刷新建筑与奖杯", command=lambda: self.refresh_misc()).pack(side="left")
        ttk.Checkbutton(tools, text="仅显示未获取/未达成", variable=self.misc_only_missing_var, command=self.render_misc_tree).pack(side="left", padx=(10, 0))
        ttk.Button(tools, text="全展开", command=lambda: self._set_misc_tree_open(True)).pack(side="left", padx=(10, 4))
        ttk.Button(tools, text="全折叠", command=lambda: self._set_misc_tree_open(False)).pack(side="left")

        ttk.Label(
            left,
            text="左列名称带 ✓ 为已获取、✗ 为未获取；支持 Ctrl/Shift 多选建筑。点选后在右侧 Tab 标签页查看条件详解或修改。",
            style="Hint.TLabel",
            wraplength=640,
            justify="left",
        ).grid(row=1, column=0, sticky="ew", pady=(0, 4))

        tree_frame = ttk.Frame(left)
        tree_frame.grid(row=2, column=0, sticky="nsew")
        tree_frame.columnconfigure(0, weight=1)
        tree_frame.rowconfigure(0, weight=1)
        self.misc_tree = ttk.Treeview(
            tree_frame,
            columns=("state", "cond"),
            show="tree headings",
            selectmode="extended",
        )
        self.misc_tree.heading("#0", text="名称")
        self.misc_tree.heading("state", text="状态")
        self.misc_tree.heading("cond", text="获取条件摘要 / 进度")
        self.misc_tree.column("#0", width=215, minwidth=130, stretch=False, anchor="w")
        self.misc_tree.column("state", width=72, minwidth=64, stretch=False, anchor="center")
        self.misc_tree.column("cond", width=350, minwidth=180, stretch=True, anchor="w")
        self.misc_tree.tag_configure("missing", foreground="#b71c1c")
        self.misc_tree.tag_configure("owned", foreground="#374151")
        self.misc_tree.tag_configure("group", background="#eef3f8")
        self.misc_tree.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(tree_frame, orient="vertical", command=self.misc_tree.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.misc_tree.configure(yscrollcommand=scroll.set)
        self.misc_tree.bind("<<TreeviewSelect>>", self._on_misc_tree_select)
        ttk.Label(left, textvariable=self.misc_tree_summary_var, style="Hint.TLabel").grid(row=3, column=0, sticky="w", pady=(6, 0))

        right = ttk.Frame(page)
        right.grid(row=0, column=1, sticky="nsew")
        right.columnconfigure(0, weight=1)
        right.rowconfigure(2, weight=1)

        head = ttk.LabelFrame(right, text="当前查看 / 选中说明", padding=8)
        head.grid(row=0, column=0, sticky="ew")
        head.columnconfigure(0, weight=1)
        ttk.Label(head, textvariable=self.misc_detail_title_var, style="Heading.TLabel", wraplength=460, justify="left").grid(row=0, column=0, sticky="ew")
        ttk.Label(head, textvariable=self.misc_detail_status_var, style="Hint.TLabel", wraplength=460, justify="left").grid(row=1, column=0, sticky="ew", pady=(4, 0))

        self.misc_right_nb = ttk.Notebook(right)
        self.misc_right_nb.grid(row=2, column=0, sticky="nsew", pady=(8, 0))

        tab_detail = ttk.Frame(self.misc_right_nb, padding=6)
        tab_detail.columnconfigure(0, weight=1)
        tab_detail.rowconfigure(0, weight=1)
        self.misc_right_nb.add(tab_detail, text="条件与达成说明")
        self.misc_detail_text = tk.Text(tab_detail, wrap="word", font=self.font_base, state="disabled", background="#ffffff", relief="solid", borderwidth=1)
        self.misc_detail_text.grid(row=0, column=0, sticky="nsew")
        detail_scroll = ttk.Scrollbar(tab_detail, orient="vertical", command=self.misc_detail_text.yview)
        detail_scroll.grid(row=0, column=1, sticky="ns")
        self.misc_detail_text.configure(yscrollcommand=detail_scroll.set)

        tab_edit = ttk.Frame(self.misc_right_nb, padding=8)
        self.misc_right_nb.add(tab_edit, text="建筑获取修改")
        tab_edit.columnconfigure(0, weight=1)

        sel_box = ttk.LabelFrame(tab_edit, text="选中的建筑", padding=10)
        sel_box.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        ttk.Label(sel_box, textvariable=self.misc_sel_summary_var, wraplength=460, justify="left").pack(fill="x")

        direct_box = ttk.LabelFrame(tab_edit, text="1. 修改获取状态（直接写数据字段）", padding=10)
        direct_box.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        direct_btns = ttk.Frame(direct_box)
        direct_btns.pack(fill="x")
        ttk.Button(direct_btns, text="直接设为已获取", command=lambda: self.apply_misc_state(True)).pack(side="left", padx=(0, 8))
        ttk.Button(direct_btns, text="设为未获取", command=lambda: self.apply_misc_state(False)).pack(side="left")
        ttk.Label(
            direct_box,
            text="直接写入建筑的 state_（0=未发现/未获取，1=已发现/已获取）与 _new_ 标记（与游戏 ChangeState 写入字段一致），立即影响建造菜单显示，不弹窗、不修改游戏代码。",
            style="Hint.TLabel",
            wraplength=460,
            justify="left",
        ).pack(fill="x", pady=(6, 0))

        native_box = ttk.LabelFrame(tab_edit, text="2. 原生方式获取（游戏内正弹窗）", padding=10)
        native_box.grid(row=2, column=0, sticky="ew", pady=(0, 10))
        ttk.Button(native_box, text="原生方式获取选中建筑（游戏弹窗）", style="Accent.TButton", command=self.apply_misc_native).pack(anchor="w")
        ttk.Label(
            native_box,
            text="按游戏研究/事件的相同方式执行原生「建築(id)」脚本，由游戏主线程亲自弹出游戏原生新建筑窗口（TYPE_NEW_BUILD）；你在游戏中关闭该窗口时，游戏自己完成正式解锁。仅处理当前未获取建筑（已获取的自动跳过，避免重复发放）。",
            style="Hint.TLabel",
            wraplength=460,
            justify="left",
        ).pack(fill="x", pady=(6, 0))
        queue_row = ttk.Frame(native_box)
        queue_row.pack(fill="x", pady=(8, 0))
        ttk.Button(queue_row, text="刷新状态与队列", command=lambda: self.refresh_misc()).pack(side="left")
        ttk.Label(native_box, textvariable=self.misc_queue_var, style="Hint.TLabel", wraplength=460, justify="left").pack(fill="x", pady=(6, 0))

        ttk.Label(
            tab_edit,
            text="安全说明：首次写入前自动备份存档；以上方式均不修改游戏机器码或游戏文件。奖杯/成就仅展示条件说明，不提供直接修改完成状态。",
            style="Hint.TLabel",
            wraplength=460,
            justify="left",
        ).grid(row=3, column=0, sticky="ew", pady=(4, 0))

    def _set_misc_detail_text(self, text):
        self.misc_detail_text.configure(state="normal")
        self.misc_detail_text.delete("1.0", "end")
        self.misc_detail_text.insert("1.0", text)
        self.misc_detail_text.configure(state="disabled")

    def _set_misc_tree_open(self, is_open):
        for item in self.misc_tree.get_children():
            self._open_misc_recursive(item, is_open)

    def _open_misc_recursive(self, item, is_open):
        self.misc_tree.item(item, open=is_open)
        for child in self.misc_tree.get_children(item):
            self._open_misc_recursive(child, is_open)

    def _on_notebook_tab_changed(self, _event=None):
        if self._closing or self._busy is not None or not self._connected:
            return
        try:
            current = self.nametowidget(self.notebook.select())
        except (tk.TclError, KeyError):
            return
        if current is self.misc_page:
            self.refresh_misc(quiet=True)

    @staticmethod
    def _clean_misc_text(text, goal=None, line_break="\n"):
        if not text:
            return ""
        s = text.replace("<br/>", line_break).replace("<br>", line_break)
        if goal is not None:
            s = s.replace("<0>", str(goal))
        s = s.replace("<name>", "学生")
        s = re.sub(r"<[^>]+>", "", s)
        s = "".join(ch for ch in s if ord(ch) >= 32 or ch == "\n")
        if line_break == " ":
            s = re.sub(r"\s+", " ", s)
        return s.strip()

    def _update_misc_queue_label(self):
        if not self.misc_data:
            self.misc_queue_var.set("原生脚本队列：未读取")
            return
        q = self.misc_data.get("queue", {})
        queued = q.get("queued", -1)
        top_label = q.get("topLabel", "未知")
        if q.get("topIsGameForm"):
            tip = "当前游戏处于校园主界面，入队的原生脚本会立即执行并弹出原生窗口。"
        else:
            tip = f"当前游戏顶层窗口为 {top_label}（非校园主界面）。已入队脚本会安全等待；关闭游戏内当前窗口并返回校园主界面后自动执行弹窗。"
        self.misc_queue_var.set(f"原生脚本队列中待执行数：{queued}。{tip}")

    def refresh_misc(self, quiet=False):
        def done(data):
            self.misc_data = data
            self.render_misc_tree()
            self._update_misc_queue_label()
            self._update_misc_detail_for_selection()
            if not quiet:
                b_missing = sum(1 for b in data["buildings"] if b["state"] == 0)
                t_missing = sum(1 for t in data["trophies"] if not t["complete"])
                self.status_var.set(f"已刷新建筑与奖杯：未获取建筑 {b_missing} 项，未达成奖杯 {t_missing} 项")
        self._submit("刷新建筑与奖杯", lambda game: game.read_misc(), done, quiet=quiet, background=quiet)

    def render_misc_tree(self):
        tree = self.misc_tree
        yview = tree.yview()[0]
        selected = set(tree.selection())
        tree.delete(*tree.get_children())
        self.misc_tree_meta.clear()
        if not self.misc_data:
            tree.insert("", "end", iid="misc-placeholder", text="尚未读取数据", values=("", ""))
            return

        only_missing = self.misc_only_missing_var.get()
        buildings = self.misc_data.get("buildings", [])
        b_total_missing = sum(1 for b in buildings if b["state"] == 0)
        b_root = tree.insert("", "end", iid="grp-b-all", text=f"建筑（未获取 {b_total_missing} / 共 {len(buildings)}）", open=True, tags=("group",), values=("", "按游戏建造分类"))
        self.misc_tree_meta["grp-b-all"] = {}

        groups = {}
        for b in buildings:
            groups.setdefault(b.get("cat", -1), []).append(b)
        cat_order = [k for k, _ in MISC_CAT_ORDER] + sorted(k for k in groups if k not in {x[0] for x in MISC_CAT_ORDER})
        cat_names = dict(MISC_CAT_ORDER)

        for cat in cat_order:
            items = groups.get(cat, [])
            if not items:
                continue
            items_sorted = sorted(items, key=lambda x: x["id"])
            visible = [b for b in items_sorted if (not only_missing or b["state"] == 0)]
            miss_cnt = sum(1 for b in items_sorted if b["state"] == 0)
            if not visible:
                continue
            gname = "其他/底材" if cat == -1 else cat_names.get(cat, f"其他分类 {cat}")
            giid = f"grp-b-cat-{cat}"
            tree.insert(b_root, "end", iid=giid, text=f"{gname}（未获取 {miss_cnt} / {len(items_sorted)}）", open=(miss_cnt > 0 or only_missing), tags=("group",), values=("", ""))
            self.misc_tree_meta[giid] = {}
            for b in visible:
                bid = b["id"]
                info = BUILDING_INFO.get(bid, {})
                unlocked = b["state"] != 0
                name = self._display_name(b["name"], f"建筑 {bid}")
                mark = "✓ " if unlocked else "✗ "
                state_txt = "已获取" if unlocked else "未获取"
                cond = info.get("summary", "解锁状态见详情")
                tree.insert(giid, "end", iid=f"b-{bid}", text=mark + name, values=(state_txt, cond), tags=("owned" if unlocked else "missing",))
                self.misc_tree_meta[f"b-{bid}"] = {"kind": "building", "id": bid}

        trophies = sorted(self.misc_data.get("trophies", []), key=lambda t: (t.get("sort", 0), t["id"]))
        t_total_missing = sum(1 for t in trophies if not t["complete"])
        t_visible = [t for t in trophies if (not only_missing or not t["complete"])]
        if t_visible:
            t_root = tree.insert("", "end", iid="grp-t-all", text=f"奖杯/成就（未达成 {t_total_missing} / 共 {len(trophies)}）", open=True, tags=("group",), values=("", "奖杯条件说明"))
            self.misc_tree_meta["grp-t-all"] = {}
            for t in trophies:
                if t not in t_visible:
                    continue
                tid = t["id"]
                done_flag = t["complete"]
                cond = self._clean_misc_text(t.get("explain", ""), t.get("goal"), line_break="")
                name = self._display_name(t["name"], f"奖杯 {tid}")
                tree.insert(
                    t_root,
                    "end",
                    iid=f"t-{tid}",
                    text=("✓ " if done_flag else "✗ ") + name,
                    values=("已达成" if done_flag else "未达成", f"{cond}（{t['current']}/{t['goal']}）"),
                    tags=("owned" if done_flag else "missing",),
                )
                self.misc_tree_meta[f"t-{tid}"] = {"kind": "trophy", "id": tid}

        valid_sel = [iid for iid in selected if tree.exists(iid)]
        if valid_sel:
            tree.selection_set(valid_sel)
        tree.yview_moveto(yview)
        self.misc_tree_summary_var.set(f"建筑未获取 {b_total_missing}/{len(buildings)} · 奖杯未达成 {t_total_missing}/{len(trophies)} · 当前显示 {'仅未获取项' if only_missing else '全部项'}")
        self._update_misc_detail_for_selection()

    def _on_misc_tree_select(self, _event=None):
        self._update_misc_detail_for_selection()

    def _selected_misc_ids(self):
        building_ids = []
        trophy_ids = []
        for iid in self.misc_tree.selection():
            meta = self.misc_tree_meta.get(iid) or {}
            if meta.get("kind") == "building":
                if meta["id"] not in building_ids:
                    building_ids.append(meta["id"])
            elif meta.get("kind") == "trophy":
                if meta["id"] not in trophy_ids:
                    trophy_ids.append(meta["id"])
        return building_ids, trophy_ids

    def _update_misc_detail_for_selection(self):
        if not self.misc_data:
            return
        building_ids, trophy_ids = self._selected_misc_ids()
        by_b = {b["id"]: b for b in self.misc_data.get("buildings", [])}
        by_t = {t["id"]: t for t in self.misc_data.get("trophies", [])}

        if building_ids:
            names = [self._display_name(by_b[i]["name"], f"建筑 {i}") for i in building_ids if i in by_b]
            shown = "、".join(names[:6]) + (f" 等 {len(names)} 个" if len(names) > 6 else "")
            extra = f"（另选中了 {len(trophy_ids)} 个奖杯，不参与修改）" if trophy_ids else ""
            self.misc_sel_summary_var.set(f"已选中 {len(building_ids)} 个建筑：{shown}{extra}")
        elif trophy_ids:
            self.misc_sel_summary_var.set("当前选中的是奖杯/成就。奖杯仅提供条件与达成说明；如需修改建筑，请在左侧选择建筑。")
        else:
            self.misc_sel_summary_var.set("请先在左侧选择要修改的建筑（可多选）")

        # Choose focused item for detail pane
        focus = self.misc_tree.focus()
        meta = self.misc_tree_meta.get(focus) or {}
        if meta.get("kind") == "building":
            b = by_b.get(meta["id"])
            if b is None:
                return
            self._show_misc_building_detail(b, by_b)
        elif meta.get("kind") == "trophy":
            t = by_t.get(meta["id"])
            if t is None:
                return
            self._show_misc_trophy_detail(t)
        elif building_ids and building_ids[0] in by_b:
            self._show_misc_building_detail(by_b[building_ids[0]], by_b)
        elif trophy_ids and trophy_ids[0] in by_t:
            self._show_misc_trophy_detail(by_t[trophy_ids[0]])

    def _show_misc_building_detail(self, b, by_b):
        bid = b["id"]
        info = BUILDING_INFO.get(bid, {"summary": "暂无静态条件摘要", "detail": "该建筑暂无预置条件详情。", "researchIdx": [], "researchLabels": []})
        cat_names = dict(MISC_CAT_ORDER)
        name = self._display_name(b["name"], f"建筑 {bid}")
        unlocked = b["state"] != 0
        self.misc_detail_title_var.set(f"建筑：{name}（ID {bid}）")
        self.misc_detail_status_var.set(f"状态：{'已获取（state_=1）' if unlocked else '未获取（state_=0）'} · 分类：{cat_names.get(b.get('cat'), str(b.get('cat')))}")

        live_lines = [
            f"当前建筑获取状态：{'已获取 / 已解锁' if unlocked else '未获取 / 未解锁'}（state_={b['state']}，_new_={b['isNew']}，acquired_={b.get('acquired', 0)}）",
        ]
        r_states = self.misc_data.get("researchStates", [])
        for idx, rname in zip(info.get("researchIdx", []), info.get("researchLabels", [])):
            if 0 <= idx < len(r_states):
                st = r_states[idx]
                st_name = MISC_RESEARCH_STATE_NAMES.get(st, f"状态值 {st}")
                live_lines.append(f"关联研究要求「{rname}」当前研究状态：{st_name}")
        live_lines.append("提示：直接修改「设为已获取」后建造菜单立即可建；「原生方式获取」则由游戏弹出原生新建筑窗口，关闭窗口时游戏正式解锁。")

        text = (
            "【获取条件摘要】\n"
            + info.get("summary", "")
            + "\n\n【当前存档实时状态】\n"
            + "\n".join(live_lines)
            + "\n\n"
            + info.get("detail", "")
        )
        self._set_misc_detail_text(text)

    def _show_misc_trophy_detail(self, t):
        tid = t["id"]
        name = self._display_name(t["name"], f"奖杯 {tid}")
        goal = t.get("goal", 0)
        explain_clean = self._clean_misc_text(t.get("explain", ""), goal, line_break="")
        complete_clean = self._clean_misc_text(t.get("completeText", ""), goal, line_break="")
        guide = TROPHY_GUIDE.get(tid, "按照游戏内条件说明完成对应目标即可达成。")
        guide = guide.replace("goal", str(goal)).replace("current", str(t.get("current", 0)))
        self.misc_detail_title_var.set(f"奖杯/成就：{name}（ID {tid}）")
        self.misc_detail_status_var.set(f"状态：{'已达成' if t['complete'] else '未达成'} · 游戏内进度计数：{t['current']} / {goal}")
        text = (
            f"【奖杯/成就名称】\n{name}\n\n"
            f"【游戏内获取条件说明】\n{explain_clean}\n\n"
            f"【当前进度】\n计数：{t['current']} / {goal} · 达成状态：{'已达成' if t['complete'] else '未达成'}\n\n"
            f"【达成后的游戏内文本】\n{complete_clean}\n\n"
            f"【详细说明：如何达成该条件】\n{guide}\n\n"
            "【备注】\n本页对奖杯/成就只做条件说明与进度查看，不直接篡改其达成标记，以避免影响游戏内奖励或平台成就统计。可通过修改器其他分页辅助提升学生、老师或资源后正常游玩达成。"
        )
        self._set_misc_detail_text(text)

    def apply_misc_state(self, unlocked):
        building_ids, _ = self._selected_misc_ids()
        if not building_ids:
            self.status_var.set("请先在左侧树中选择一个或多个建筑")
            return
        if len(building_ids) > 200:
            self.status_var.set("单次最多直接修改 200 项建筑，请分批操作")
            return

        def done(data):
            self.misc_data = data
            self.render_misc_tree()
            self._update_misc_queue_label()
            self.status_var.set(f"已成功将 {len(building_ids)} 项建筑设为{'已获取' if unlocked else '未获取'}并回读验证")
        self._submit(f"建筑设为{'已获取' if unlocked else '未获取'}", lambda game: game.set_buildings_unlocked(building_ids, unlocked), done)

    def apply_misc_native(self):
        building_ids, _ = self._selected_misc_ids()
        if not building_ids:
            self.status_var.set("请先在左侧树中选择一个或多个未获取的建筑")
            return
        if len(building_ids) > 30:
            self.status_var.set("原生弹窗方式单次最多 30 项建筑，请分批选择后重试")
            return

        def done(data):
            queued = data.pop("nativeQueued", 0)
            skipped = data.pop("nativeSkipped", 0)
            data.pop("nativeTexts", None)
            self.misc_data = data
            self.render_misc_tree()
            self._update_misc_queue_label()
            if queued == 0:
                self.status_var.set(f"所选 {skipped} 项建筑均已获取，已自动跳过以避免重复发放")
            else:
                q = data.get("queue", {})
                suffix = "" if q.get("topIsGameForm") else f"（当前游戏前台为 {q.get('topLabel', '其他窗口')}，返回校园主界面后自动弹窗）"
                self.status_var.set(f"已提交 {queued} 项原生解锁脚本（跳过已获取 {skipped} 项），游戏将弹出原生窗口{suffix}")
            self.after(1500, lambda: self._auto_poll_misc_once())
            self.after(4000, lambda: self._auto_poll_misc_once())
        self._submit("原生方式解锁建筑", lambda game: game.unlock_buildings_native(building_ids), done)

    def _auto_poll_misc_once(self):
        if self._connected and not self._closing and self._busy is None:
            self.refresh_misc(quiet=True)

    def add_help(self, parent, text):
        label = ttk.Label(parent, text="？", foreground="#1769aa", cursor="question_arrow", takefocus=1)
        self.tooltips.append(Tooltip(label, text))
        return label

    def _entry_grid(self, parent, names, variables, maximum):
        parent.columnconfigure(1, weight=1)
        parent.columnconfigure(4, weight=1)
        for index, (name, variable) in enumerate(zip(names, variables)):
            row, group = divmod(index, 2)
            ttk.Label(parent, text=name).grid(row=row, column=group * 3, padx=(0, 8), pady=4, sticky="w")
            ttk.Entry(parent, textvariable=variable, width=12).grid(row=row, column=group * 3 + 1, pady=4, sticky="ew")
            ttk.Label(parent, text=f"/ {maximum}").grid(row=row, column=group * 3 + 2, padx=(8, 16), pady=4, sticky="w")

    def _route_wheel(self, event):
        widget = event.widget
        while widget is not None:
            if isinstance(widget, (ttk.Combobox, ttk.Entry, ttk.Spinbox)):
                return None
            if isinstance(widget, ScrollPage):
                return widget.wheel(event)
            widget = getattr(widget, "master", None)
        return None

    def _recolor_status(self, *_args):
        text = self.status_var.get()
        level = "Error" if "失败" in text or "无法" in text else "Ok" if "成功" in text or text.startswith("已") else "Info"
        self.status_label.configure(style=f"Status.{level}.TLabel")

    def _submit(self, title, operation, success=None, failure=None, quiet=False, require_connection=True, background=False):
        if self._closing:
            return False
        if self._busy is not None and not background:
            if not quiet:
                self.status_var.set(f"正在{self._busy}，请等待完成")
            return False
        if require_connection and not self._connected:
            if not quiet:
                self.status_var.set("请先连接游戏")
            return False
        self._job_serial += 1
        if not background:
            self._busy = title
        self._callbacks[self._job_serial] = (title, success, failure, quiet, background)
        self.worker.jobs.put((self._job_serial, operation))
        if not background:
            self._set_controls_busy(True)
        if not quiet:
            self.status_var.set(f"正在{title}……")
        return True

    def _set_controls_busy(self, busy):
        def visit(widget):
            if isinstance(widget, (ttk.Button, ttk.Checkbutton, ttk.Combobox, ttk.Entry, ttk.Spinbox)):
                widget.state(["disabled"] if busy else ["!disabled"])
            for child in widget.winfo_children():
                visit(child)
        visit(self.notebook)

    def _poll_worker(self):
        while True:
            try:
                kind, payload = self.worker.results.get_nowait()
            except queue.Empty:
                break
            if kind == "closed":
                self.destroy()
                return
            if kind == "close_error":
                self._closing = False
                self.status_var.set(f"关闭失败：{payload}")
                continue
            if kind == "event":
                if payload.get("type") == "detached":
                    self._reset_connection()
                    self.status_var.set(f"游戏连接已断开：{payload.get('message', '')}")
                continue
            token, value, error = payload
            title, success, failure, quiet, background = self._callbacks.pop(token)
            if not background:
                self._busy = None
                self._set_controls_busy(False)
            if self._closing:
                continue
            if error is not None:
                if failure:
                    failure(error)
                if not quiet:
                    self.status_var.set(f"{title}失败")
                    messagebox.showerror(f"{title}失败", str(error), parent=self)
            elif success:
                success(value)
        self.after(50, self._poll_worker)

    def connect(self):
        if self._busy is not None:
            return
        self._reset_connection()
        def run(game):
            game.connect()
            try:
                return game.pid, game.read_state(), None
            except Exception as exc:
                return game.pid, None, str(exc)
        def done(result):
            pid, state, error = result
            self._connected = True
            self.process_var.set(f"已连接：{GAME_NAME}（PID {pid}）")
            if error:
                self.status_var.set(f"游戏已连接，读取失败：{error}")
            else:
                self.update_state(state)
                self.status_var.set("已连接并读取学生、老师、技能和道具")
        self._submit("连接游戏", run, done, require_connection=False)

    def disconnect(self):
        self._stop_resource_locks()
        self._submit("断开游戏", lambda game: game.close(), lambda _value: self._disconnected(), require_connection=False)

    def _disconnected(self):
        self._reset_connection()
        self.status_var.set("已断开游戏")

    def _reset_connection(self):
        self._connected = False
        self._stop_resource_locks()
        self.snapshot = None
        self.student_id = None
        self.teacher_id = None
        self.checked_student_ids.clear()
        self.checked_teacher_ids.clear()
        self._people_initialized.clear()
        for group in self._tree_collapsed.values():
            group.clear()
        for group in self._tree_row_meta.values():
            group.clear()
        self.process_var.set("未连接")
        self.high_speed_var.set(False)
        self.lesson_boost_var.set("0")
        self.teacher_batch_skill_var.set(TEACHER_SKILL_PLACEHOLDER)
        self.teacher_batch_skill_combo.configure(values=[])
        self.student_tree.delete(*self.student_tree.get_children())
        self.teacher_tree.delete(*self.teacher_tree.get_children())
        self._clear_people_forms()
        self.checked_item_ids.clear()
        self.item_tree.delete(*self.item_tree.get_children())
        self.item_value_var.set("")
        self.item_limit_var.set("/ -")
        self.item_summary_var.set("请勾选要修改的道具")
        self.misc_data = None
        self.misc_tree_meta.clear()
        self.misc_tree.delete(*self.misc_tree.get_children())
        self.misc_tree_summary_var.set("请连接游戏后切换到本页或点击“刷新建筑与奖杯”")
        self.misc_detail_title_var.set("未选择项目")
        self.misc_detail_status_var.set("连接游戏后显示建筑与奖杯的获取状态。")
        self.misc_sel_summary_var.set("请先在左侧选择要修改的建筑")
        self.misc_queue_var.set("原生脚本队列：未读取")
        self._set_misc_detail_text("尚未读取数据。请连接游戏后点击“刷新建筑与奖杯”，或从其他分页切换回本页自动刷新。")

    def refresh(self):
        def done(state):
            self.update_state(state)
            self.status_var.set("已刷新学生、老师、技能和道具")
        self._submit("刷新名单", lambda game: game.read_state(), done)

    def update_state(self, state):
        self.snapshot = state
        self.high_speed_var.set(state["highSpeedUnlocked"])
        self.lesson_boost_var.set(str(state["lessonBoost"]))
        self.teacher_batch_skill_combo.configure(values=[self._display_name(skill["name"], f"技能 {skill['id']}") for skill in state.get("skills", [])])
        self.teacher_batch_skill_var.set(TEACHER_SKILL_PLACEHOLDER)
        self._update_people("student")
        self._update_people("teacher")
        self.render_items()

    @staticmethod
    def _display_name(value, fallback):
        if not value or "\ufffd" in value:
            return fallback
        cleaned = "".join(char for char in value if ord(char) >= 32).strip()
        return cleaned or fallback

    def _update_people(self, kind, scroll=False):
        people = self.snapshot["students" if kind == "student" else "teachers"]
        ids = [person["id"] for person in people]
        checked = self.checked_student_ids if kind == "student" else self.checked_teacher_ids
        checked.intersection_update(ids)
        selected_id = self.student_id if kind == "student" else self.teacher_id
        if kind not in self._people_initialized and ids:
            selected_id = ids[0]
            checked.add(selected_id)
            self._people_initialized.add(kind)
        if selected_id not in checked:
            selected_id = next((person["id"] for person in people if person["id"] in checked), None)
        if kind == "student":
            self.student_id = selected_id
        else:
            self.teacher_id = selected_id

        headers = self.student_headers if kind == "student" else self.teacher_headers
        for header in headers.values():
            header.destroy()
        headers.clear()
        detail = self.student_detail if kind == "student" else self.teacher_detail
        detail.pack_forget()
        for person in people:
            person_id = person["id"]
            if person_id not in checked:
                continue
            header = ttk.Button(detail.master, command=lambda k=kind, i=person_id: self.focus_person(k, i))
            header.pack(fill="x", pady=(0, 4))
            headers[person_id] = header
        self._sync_person_panels(kind)
        self._render_people_tree(kind)
        tree = self.student_tree if kind == "student" else self.teacher_tree
        if scroll and selected_id is not None and tree.exists(str(selected_id)):
            tree.see(str(selected_id))
        if kind == "student":
            self.load_student_form()
        else:
            self.load_teacher_form()
        if scroll:
            self.after_idle(lambda: self._scroll_current_person(kind))

    def _scroll_current_person(self, kind):
        selected_id = self.student_id if kind == "student" else self.teacher_id
        headers = self.student_headers if kind == "student" else self.teacher_headers
        if selected_id not in headers:
            return
        panel = self.student_panel if kind == "student" else self.teacher_panel
        panel.canvas.update_idletasks()
        height = max(1, panel.content.winfo_reqheight())
        panel.canvas.yview_moveto(headers[selected_id].winfo_y() / height)

    def _sync_person_panels(self, kind):
        people = self.snapshot["students" if kind == "student" else "teachers"]
        selected_id = self.student_id if kind == "student" else self.teacher_id
        headers = self.student_headers if kind == "student" else self.teacher_headers
        detail = self.student_detail if kind == "student" else self.teacher_detail
        for person in people:
            person_id = person["id"]
            if person_id not in headers:
                continue
            name = self._display_name(person["name"], f"{'学生' if kind == 'student' else '老师'} {person_id}")
            if kind == "student":
                score = f"{person['dreamScore']}%" if person["dreamScore"] is not None else "无志愿"
                summary = f"{name} · {person['dreamName']} · {score}"
            else:
                summary = f"{name} · 授课等级 {person['level']}"
            headers[person_id].configure(text=f"{'▼' if person_id == selected_id else '▶'} {summary}")
        detail.pack_forget()
        if selected_id in headers:
            detail.pack(after=headers[selected_id], fill="x", padx=(16, 0), pady=(0, 8))

    def focus_person(self, kind, person_id):
        checked = self.checked_student_ids if kind == "student" else self.checked_teacher_ids
        checked.add(person_id)
        if kind == "student":
            self.student_id = person_id
        else:
            self.teacher_id = person_id
        self._update_people(kind, True)

    @staticmethod
    def _grade_label(grade):
        cn = {1: "一", 2: "二", 3: "三"}.get(grade, str(grade))
        return f"{cn}年级"

    @staticmethod
    def _people_row_prefix(depth, is_group, is_open):
        if not is_group:
            return "    " * (depth + 1)
        arrow = "▼" if is_open else "▶"
        return "    " * depth + arrow + "  "

    def _render_people_tree(self, kind):
        tree = self.student_tree if kind == "student" else self.teacher_tree
        people = self.snapshot["students" if kind == "student" else "teachers"]
        checked = self.checked_student_ids if kind == "student" else self.checked_teacher_ids
        yview = tree.yview()[0]
        tree.delete(*tree.get_children())
        meta = self._tree_row_meta[kind]
        meta.clear()
        collapsed = self._tree_collapsed[kind]

        def leaf(person):
            label = self._display_name(person["name"], f"{'学生' if kind == 'student' else '老师'} {person['id']}")
            if kind == "teacher":
                homeroom = person.get("homeroom") or "未担任"
                extra = f"顾问：{person.get('advisor', '未担任')}" if homeroom == "未担任" else homeroom
                label = f"{label}（{extra}）"
            return (str(person["id"]), label, None, person["id"])

        if kind == "student":
            grades = {}
            unassigned = []
            for person in people:
                match = re.fullmatch(r"(\d+)年(\d+)班", person.get("className") or "")
                if match:
                    g, c = int(match.group(1)), int(match.group(2))
                    grades.setdefault(g, {}).setdefault(c, []).append(person)
                else:
                    unassigned.append(person)
            nodes = []
            for g in sorted(grades):
                classes = [
                    (f"cls-student-{g}-{c}", f"{g}年{c}班", [leaf(p) for p in grades[g][c]], None)
                    for c in sorted(grades[g])
                ]
                nodes.append((f"grp-student-{g}", self._grade_label(g), classes, None))
            if unassigned:
                nodes.append(("grp-student-none", "未分班", [leaf(p) for p in unassigned], None))
        else:
            grades = {}
            unassigned = []
            for person in people:
                homeroom = person.get("homeroom") or "未担任"
                match = re.fullmatch(r"(\d+)年(\d+)班", homeroom)
                if match:
                    grades.setdefault(int(match.group(1)), []).append(person)
                else:
                    unassigned.append(person)
            nodes = []
            for g in sorted(grades):
                members = sorted(grades[g], key=lambda p: p.get("homeroom", ""))
                nodes.append((f"grp-teacher-{g}", self._grade_label(g), [leaf(p) for p in members], None))
            if unassigned:
                nodes.append(("grp-teacher-unassigned", "未担任", [leaf(p) for p in unassigned], None))

        def insert_node(node, parent_iid, depth):
            iid, label, children, person_id = node
            if children is None:
                mark = "☑" if person_id in checked else "☐"
                prefix = self._people_row_prefix(depth, False, False)
                tree.insert(parent_iid, "end", iid=iid, values=(f"{prefix}{mark}  {label}",))
                meta[iid] = (depth, mark, (person_id,), person_id, label)
                return {person_id}
            is_open = iid not in collapsed
            tree.insert(parent_iid, "end", iid=iid, open=is_open, tags=("group",), values=("",))
            member_ids = set()
            for child in children:
                member_ids |= insert_node(child, iid, depth + 1)
            count = sum(1 for mid in member_ids if mid in checked)
            mark = "☑" if member_ids and count == len(member_ids) else ("◪" if count else "☐")
            full_label = f"{label}（{len(member_ids)}人）"
            prefix = self._people_row_prefix(depth, True, is_open)
            tree.item(iid, values=(f"{prefix}{mark}  {full_label}",))
            meta[iid] = (depth, mark, tuple(sorted(member_ids)), None, full_label)
            return member_ids

        for node in nodes:
            insert_node(node, "", 0)

        selected_id = self.student_id if kind == "student" else self.teacher_id
        if selected_id is not None and tree.exists(str(selected_id)):
            tree.selection_set(str(selected_id))
            tree.focus(str(selected_id))
        tree.yview_moveto(yview)

    def _toggle_tree_open(self, kind, iid):
        tree = self.student_tree if kind == "student" else self.teacher_tree
        yview = tree.yview()[0]
        is_open = not bool(tree.item(iid, "open"))
        tree.item(iid, open=is_open)
        collapsed = self._tree_collapsed[kind]
        if is_open:
            collapsed.discard(iid)
        else:
            collapsed.add(iid)
        depth, mark, _, _, label = self._tree_row_meta[kind][iid]
        prefix = self._people_row_prefix(depth, True, is_open)
        tree.item(iid, values=(f"{prefix}{mark}  {label}",))
        tree.yview_moveto(yview)

    def on_people_tree_click(self, event, kind):
        tree = self.student_tree if kind == "student" else self.teacher_tree
        iid = tree.identify_row(event.y)
        if not iid or iid not in self._tree_row_meta[kind]:
            return "break"
        bbox = tree.bbox(iid, "#1")
        if not bbox:
            return "break"
        depth, mark, member_ids, person_id, _ = self._tree_row_meta[kind][iid]
        is_group = person_id is None
        is_open = bool(tree.item(iid, "open")) if is_group else False
        cell_x = bbox[0]
        prefix = self._people_row_prefix(depth, is_group, is_open)
        cb_start = cell_x + self.font_people_tree.measure(prefix)
        cb_end = cb_start + self.font_people_tree.measure(mark) + 4
        checked = self.checked_student_ids if kind == "student" else self.checked_teacher_ids

        if is_group and event.x < cb_start - 2:
            self._toggle_tree_open(kind, iid)
            return "break"
        if event.x <= cb_end + 2:
            if is_group:
                if all(mid in checked for mid in member_ids):
                    checked.difference_update(member_ids)
                else:
                    checked.update(member_ids)
                self._update_people(kind)
            elif person_id in checked:
                checked.remove(person_id)
                self._update_people(kind)
            else:
                self.focus_person(kind, person_id)
            return "break"
        if is_group:
            self._toggle_tree_open(kind, iid)
        else:
            self.focus_person(kind, person_id)
        return "break"

    def select_all_people(self, kind):
        if self.snapshot is None:
            return
        people = self.snapshot["students" if kind == "student" else "teachers"]
        checked = self.checked_student_ids if kind == "student" else self.checked_teacher_ids
        checked.update(person["id"] for person in people)
        selected_id = self.student_id if kind == "student" else self.teacher_id
        if selected_id not in checked and people:
            selected_id = people[0]["id"]
        if kind == "student":
            self.student_id = selected_id
        else:
            self.teacher_id = selected_id
        self._update_people(kind)

    def clear_people(self, kind):
        if self.snapshot is None:
            return
        checked = self.checked_student_ids if kind == "student" else self.checked_teacher_ids
        checked.clear()
        if kind == "student":
            self.student_id = None
        else:
            self.teacher_id = None
        self._update_people(kind)

    def _selected_person(self, kind):
        if self.snapshot is None:
            return None
        selected_id = self.student_id if kind == "student" else self.teacher_id
        people = self.snapshot["students" if kind == "student" else "teachers"]
        return next((person for person in people if person["id"] == selected_id), None)

    def load_student_form(self):
        person = self._selected_person("student")
        self.student_id = person["id"] if person else None
        if person is None:
            self.student_type_var.set("")
            self.student_attitude_var.set("")
            self.student_dream_var.set("未设置")
            self.student_dream_score_var.set("-")
            for var in self.student_param_vars + self.student_subject_vars:
                var.set("")
            return
        category = person["category"]
        self.student_type_var.set(STUDENT_TYPE_NAMES[category] if 0 <= category < len(STUDENT_TYPE_NAMES) else "")
        attitude = person["attitudeRank"]
        self.student_attitude_var.set(ATTITUDE_NAMES[attitude] if 0 <= attitude < len(ATTITUDE_NAMES) else "")
        self.student_dream_var.set(person["dreamName"])
        self.student_dream_score_var.set(f"{person['dreamScore']}%（已满足适配条件）" if person["dreamMatched"] else f"{person['dreamScore']}%")
        for var, value in zip(self.student_param_vars, person["params"]):
            var.set(str(value))
        for var, value in zip(self.student_subject_vars, person["subjects"]):
            var.set(str(value))

    def load_teacher_form(self):
        person = self._selected_person("teacher")
        self.teacher_id = person["id"] if person else None
        if person is None:
            self.teacher_level_var.set("")
            self.teacher_homeroom_var.set("-")
            self.teacher_advisor_var.set("-")
            self.teacher_hint_var.set("/ -")
            for var in self.teacher_subject_vars:
                var.set("")
            self.render_teacher_skills()
            return
        self.teacher_level_var.set(str(person["level"]))
        self.teacher_homeroom_var.set(person["homeroom"])
        self.teacher_advisor_var.set(person["advisor"])
        self.teacher_hint_var.set(f"/ {person['maxLevel']}")
        for var, value in zip(self.teacher_subject_vars, person["subjects"]):
            var.set(str(value))
        self.render_teacher_skills()

    def render_teacher_skills(self):
        tree = self.teacher_skill_tree
        selection = tree.selection()
        selected_id = int(selection[0]) if selection else None
        tree.delete(*tree.get_children())
        person = self._selected_person("teacher")
        if person is None or self.snapshot is None:
            return
        learned = set(person["learnedSkills"])
        active_id = person["activeSkill"]
        owned = learned | ({active_id} if active_id >= 0 else set())
        visible = self.snapshot.get("skills", [])
        if selected_id not in {skill["id"] for skill in visible}:
            selected_id = active_id
        for skill in visible:
            skill_id = skill["id"]
            tree.insert("", "end", iid=str(skill_id), values=(
                self._display_name(skill["name"], f"技能 {skill_id}"),
                "已拥有" if skill_id in owned else "未拥有",
                "当前装备" if skill_id == active_id else "—",
            ))
        if selected_id in {skill["id"] for skill in visible}:
            tree.selection_set(str(selected_id))
            tree.see(str(selected_id))

    def _clear_people_forms(self):
        self.student_type_var.set("")
        self.student_attitude_var.set("")
        self.student_dream_var.set("未设置")
        self.student_dream_score_var.set("-")
        self.teacher_level_var.set("")
        self.teacher_homeroom_var.set("-")
        self.teacher_advisor_var.set("-")
        self.teacher_hint_var.set("/ -")
        for var in self.student_param_vars + self.student_subject_vars + self.teacher_subject_vars:
            var.set("")
        self.teacher_skill_tree.delete(*self.teacher_skill_tree.get_children())
        for headers in (self.student_headers, self.teacher_headers):
            for header in headers.values():
                header.destroy()
            headers.clear()
        self.student_detail.pack_forget()
        self.teacher_detail.pack_forget()

    @staticmethod
    def _parse_int(variable, label, minimum, maximum):
        try:
            value = int(variable.get().strip())
        except ValueError as exc:
            raise ValueError(f"{label}必须是整数") from exc
        if not minimum <= value <= maximum:
            raise ValueError(f"{label}必须在 {minimum} 到 {maximum} 之间")
        return value

    def _show_input_error(self, error):
        self.status_var.set(str(error))
        messagebox.showerror("输入无效", str(error), parent=self)

    def apply_high_speed(self):
        unlocked = self.high_speed_var.get()
        def done(value):
            self.high_speed_var.set(value)
            if self.snapshot is not None:
                self.snapshot["highSpeedUnlocked"] = value
            self.status_var.set("已解锁高速模式" if value else "已取消高速模式解锁")
        def failed(_error):
            self.high_speed_var.set(not unlocked)
        self._submit("修改高速模式解锁", lambda game: game.set_high_speed_unlocked(unlocked), done, failed)

    def apply_lesson_boost(self):
        try:
            value = self._parse_int(self.lesson_boost_var, "特别授课固定提升", 0, LESSON_BOOST_MAX)
        except ValueError as exc:
            self._show_input_error(exc)
            return
        def done(result):
            self.lesson_boost_var.set(str(result))
            if self.snapshot is not None:
                self.snapshot["lessonBoost"] = result
            self.status_var.set(f"特别授课固定提升已设为 {result}")
        self._submit("修改特别授课提升", lambda game: game.set_lesson_boost(value), done)

    def apply_resource(self, key):
        label = dict(RESOURCE_FIELDS)[key]
        try:
            value = self._parse_int(self.resource_vars[key], label, 0, RESOURCE_MAX if key == "money" else POINT_MAX)
        except ValueError as exc:
            self._show_input_error(exc)
            return
        def done(_resources):
            if self.resource_lock_vars[key].get():
                self._resource_lock_targets[key] = value
            self.status_var.set(f"已成功修改{label}")
        self._submit(f"修改{label}", lambda game: game.write_resources({key: value}), done)

    def toggle_resource_lock(self, key):
        label = dict(RESOURCE_FIELDS)[key]
        if not self.resource_lock_vars[key].get():
            self._resource_lock_targets.pop(key, None)
            self.status_var.set(f"已停止锁定{label}")
            return
        if not self._connected:
            self.resource_lock_vars[key].set(False)
            self.status_var.set("请先连接游戏")
            return
        try:
            value = self._parse_int(self.resource_vars[key], label, 0, RESOURCE_MAX if key == "money" else POINT_MAX)
        except ValueError as exc:
            self.resource_lock_vars[key].set(False)
            self._show_input_error(exc)
            return
        def done(_resources):
            self._resource_lock_targets[key] = value
            self._resource_lock_failures = 0
            self._schedule_lock_tick()
            self.status_var.set(f"已锁定{label}，目标值 {value}")
        def failed(_error):
            self.resource_lock_vars[key].set(False)
            self._resource_lock_targets.pop(key, None)
        self._submit(f"锁定{label}", lambda game: game.write_resources({key: value}), done, failed)

    def _lock_tick(self):
        self._lock_timer_id = None
        if self._connected and self._resource_lock_targets:
            targets = dict(self._resource_lock_targets)
            def done(_resources):
                self._resource_lock_failures = 0
            def failed(_error):
                self._resource_lock_failures += 1
                if self._resource_lock_failures >= 3:
                    self._stop_resource_locks()
                    self.status_var.set("资源锁定连续失败，已全部停止；请刷新后重新启用")
            self._submit("资源锁定", lambda game: game.write_resources(targets), done, failed, quiet=True, background=True)
        self._schedule_lock_tick()

    def _schedule_lock_tick(self):
        if self._lock_timer_id is None and self._connected and self._resource_lock_targets and not self._closing:
            self._lock_timer_id = self.after(DEFAULT_LOCK_INTERVAL_MS, self._lock_tick)

    def _stop_resource_locks(self):
        if self._lock_timer_id is not None:
            self.after_cancel(self._lock_timer_id)
            self._lock_timer_id = None
        self._resource_lock_targets.clear()
        self._resource_lock_failures = 0
        for var in self.resource_lock_vars.values():
            var.set(False)

    def render_items(self):
        items = self.snapshot.get("items", []) if self.snapshot else []
        maximum = self.snapshot.get("itemMaximum", 0) if self.snapshot else 0
        self.item_limit_var.set(f"/ {maximum}" if self.snapshot else "/ -")
        visible = [item for item in items if self.show_unowned_var.get() or item["count"] > 0]
        visible_ids = {item["id"] for item in visible}
        self.checked_item_ids.intersection_update(visible_ids)
        self.item_tree.delete(*self.item_tree.get_children())
        for item in visible:
            item_id = item["id"]
            self.item_tree.insert("", "end", iid=str(item_id), values=(
                "☑" if item_id in self.checked_item_ids else "☐",
                self._display_name(item["name"], f"道具 {item_id}"),
                "已拥有" if item["count"] > 0 else "未拥有",
                item["count"],
                maximum,
            ))
        self._update_item_summary()

    def _update_item_summary(self):
        maximum = self.snapshot.get("itemMaximum", 0) if self.snapshot else 0
        visible_count = len(self.item_tree.get_children())
        total_count = len(self.snapshot.get("items", [])) if self.snapshot else 0
        self.item_summary_var.set(
            f"显示 {visible_count}/{total_count} 项 · 已勾选 {len(self.checked_item_ids)} 项 · "
            f"上限 {maximum} · 上限 - 1 = {max(0, maximum - 1)}"
        )

    def toggle_item_check(self, event):
        if self.item_tree.identify_region(event.x, event.y) != "cell" or self.item_tree.identify_column(event.x) != "#1":
            return None
        iid = self.item_tree.identify_row(event.y)
        if iid:
            item_id = int(iid)
            if item_id in self.checked_item_ids:
                self.checked_item_ids.remove(item_id)
            else:
                self.checked_item_ids.add(item_id)
            self.item_tree.set(iid, "checked", "☑" if item_id in self.checked_item_ids else "☐")
            self._update_item_summary()
        return "break"

    def select_all_items(self):
        for iid in self.item_tree.get_children():
            item_id = int(iid)
            self.checked_item_ids.add(item_id)
            self.item_tree.set(iid, "checked", "☑")
        self._update_item_summary()

    def clear_item_selection(self):
        self.checked_item_ids.clear()
        for iid in self.item_tree.get_children():
            self.item_tree.set(iid, "checked", "☐")
        self._update_item_summary()

    def apply_items(self, safe_max):
        item_ids = sorted(self.checked_item_ids)
        if not item_ids:
            self.status_var.set("请先勾选要修改的道具")
            return
        maximum = self.snapshot["itemMaximum"]
        value = None
        if not safe_max:
            try:
                value = self._parse_int(self.item_value_var, "道具数量", 0, maximum)
            except ValueError as exc:
                self._show_input_error(exc)
                return
        def done(data):
            self.snapshot["items"] = data["items"]
            self.snapshot["itemMaximum"] = data["maximum"]
            self.render_items()
            self.status_var.set(f"已成功修改 {len(item_ids)} 项道具并回读验证")
        title = "道具设为上限减一" if safe_max else "批量修改道具"
        self._submit(title, lambda game: game.update_items(item_ids, value, safe_max), done)

    def _apply_to_checked(self, kind, title, operation, on_done=None):
        if self.snapshot is None:
            self.status_var.set("请先连接游戏")
            return
        checked = self.checked_student_ids if kind == "student" else self.checked_teacher_ids
        people = [person for person in self.snapshot["students" if kind == "student" else "teachers"] if person["id"] in checked]
        if not people:
            self.status_var.set(f"请先勾选{'学生' if kind == 'student' else '老师'}")
            return
        def run(game):
            return [operation(game, person) for person in people]
        def done(results):
            self._people_written(kind, results)
            self.status_var.set(f"{title}成功，已处理 {len(results)} 人并回读验证")
            if on_done is not None:
                on_done(results)
        self._submit(title, run, done)

    def maximize_students_params(self):
        self._apply_to_checked("student", "批量拉满学生基础属性", lambda game, person: game.update_student(
            person["id"], person["category"], [PARAM_MAX] * 6, person["subjects"], person["attitudeRank"],
        ))

    def maximize_students_subjects(self):
        self._apply_to_checked("student", "批量拉满学生学科成绩", lambda game, person: game.update_student(
            person["id"], person["category"], person["params"], [SUBJECT_MAX] * 5, person["attitudeRank"],
        ))

    def fit_students_dream(self):
        student_ids = sorted(self.checked_student_ids)
        if not student_ids:
            self.status_var.set("请先勾选学生")
            return
        def done(data):
            self._people_written("student", data["students"])
            skipped = len(student_ids) - len(data["students"])
            self.status_var.set(f"已适配 {len(data['students'])} 名学生并回读合格率，跳过 {skipped} 名未设置志愿的学生")
        self._submit("批量适配目标志愿", lambda game: game.fit_students(student_ids), done)

    def apply_student(self):
        person = self._selected_person("student")
        if person is None:
            self.status_var.set("请先选择学生")
            return
        try:
            category = STUDENT_TYPE_NAMES.index(self.student_type_var.get())
            attitude = ATTITUDE_NAMES.index(self.student_attitude_var.get())
            params = [self._parse_int(var, name, 0, PARAM_MAX) for var, name in zip(self.student_param_vars, PARAM_NAMES)]
            subjects = [self._parse_int(var, name, 0, SUBJECT_MAX) for var, name in zip(self.student_subject_vars, SUBJECT_NAMES)]
        except ValueError as exc:
            self._show_input_error(exc)
            return
        self._submit("修改学生", lambda game: game.update_student(person["id"], category, params, subjects, attitude), lambda value: self._person_written("student", value))

    def maximize_teachers_subjects(self, value):
        self._apply_to_checked("teacher", f"批量设置老师学科能力为 {value}", lambda game, person: game.update_teacher(
            person["id"], person["level"], [value] * 5,
        ))

    def apply_teacher(self):
        person = self._selected_person("teacher")
        if person is None:
            self.status_var.set("请先选择老师")
            return
        try:
            level = self._parse_int(self.teacher_level_var, "授课等级", 1, person["maxLevel"])
            subjects = [self._parse_int(var, name, 0, TEACHER_SUBJECT_MAX) for var, name in zip(self.teacher_subject_vars, SUBJECT_NAMES)]
        except ValueError as exc:
            self._show_input_error(exc)
            return
        self._submit("修改老师", lambda game: game.update_teacher(person["id"], level, subjects), lambda value: self._person_written("teacher", value))

    def _selected_skill_id(self):
        if self.snapshot is None:
            self.status_var.set("请先连接游戏")
            return None
        selection = self.teacher_skill_tree.selection()
        if not selection:
            self.status_var.set("请先选择要装备的技能")
            return None
        return int(selection[0])

    def apply_current_teacher_skill(self):
        person = self._selected_person("teacher")
        if person is None:
            self.status_var.set("请先选择老师")
            return
        skill_id = self._selected_skill_id()
        if skill_id is None:
            return
        self._submit("为当前老师装备技能", lambda game: game.update_teacher_skill(person["id"], skill_id), lambda value: self._person_written("teacher", value))

    def batch_apply_teacher_skill(self):
        if self.snapshot is None:
            self.status_var.set("请先连接游戏")
            return
        skills = self.snapshot.get("skills", [])
        index = self.teacher_batch_skill_combo.current()
        if not 0 <= index < len(skills):
            self.status_var.set("请先在下拉框选择要装备的技能")
            return
        skill = skills[index]
        skill_id = skill["id"]
        self._apply_to_checked(
            "teacher",
            f"批量装备{skill['name']}",
            lambda game, teacher: game.update_teacher_skill(teacher["id"], skill_id),
            on_done=lambda _results: self.teacher_batch_skill_var.set(TEACHER_SKILL_PLACEHOLDER),
        )

    def _people_written(self, kind, people):
        key = "students" if kind == "student" else "teachers"
        written = {person["id"]: person for person in people}
        self.snapshot[key] = [written.get(person["id"], person) for person in self.snapshot[key]]
        self._update_people(kind)

    def _person_written(self, kind, person):
        self._people_written(kind, [person])
        self.status_var.set("已成功修改学生并回读验证" if kind == "student" else "已成功修改老师并回读验证")

    def on_close(self):
        if self._closing:
            return
        if self._busy is not None:
            self.after(100, self.on_close)
            return
        self._closing = True
        self._stop_resource_locks()
        self.worker.jobs.put(None)


if __name__ == "__main__":
    TrainerApp().mainloop()
