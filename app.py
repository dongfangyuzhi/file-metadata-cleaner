"""双击入口。可把一组文件或文件夹拖到 EXE 图标上。"""
from __future__ import annotations

import os
import queue
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from pathlib import Path

import sanitize


NAVY = "#15334B"
TEAL = "#006F65"
GRAY = "#4B6171"
BG = "#F0F4F7"
PAPER = "#FFFFFF"
FONT = "Microsoft YaHei UI"


def shorten(value, size=60):
    value = str(value)
    return value if len(value) <= size else value[:10] + " … " + value[13-size:]


class CleanerApp:
    def __init__(self, win: tk.Tk, initial=()):
        self.win = win
        self.sources = []
        self.override = None
        self.result = None
        self.busy = False
        self.events = queue.Queue()
        self.stop = threading.Event()
        self.walk = tk.BooleanVar(value=True)
        self.selected = tk.StringVar(value="尚未选择文件")
        self.dest = tk.StringVar(value="默认在所选文件所在目录或所选文件夹内新建结果目录")
        self.status = tk.StringVar(value="等待选择")
        win.title("文件属性清理")
        win.configure(bg=BG)
        win.columnconfigure(0, weight=1)
        win.rowconfigure(1, weight=1)
        win.protocol("WM_DELETE_WINDOW", self.close)
        style = ttk.Style(win)
        style.theme_use("clam")
        style.configure("TButton", font=(FONT, 10), padding=(12, 6), relief="flat",
                        background="#E3EDF3", foreground=NAVY, borderwidth=0)
        style.map("TButton", foreground=[("disabled", "#738493")],
                  background=[("active", "#D3E4EF")])
        style.configure("Primary.TButton", font=(FONT, 10, "bold"), background=TEAL,
                        foreground="white", padding=(18, 8))
        style.map("Primary.TButton", background=[("disabled", "#D8E2E8"), ("active", "#005C54")],
                  foreground=[("disabled", "#546D7A")])
        style.configure("TCheckbutton", font=(FONT, 10), background=PAPER, foreground=GRAY)
        style.map("TCheckbutton", background=[("active", PAPER)])
        style.configure("Horizontal.TProgressbar", thickness=6, background=TEAL,
                        borderwidth=0, troughcolor="#DEE8EC", lightcolor=TEAL, darkcolor=TEAL)

        head = tk.Frame(win, bg=NAVY, padx=24, pady=16)
        head.grid(row=0, column=0, sticky="ew")
        tk.Label(head, text="文件属性清理", font=(FONT, 17, "bold"), fg=PAPER,
                 bg=NAVY).pack(anchor="w")
        tk.Label(head, text="Office 文档  /  PDF  /  JPG、PNG、WebP 照片",
                 font=(FONT, 10), fg="#CBE2EF", bg=NAVY).pack(anchor="w", pady=(4, 0))
        tk.Label(head, text="本机处理   ·   保留原件", font=(FONT, 10), fg="#9BE2D2",
                 bg=NAVY).place(relx=1, y=3, anchor="ne")

        body = tk.Frame(win, bg=PAPER, padx=20, pady=14)
        body.grid(row=1, column=0, padx=20, pady=(16, 8), sticky="nsew")
        body.columnconfigure(0, weight=1)
        body.rowconfigure(6, weight=1)
        options = tk.Frame(body, bg=PAPER)
        options.grid(row=0, column=0, sticky="ew")
        self.files = ttk.Button(options, text="选择文件…", command=self.pick_files)
        self.directories = ttk.Button(options, text="选择文件夹…", command=self.pick_folder)
        self.recurse = ttk.Checkbutton(options, text="包含子文件夹", variable=self.walk)
        self.files.pack(side="left")
        self.directories.pack(side="left", padx=10)
        self.recurse.pack(side="right")
        tk.Label(body, textvariable=self.selected, font=(FONT, 10), fg=NAVY, bg=PAPER,
                 anchor="w", width=1).grid(row=1, column=0, sticky="ew", pady=(9, 6))

        destline = tk.Frame(body, bg=PAPER)
        destline.grid(row=2, column=0, sticky="ew", pady=(0, 9))
        tk.Label(destline, text="输出位置", font=(FONT, 10, "bold"), fg=NAVY, bg=PAPER).pack(side="left")
        self.change = ttk.Button(destline, text="更改…", command=self.select_dest, width=6)
        self.change.pack(side="right")
        tk.Label(destline, textvariable=self.dest, font=(FONT, 9), fg=GRAY, bg=PAPER,
                 width=1, anchor="w").pack(side="left", padx=9, expand=True, fill="x")
        ttk.Separator(body).grid(row=3, column=0, sticky="ew")
        tk.Label(body, textvariable=self.status, font=(FONT, 10, "bold"), fg=NAVY,
                 bg=PAPER, width=1, anchor="w").grid(row=4, column=0, sticky="ew", pady=(10, 6))
        self.bar = ttk.Progressbar(body, mode="determinate", maximum=1)
        self.bar.grid(row=5, column=0, sticky="ew", pady=(0, 8))
        log = tk.Frame(body, bg=PAPER)
        log.grid(row=6, column=0, sticky="nsew")
        self.log = tk.Text(log, font=(FONT, 10), wrap="char", bg="#F6F9FB", fg=GRAY,
                           width=74, height=8, borderwidth=0, padx=10, pady=8,
                           spacing3=5, state="disabled", cursor="arrow")
        scroll = ttk.Scrollbar(log, orient="vertical", command=self.log.yview)
        self.log.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.log.pack(side="left", fill="both", expand=True)
        self.log.tag_configure("good", foreground=TEAL)
        self.log.tag_configure("check", foreground="#97510C")
        self.show("移除作者、最后保存者、公司等属性以及照片拍摄位置。\n"
                  "Office 核心属性和自定义属性会清空，引用这些属性的域可能受影响。\n"
                  "检测到数字签名、加密或不支持的格式时跳过。", reset=True)

        foot = tk.Frame(win, bg=BG)
        foot.grid(row=2, column=0, padx=20, pady=(5, 16), sticky="ew")
        self.start = ttk.Button(foot, text="开始清理", style="Primary.TButton", command=self.launch)
        self.start.pack(side="right", padx=(8, 0))
        self.open_result = ttk.Button(foot, text="打开结果", command=self.open_folder, state="disabled")
        self.open_result.pack(side="right")
        tk.Label(foot, text="发送前请复核文件名、正文、批注、修订和附件。\nWindows 文件所有者由系统管理。",
                 bg=BG, fg=GRAY, font=(FONT, 9), justify="left").pack(side="left")
        self.controls = (self.files, self.directories, self.recurse, self.change)
        self.start.state(["disabled"])
        if initial:
            self.select(initial)
        self.win.update_idletasks()
        w = min(win.winfo_reqwidth(), win.winfo_screenwidth() - 40)
        h = min(win.winfo_reqheight(), win.winfo_screenheight() - 95)
        self.win.minsize(w, h)
        self.win.geometry(f"{w}x{h}")

    def show(self, text, reset=False, tag=""):
        self.log.configure(state="normal")
        if reset:
            self.log.delete("1.0", "end")
        self.log.insert("end", text + "\n", tag)
        if int(self.log.index("end-1c").split(".")[0]) > 500:
            self.log.delete("1.0", "100.0")
        self.log.see("end")
        self.log.configure(state="disabled")

    def pick_files(self):
        patterns = " ".join("*" + ext for ext in sorted(sanitize.SUPPORTED))
        self.select(filedialog.askopenfilenames(title="选择一个或多个文件",
                    filetypes=[("支持的文件", patterns), ("所有文件", "*.*")]))

    def pick_folder(self):
        folder = filedialog.askdirectory(title="选择待处理的文件夹", mustexist=True)
        if folder:
            self.select([folder])

    def select(self, paths):
        if not paths:
            return
        self.sources = [Path(p).absolute() for p in paths]
        first = self.sources[0]
        self.selected.set(shorten(first) if len(paths) == 1 else f"已选择 {len(paths)} 项")
        self.dest.set(shorten(self.override or sanitize.default_base(first), 45))
        self.start.state(["!disabled"])
        self.open_result.state(["disabled"])
        self.bar["value"] = 0
        self.status.set("准备就绪")
        preview = "\n".join(map(str, self.sources[:30]))
        if len(paths) > 30:
            preview += f"\n另有 {len(paths) - 30} 项"
        self.show("将在新文件夹生成副本。数字签名和加密文件将跳过。\n"
                  "Office 核心及自定义属性会清空，请复核相关文档域。\n" + preview, reset=True)

    def select_dest(self):
        folder = filedialog.askdirectory(title="在此位置新建结果文件夹", mustexist=True)
        if folder:
            self.override = Path(folder)
            self.dest.set(shorten(self.override, 45))

    def launch(self):
        if self.busy:
            self.stop.set()
            self.start.state(["disabled"])
            self.status.set("正在停止，已完成的副本将保留")
            return
        self.busy = True
        self.stop.clear()
        for control in (*self.controls, self.open_result):
            control.state(["disabled"])
        self.start.configure(text="停止处理")
        self.status.set("正在扫描文件…")
        self.bar.configure(value=0, maximum=1)
        self.show("扫描中…", reset=True)
        threading.Thread(target=self.worker, args=(self.walk.get(),), daemon=True).start()
        self.win.after(60, self.poll)

    def worker(self, recursive):
        try:
            res = sanitize.run(self.sources, self.override, recursive=recursive,
                       progress=lambda *msg: self.events.put(("progress", msg)),
                       stop=self.stop.is_set)
            self.events.put(("done", res))
        except ValueError as exc:
            self.events.put(("error", str(exc)))
        except OSError:
            self.events.put(("error", "读写失败，请检查目录权限和可用空间，或更改输出位置。"))
        except Exception as exc:
            self.events.put(("error", f"任务中断（{type(exc).__name__}），请检查处理报告。"))

    def poll(self):
        for _ in range(120):
            try:
                event, data = self.events.get_nowait()
            except queue.Empty:
                break
            if event == "progress":
                i, total, name, line = data
                if not self.stop.is_set():
                    self.status.set(f"{i} / {total}　{shorten(name, 44)}")
                self.bar.configure(value=i, maximum=total)
                if line:
                    self.show(line, reset=(i == 1), tag="good" if line.startswith("[已生成]") else "check")
                continue
            self.busy = False
            for control in (*self.controls, self.start):
                control.state(["!disabled"])
            self.start.configure(text="开始清理")
            if event == "done":
                self.result = data
                self.status.set(data.summary)
                self.open_result.state(["!disabled"])
                self.show(f"\n结果保存在 {data.folder}\n请在「文件副本」中复核。处理报告含文件名，请勿外发。")
            else:
                self.status.set("任务已停止")
                self.show(data, tag="check")
            return
        self.win.after(50, self.poll)

    def open_folder(self):
        try:
            os.startfile(str(self.result.folder))
        except OSError:
            messagebox.showerror("打开结果失败", f"请检查文件夹是否还存在。\n{self.result.folder}")

    def close(self):
        if not self.busy:
            self.win.destroy()
        elif not self.stop.is_set():
            self.launch()


def main():
    if sys.argv[1:2] == ["--batch"]:
        sys.argv.pop(1)
        return sanitize.cli()
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.user32.SetProcessDPIAware()
    root = tk.Tk()
    CleanerApp(root, sys.argv[1:])
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
