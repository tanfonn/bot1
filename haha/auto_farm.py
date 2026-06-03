import tkinter as tk
from tkinter import messagebox, simpledialog, ttk
import pyautogui
import threading
import time
import json
import os
import shutil
import ctypes
import win32gui
import win32api
import win32con
from PIL import Image

from overlay_selector import ScreenSelector
from bot_engine import BotEngine

try:
    from neural_click import ClickRecorder, NeuralClickModel, SmartMacroRecorder, HumanBehavior
    NEURAL_AVAILABLE = True
except Exception as e:
    print(f"[WARN] Neural Click không khả dụng: {e}")
    NEURAL_AVAILABLE = False

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
except:
    try: ctypes.windll.user32.SetProcessDPIAware()
    except: pass


class AutoFarmBotPersistence:
    def __init__(self, root):
        self.root = root
        self.root.title("Auto Farm RPA Pro v3.0 — Neural Edition (GBF)")
        self.root.geometry("540x850")
        self.root.resizable(True, True)

        self.engine = BotEngine()
        self.roi = None
        self.tasks = []
        self.profiles = ["Default"]
        self.current_profile = "Default"
        self.captcha_image_path = None
        self.captcha_input_pos = None
        self.captcha_ocr_roi = None
        self.captcha_send_pos = None
        self.start_time = 0

        self.config_file = "config_farm.json"
        self.template_dir = "templates"
        os.makedirs(self.template_dir, exist_ok=True)

        self.click_recorder = ClickRecorder() if NEURAL_AVAILABLE else None
        self.smart_macro = SmartMacroRecorder(self.template_dir) if NEURAL_AVAILABLE else None
        self._is_recording_clicks = False
        self._is_recording_macro = False

        self.setup_ui()
        self.load_config()

    # ==========================================================
    #  UI
    # ==========================================================
    def setup_ui(self):
        canvas = tk.Canvas(self.root)
        scrollbar = ttk.Scrollbar(self.root, orient="vertical", command=canvas.yview)
        self.main_frame = tk.Frame(canvas, padx=10, pady=10)
        self.main_frame.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=self.main_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        canvas.bind_all("<MouseWheel>", lambda e: canvas.yview_scroll(int(-1*(e.delta/120)), "units"))

        mf = self.main_frame

        # === 0. PROFILE ===
        lf0 = tk.LabelFrame(mf, text="0. Profile", font=("Arial", 10, "bold"), padx=5, pady=5)
        lf0.pack(fill="x", pady=4)
        self.cb_profile = ttk.Combobox(lf0, values=self.profiles, state="readonly")
        self.cb_profile.set(self.current_profile)
        self.cb_profile.pack(side="left", padx=5, pady=5, expand=True, fill="x")
        self.cb_profile.bind("<<ComboboxSelected>>", self.on_profile_change)
        tk.Button(lf0, text="+", command=self.add_profile, bg="#9b59b6", fg="white", width=3).pack(side="left", padx=2)
        tk.Button(lf0, text="X", command=self.delete_profile, bg="#e67e22", fg="white", width=3).pack(side="left", padx=2)

        # === 1. ROI ===
        lf1 = tk.LabelFrame(mf, text="1. Vùng hoạt động (ROI)", font=("Arial", 10, "bold"), padx=5, pady=5)
        lf1.pack(fill="x", pady=4)
        tk.Button(lf1, text="Khoanh Vùng", command=self.select_roi, bg="#3498db", fg="white").pack(side="left", padx=5)
        self.lbl_roi_status = tk.Label(lf1, text="Chưa xác định", fg="red")
        self.lbl_roi_status.pack(side="left", padx=10)

        # === 2. CAPTCHA ===
        lf2 = tk.LabelFrame(mf, text="2. Tự động CAPTCHA", font=("Arial", 10, "bold"), padx=5, pady=5)
        lf2.pack(fill="x", pady=4)
        self.lbl_captcha_status = tk.Label(lf2, text="Chế độ: 100% Tự động (Vision AI)", fg="#2c3e50", font=("Arial", 9, "italic"))
        self.lbl_captcha_status.pack(side="left", padx=5)
        tk.Button(lf2, text="Mở Folder", command=lambda: os.startfile("capcha") if os.path.exists("capcha") else None,
                  bg="#bdc3c7", font=("Arial", 8)).pack(side="right", padx=5)

        # === 3. THÊM NÚT ===
        lf3 = tk.LabelFrame(mf, text="3. Thêm Nút Farm (thủ công)", font=("Arial", 10, "bold"), padx=5, pady=5)
        lf3.pack(fill="x", pady=4)
        tk.Button(lf3, text="+ Thêm Nút", command=self.select_template, bg="#2ecc71", fg="white", width=10).pack(side="left", padx=5)
        tk.Button(lf3, text="Xóa Đã Chọn", command=self.delete_selected_task, bg="#e67e22", fg="white", width=12).pack(side="right", padx=5)
        tk.Button(lf3, text="Xóa Hết", command=self.clear_all_tasks, bg="#e74c3c", fg="white", width=10).pack(side="right", padx=5)

        # === DANH SÁCH ===
        lf_list = tk.LabelFrame(mf, text="Danh sách nút bấm", font=("Arial", 10, "bold"), padx=5, pady=5)
        lf_list.pack(fill="both", expand=True, pady=4)
        self.tree = ttk.Treeview(lf_list, columns=("ID", "Loại", "Thông số"), show="headings", height=5, selectmode="extended")
        self.tree.heading("ID", text="Tên Nút")
        self.tree.heading("Loại", text="Chế độ")
        self.tree.heading("Thông số", text="Chi tiết")
        self.tree.column("ID", width=110); self.tree.column("Loại", width=90); self.tree.column("Thông số", width=220)
        self.tree.pack(fill="both", expand=True, side="left")
        sb = ttk.Scrollbar(lf_list, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set); sb.pack(fill="y", side="right")

        # === 4. NEURAL LEARNING ===
        lf_neural = tk.LabelFrame(mf, text="4. ★ Neural Learning (AI bắt chước click)",
                                   font=("Arial", 10, "bold"), padx=5, pady=5, bg="#ecf0f1")
        lf_neural.pack(fill="x", pady=4)

        if NEURAL_AVAILABLE:
            # Toggles
            fr_toggle = tk.Frame(lf_neural, bg="#ecf0f1")
            fr_toggle.pack(fill="x", padx=5, pady=2)

            self.neural_var = tk.BooleanVar(value=False)
            tk.Checkbutton(fr_toggle, text="Neural Click (timing giống người)",
                          variable=self.neural_var, command=self._toggle_neural,
                          font=("Arial", 9), bg="#ecf0f1").pack(anchor="w")

            self.coord_var = tk.BooleanVar(value=True)
            tk.Checkbutton(fr_toggle, text="Coordinate Replay (click đúng tọa độ đã ghi)",
                          variable=self.coord_var, command=self._toggle_coord,
                          font=("Arial", 9), bg="#ecf0f1").pack(anchor="w")

            # Record clicks
            fr_rec = tk.Frame(lf_neural, bg="#ecf0f1")
            fr_rec.pack(fill="x", padx=5, pady=3)
            self.btn_rec_click = tk.Button(fr_rec, text="🔴 Ghi Click", command=self._start_record_clicks,
                                            bg="#e74c3c", fg="white", width=12)
            self.btn_rec_click.pack(side="left", padx=3)
            self.btn_stop_rec = tk.Button(fr_rec, text="⏹ Dừng Ghi", command=self._stop_record_clicks,
                                           bg="#7f8c8d", fg="white", width=12, state="disabled")
            self.btn_stop_rec.pack(side="left", padx=3)
            self.btn_train = tk.Button(fr_rec, text="🧠 Huấn Luyện", command=self._train_neural,
                                        bg="#8e44ad", fg="white", width=12)
            self.btn_train.pack(side="left", padx=3)

            # Smart Macro
            fr_macro = tk.Frame(lf_neural, bg="#ecf0f1")
            fr_macro.pack(fill="x", padx=5, pady=3)
            self.btn_macro_start = tk.Button(fr_macro, text="🎬 Ghi Macro Thông Minh",
                                              command=self._start_smart_macro, bg="#d35400", fg="white", width=20)
            self.btn_macro_start.pack(side="left", padx=3)
            self.btn_macro_stop = tk.Button(fr_macro, text="⏹ Dừng & Tạo Kịch Bản",
                                             command=self._stop_smart_macro, bg="#7f8c8d", fg="white", width=20, state="disabled")
            self.btn_macro_stop.pack(side="left", padx=3)

            # Status
            self.lbl_neural_status = tk.Label(lf_neural, text="Model: Chưa huấn luyện",
                                              font=("Arial", 9), bg="#ecf0f1", fg="#7f8c8d")
            self.lbl_neural_status.pack(anchor="w", padx=5, pady=2)
            self.lbl_rec_status = tk.Label(lf_neural, text="", font=("Arial", 8, "italic"), bg="#ecf0f1", fg="#2c3e50")
            self.lbl_rec_status.pack(anchor="w", padx=5)

            self._update_neural_status()
        else:
            tk.Label(lf_neural, text="⚠ Module neural_click.py không tìm thấy", fg="red", bg="#ecf0f1").pack(padx=5, pady=5)

        # === 5. ĐIỀU KHIỂN ===
        lf_ctrl = tk.LabelFrame(mf, text="5. Điều khiển", font=("Arial", 10, "bold"), padx=5, pady=5)
        lf_ctrl.pack(fill="x", pady=4)
        self.btn_start = tk.Button(lf_ctrl, text="▶ START BOT", command=self.start_bot,
                                    bg="#27ae60", fg="white", font=("Arial", 11, "bold"), height=2)
        self.btn_start.pack(side="left", fill="x", expand=True, padx=5)
        self.btn_stop = tk.Button(lf_ctrl, text="⏹ STOP BOT", command=self.stop_bot,
                                   bg="#c0392b", fg="white", font=("Arial", 11, "bold"), height=2)
        self.btn_stop.pack(side="right", fill="x", expand=True, padx=5)

        # === 6. MONITOR ===
        lf_mon = tk.LabelFrame(mf, text="6. Theo dõi", font=("Arial", 10, "bold"), padx=5, pady=5)
        lf_mon.pack(fill="x", pady=4)
        fr1 = tk.Frame(lf_mon); fr1.pack(fill="x")
        self.lbl_runtime = tk.Label(fr1, text="⏱ 00:00:00", font=("Arial", 10))
        self.lbl_runtime.pack(side="left", padx=10)
        self.lbl_current_action = tk.Label(fr1, text="Chờ lệnh...", font=("Arial", 10), fg="brown")
        self.lbl_current_action.pack(side="right", padx=10)
        fr2 = tk.Frame(lf_mon); fr2.pack(fill="x", pady=2)
        self.lbl_stats = tk.Label(fr2, text="Click: 0 | Tìm: 0 | Lỡ: 0", font=("Arial", 9), fg="#555")
        self.lbl_stats.pack(side="left", padx=10)
        self.lbl_fatigue = tk.Label(fr2, text="", font=("Arial", 9), fg="#888")
        self.lbl_fatigue.pack(side="right", padx=10)

        self.lbl_bot_status = tk.Label(mf, text="Trạng thái: Đang dừng", font=("Arial", 10, "bold"), fg="blue")
        self.lbl_bot_status.pack(pady=2)

    # ==========================================================
    #  NEURAL CONTROLS
    # ==========================================================
    def _toggle_neural(self):
        self.engine.neural_enabled = self.neural_var.get()

    def _toggle_coord(self):
        self.engine.coord_replay_enabled = self.coord_var.get()

    def _update_neural_status(self):
        if not NEURAL_AVAILABLE or not self.engine.neural_model: return
        m = self.engine.neural_model
        if m.trained:
            s = m.stats
            self.lbl_neural_status.config(
                text=f"Model: ĐÃ TRAIN | {s.get('train_samples','?')} samples | Loss: {s.get('train_loss','?')}",
                fg="#27ae60")
        else:
            sc = self.click_recorder.get_session_count() if self.click_recorder else 0
            tc = self.click_recorder.get_total_clicks() if self.click_recorder else 0
            self.lbl_neural_status.config(text=f"Chưa train | {sc} phiên | {tc} click", fg="#7f8c8d")

    def _start_record_clicks(self):
        if self._is_recording_clicks: return
        hwnd = self.engine.get_chrome_hwnd()
        self.click_recorder.start(hwnd, tool_pid=os.getpid())
        self._is_recording_clicks = True
        self.btn_rec_click.config(state="disabled")
        self.btn_stop_rec.config(state="normal")
        self.lbl_rec_status.config(text="🔴 ĐANG GHI... Hãy chơi game!", fg="red")
        self._update_rec_counter()

    def _update_rec_counter(self):
        if self._is_recording_clicks:
            self.lbl_rec_status.config(text=f"🔴 Đang ghi... {len(self.click_recorder.clicks)} click")
            self.root.after(500, self._update_rec_counter)

    def _stop_record_clicks(self):
        if not self._is_recording_clicks: return
        clicks = self.click_recorder.stop()
        self._is_recording_clicks = False
        self.btn_rec_click.config(state="normal")
        self.btn_stop_rec.config(state="disabled")
        path = self.click_recorder.save_session(tag=self.current_profile)
        if path:
            self.lbl_rec_status.config(text=f"✅ Lưu {len(clicks)} click → {os.path.basename(path)}", fg="#27ae60")
        else:
            self.lbl_rec_status.config(text="⚠ Không có click", fg="orange")
        self._update_neural_status()

    def _train_neural(self):
        if not self.click_recorder: return
        all_clicks = self.click_recorder.load_all_sessions()
        if len(all_clicks) < 5:
            messagebox.showwarning("Dữ liệu", f"Cần ≥5 click. Hiện có: {len(all_clicks)}")
            return
        self.lbl_neural_status.config(text="⏳ Đang huấn luyện...", fg="#d35400")
        self.root.update()
        def on_progress(ep, total, loss):
            self.root.after(0, lambda: self.lbl_neural_status.config(
                text=f"Training {ep}/{total} | Loss: {loss:.6f}", fg="#d35400"))
        def do_train():
            result = self.engine.neural_model.train(all_clicks, epochs=800, callback=on_progress)
            def done():
                if "error" in result:
                    messagebox.showerror("Lỗi", result["error"])
                else:
                    self._update_neural_status()
                    messagebox.showinfo("Xong", f"Train xong!\nSamples: {result['samples']}\nLoss: {result['best_loss']:.6f}")
            self.root.after(0, done)
        threading.Thread(target=do_train, daemon=True).start()

    # === SMART MACRO ===
    def _start_smart_macro(self):
        if not self.roi:
            messagebox.showwarning("ROI", "Khoanh vùng ROI trước!")
            return
        if self._is_recording_macro: return
        hwnd = self.engine.get_chrome_hwnd()
        if not hwnd:
            messagebox.showwarning("Chrome", "Không tìm thấy Chrome!")
            return
        if not messagebox.askyesno("Smart Macro",
            "Macro Thông Minh sẽ:\n\n"
            "1. Ghi mọi click chuột trong cửa sổ Chrome\n"
            "2. Chụp template 120×100px bằng PrintWindow\n"
            "3. Lưu tọa độ Client cho Coordinate Replay\n"
            "4. Tự động bỏ qua click trên cửa sổ tool này\n\n"
            "Chơi GBF 1 vòng farm, nhấn Dừng khi xong.\n"
            "⚠ Tasks hiện tại sẽ bị thay thế!"): return

        self.smart_macro.start(hwnd, self.current_profile, self.roi, tool_pid=os.getpid())
        self._is_recording_macro = True
        self.btn_macro_start.config(state="disabled")
        self.btn_macro_stop.config(state="normal")
        self.lbl_rec_status.config(text="🎬 MACRO: Đang ghi... Chơi 1 vòng farm!", fg="#d35400")
        self._update_macro_counter()

    def _update_macro_counter(self):
        if self._is_recording_macro:
            self.lbl_rec_status.config(text=f"🎬 Macro: {len(self.smart_macro.raw_clicks)} bước")
            self.root.after(500, self._update_macro_counter)

    def _stop_smart_macro(self):
        if not self._is_recording_macro: return
        new_tasks = self.smart_macro.stop()
        self._is_recording_macro = False
        self.btn_macro_start.config(state="normal")
        self.btn_macro_stop.config(state="disabled")
        if new_tasks:
            self.tasks = new_tasks
            self.update_treeview()
            self.save_config()
            self.lbl_rec_status.config(text=f"✅ Tạo {len(new_tasks)} bước (có tọa độ + template)!", fg="#27ae60")
            messagebox.showinfo("Xong",
                f"Đã tạo {len(new_tasks)} bước!\n\n"
                f"• Template: PrintWindow (khớp với bot)\n"
                f"• Tọa độ Client: có (Coordinate Replay)\n\n"
                f"Nhấn START để chạy.")
        else:
            self.lbl_rec_status.config(text="⚠ Không ghi được bước nào", fg="orange")

    # ==========================================================
    #  PROFILE
    # ==========================================================
    def on_profile_change(self, event=None):
        self.current_profile = self.cb_profile.get()
        self.engine.template_cache.clear()
        self.load_config()
        if NEURAL_AVAILABLE: self._update_neural_status()

    def add_profile(self):
        name = simpledialog.askstring("Profile", "Tên Page mới:")
        if name and name not in self.profiles:
            self.profiles.append(name)
            self.cb_profile["values"] = self.profiles
            self.cb_profile.set(name)
            self.save_config()
            self.on_profile_change()

    def delete_profile(self):
        if self.current_profile == "Default": return
        if messagebox.askyesno("Xác nhận", f"Xóa '{self.current_profile}'?"):
            d = os.path.join(self.template_dir, self.current_profile)
            if os.path.exists(d): shutil.rmtree(d, ignore_errors=True)
            self.profiles.remove(self.current_profile)
            self.current_profile = "Default"
            self.cb_profile.set("Default")
            self.on_profile_change()
            self.save_config()

    # ==========================================================
    #  ROI + TEMPLATE
    # ==========================================================
    def select_roi(self):
        ScreenSelector(self.root, mode="roi", callback=self.save_roi_callback)

    def save_roi_callback(self, coords):
        self.roi = coords
        self.lbl_roi_status.config(text=f"Đã chọn: {coords[2]}x{coords[3]}", fg="green")
        self.save_config()

    def save_captcha_callback(self, coords):
        self.root.withdraw(); time.sleep(0.3)
        shot = pyautogui.screenshot(region=coords)
        self.root.deiconify()
        d = os.path.join(self.template_dir, self.current_profile)
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, "captcha.png")
        shot.save(path)
        self.captcha_image_path = path
        self.save_config()

    def select_template(self):
        if not self.roi:
            messagebox.showwarning("ROI", "Khoanh vùng ROI trước!")
            return
        ScreenSelector(self.root, mode="template", callback=self.save_template_callback)

    def save_template_callback(self, coords):
        self.root.withdraw(); time.sleep(0.3)
        shot = pyautogui.screenshot(region=coords)
        self.root.deiconify()
        name = simpledialog.askstring("Nút", "Tên nút:")
        if not name: return
        is_seq = messagebox.askyesno("Chế độ", "Tuần tự (Sequence)?\n(No = Lặp định kỳ)")
        task_type = "sequence" if is_seq else "schedule"
        interval = 0
        if task_type == "schedule":
            interval = simpledialog.askinteger("Hẹn giờ", "Lặp sau (giây):", initialvalue=10)
        delay = simpledialog.askfloat("Chờ", "Nghỉ sau click (giây):", initialvalue=1.0) or 1.0
        d = os.path.join(self.template_dir, self.current_profile)
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, f"{name}.png")
        shot.save(path)
        self.tasks.append({"id": name, "type": task_type, "image": path,
                           "interval": interval, "delay": delay, "next_run": 0})
        self.update_treeview()
        self.save_config()

    def update_treeview(self):
        for item in self.tree.get_children(): self.tree.delete(item)
        for t in self.tasks:
            has_coord = "click_x" in t and "click_y" in t
            coord_txt = f" | Pos({t.get('click_x','?')},{t.get('click_y','?')})" if has_coord else ""
            if t["type"] == "sequence":
                detail = f"Tuần tự | Chờ {t['delay']}s{coord_txt}"
            else:
                detail = f"Lặp {t.get('interval',0)}s | Chờ {t['delay']}s{coord_txt}"
            self.tree.insert("", "end", values=(t["id"], t["type"].upper(), detail))

    def delete_selected_task(self):
        sel = self.tree.selection()
        if not sel: return
        if messagebox.askyesno("Xóa", f"Xóa {len(sel)} nút?"):
            for item in sel:
                tid = str(self.tree.item(item)["values"][0])
                act = next((t for t in self.tasks if str(t["id"]) == tid), None)
                if act and os.path.exists(act["image"]):
                    try: os.remove(act["image"])
                    except: pass
                self.tasks = [t for t in self.tasks if str(t["id"]) != tid]
            self.update_treeview(); self.save_config()

    def clear_all_tasks(self):
        if messagebox.askyesno("Xóa sạch", "Xóa toàn bộ?"):
            for t in self.tasks:
                if os.path.exists(t["image"]):
                    try: os.remove(t["image"])
                    except: pass
            self.tasks = []
            self.update_treeview(); self.save_config()

    # ==========================================================
    #  CONFIG
    # ==========================================================
    def save_config(self):
        full = {}
        if os.path.exists(self.config_file):
            try:
                with open(self.config_file, "r", encoding="utf-8") as f: full = json.load(f)
            except: pass
        full["profiles"] = self.profiles
        full["last_profile"] = self.current_profile
        full[self.current_profile] = {
            "roi": self.roi, "captcha_path": self.captcha_image_path,
            "captcha_input_pos": self.captcha_input_pos,
            "captcha_ocr_roi": self.captcha_ocr_roi,
            "captcha_send_pos": self.captcha_send_pos,
            "tasks": self.tasks
        }
        with open(self.config_file, "w", encoding="utf-8") as f:
            json.dump(full, f, ensure_ascii=False, indent=4)

    def load_config(self):
        if not os.path.exists(self.config_file): return
        try:
            with open(self.config_file, "r", encoding="utf-8") as f: full = json.load(f)
            self.profiles = full.get("profiles", ["Default"])
            last_p = full.get("last_profile", "Default")
            if self.current_profile == "Default" and last_p in self.profiles:
                self.current_profile = last_p
            self.cb_profile["values"] = self.profiles
            self.cb_profile.set(self.current_profile)
            data = full.get(self.current_profile, {})
            self.roi = data.get("roi")
            self.captcha_image_path = data.get("captcha_path")
            self.captcha_input_pos = data.get("captcha_input_pos")
            self.captcha_ocr_roi = data.get("captcha_ocr_roi")
            self.captcha_send_pos = data.get("captcha_send_pos")
            self.tasks = data.get("tasks", [])
            for t in self.tasks: t["next_run"] = 0
            self.lbl_roi_status.config(
                text=f"Vùng: {self.roi[2]}x{self.roi[3]}" if self.roi else "Chưa xác định",
                fg="green" if self.roi else "red")
            self.update_treeview()
        except: pass

    # ==========================================================
    #  BOT CONTROL
    # ==========================================================
    def start_bot(self):
        if not self.roi or not self.tasks:
            messagebox.showwarning("Thiếu", "Cần ROI + ít nhất 1 nút.")
            return
        if not self.engine.is_running:
            self.engine.is_running = True
            self.engine.reset_stats()
            self.start_time = time.time()
            modes = []
            if self.engine.neural_enabled: modes.append("Neural")
            if self.engine.coord_replay_enabled: modes.append("CoordReplay")
            if not modes: modes.append("Classic")
            self.lbl_bot_status.config(text=f"BOT CHẠY ({'+'.join(modes)})", fg="green")
            self.lbl_current_action.config(text="Khởi động...", fg="green")
            self.update_timer()
            self.update_stats_display()
            threading.Thread(target=self.bot_run_loop, daemon=True).start()

    def stop_bot(self):
        self.engine.is_running = False
        self.lbl_bot_status.config(text="Đã dừng", fg="blue")
        self.lbl_current_action.config(text="Đã dừng", fg="blue")

    def update_timer(self):
        if self.engine.is_running:
            e = int(time.time() - self.start_time)
            self.lbl_runtime.config(text=f"⏱ {e//3600:02d}:{(e%3600)//60:02d}:{e%60:02d}")
            self.root.after(1000, self.update_timer)

    def update_stats_display(self):
        if self.engine.is_running:
            s = self.engine.session_stats
            self.lbl_stats.config(text=f"Click: {s['total_clicks']} | Tìm: {s['total_found']} | Lỡ: {s['total_missed']}")
            if self.engine.neural_enabled and self.engine.human_sim:
                self.lbl_fatigue.config(text=f"Fatigue: {self.engine.human_sim.fatigue_multiplier():.0%}")
            else:
                self.lbl_fatigue.config(text="")
            self.root.after(2000, self.update_stats_display)

    # ==========================================================
    #  BOT MAIN LOOP
    # ==========================================================
    def bot_run_loop(self):
        seq_idx = 0
        last_captcha = 0
        hwnd = self.engine.get_chrome_hwnd()
        if not hwnd: print("LỖI: Không tìm thấy Chrome!")

        while self.engine.is_running:
            if not hwnd:
                hwnd = self.engine.get_chrome_hwnd()
                if hwnd: print("Đã kết nối Chrome.")
                time.sleep(1); continue

            now = time.time()

            # --- CAPTCHA ---
            if now - last_captcha >= 5:
                marker_img = "capcha/pop_up_capcha.png"
                ocr_marker_img = "capcha/ô_chứa_chứ.png"
                input_send_img = "capcha/ô_nhập_và_nút_gửi.png"
                detected = False
                cur_ocr = self.captcha_ocr_roi
                cur_input = self.captcha_input_pos
                cur_send = self.captcha_send_pos

                if os.path.exists(marker_img):
                    found = self.engine.find_template_coords(hwnd, self.roi, marker_img)
                    if found:
                        detected = True
                        if os.path.exists(ocr_marker_img):
                            fo = self.engine.find_template_coords(hwnd, self.roi, ocr_marker_img)
                            if fo: cur_ocr = fo
                        if os.path.exists(input_send_img):
                            fi = self.engine.find_template_coords(hwnd, self.roi, input_send_img)
                            if fi:
                                cp = win32gui.ScreenToClient(hwnd, (fi[0]+fi[2]//2, fi[1]+fi[3]//2))
                                if not cur_input: cur_input = cp
                                if not cur_send: cur_send = (cp[0], cp[1]+40)
                elif self.captcha_image_path and self.engine.is_image_present(hwnd, self.roi, self.captcha_image_path):
                    detected = True

                last_captcha = now
                if detected:
                    self.root.after(0, lambda: self.lbl_current_action.config(text="Giải Captcha...", fg="red"))
                    for attempt in range(3):
                        troi = cur_ocr if cur_ocr else self.roi
                        ct = self.engine.solve_captcha(hwnd, troi)
                        if ct and cur_input:
                            self.engine.send_keys(hwnd, ct, cur_input)
                            time.sleep(1.5)
                            if cur_send:
                                lp = win32api.MAKELONG(*cur_send)
                                win32gui.PostMessage(hwnd, win32con.WM_LBUTTONDOWN, win32con.MK_LBUTTON, lp)
                                time.sleep(0.05)
                                win32gui.PostMessage(hwnd, win32con.WM_LBUTTONUP, 0, lp)
                            time.sleep(6)
                            still = False
                            if os.path.exists(marker_img):
                                still = self.engine.find_template_coords(hwnd, self.roi, marker_img) is not None
                            else:
                                still = self.engine.is_image_present(hwnd, self.roi, self.captcha_image_path)
                            if not still:
                                self.engine.session_stats["captcha_solved"] += 1
                                break
                        time.sleep(4)
                    else:
                        self.engine.session_stats["captcha_failed"] += 1
                        self.root.after(0, lambda: self.lbl_current_action.config(text="Captcha lỗi → 30s", fg="orange"))
                        time.sleep(30)
                    continue

            # --- SCHEDULE ---
            for t in [t for t in self.tasks if t["type"] == "schedule"]:
                if now >= t["next_run"]:
                    self.root.after(0, lambda n=t["id"]: self.lbl_current_action.config(text=f"Check: {n}", fg="orange"))
                    if self.engine.find_and_click_or_coord(hwnd, self.roi, t):
                        self.root.after(0, lambda n=t["id"]: self.lbl_current_action.config(text=f"Click: {n}", fg="#27ae60"))
                        t["next_run"] = time.time() + t["interval"]
                        time.sleep(self.engine.get_neural_delay(t["delay"]))
                        now = time.time()

            # --- SEQUENCE ---
            seqs = [t for t in self.tasks if t["type"] == "sequence"]
            if seqs:
                if seq_idx >= len(seqs): seq_idx = 0
                target = seqs[seq_idx]
                self.engine._seq_progress = seq_idx / max(len(seqs), 1)
                self.root.after(0, lambda n=target["id"]: self.lbl_current_action.config(text=f"Tìm: {n}", fg="#2980b9"))

                if self.engine.find_and_click_or_coord(hwnd, self.roi, target):
                    self.root.after(0, lambda n=target["id"]: self.lbl_current_action.config(text=f"Click: {n}", fg="#2ecc71"))
                    seq_idx = (seq_idx + 1) % len(seqs)
                    time.sleep(self.engine.get_neural_delay(target["delay"]))
                else:
                    time.sleep(0.1)
            else:
                time.sleep(0.2)

        self.root.after(0, self.stop_bot)


if __name__ == "__main__":
    root = tk.Tk()
    app = AutoFarmBotPersistence(root)
    root.mainloop()
