"""
Neural Click Mimicry System cho Auto Farm GBF
=============================================
1. ClickRecorder    - Ghi click thật (vị trí, timing, duration)
2. NeuralClickModel - MLP bắt chước pattern click
3. HumanBehavior    - Fatigue, hesitation, Bezier path
4. SmartMacroRecorder - Ghi macro + chụp template bằng PrintWindow
"""

import numpy as np
import json
import os
import time
import threading
import win32gui
import win32api
import win32con
import win32ui
import win32process
import ctypes
import cv2
import pyautogui
from PIL import Image
from collections import deque


def _is_click_on_pid(sx, sy, target_pid):
    """
    Kiểm tra điểm (sx, sy) có thuộc cửa sổ của process target_pid không.
    Dùng để lọc click trên cửa sổ chính tool (tránh ghi nhầm khi nhấn nút Stop).
    """
    if not target_pid:
        return False
    try:
        h = win32gui.WindowFromPoint((sx, sy))
        if not h:
            return False
        _, pid = win32process.GetWindowThreadProcessId(h)
        return pid == target_pid
    except:
        return False


# ============================================================
#  1. CLICK RECORDER
# ============================================================

class ClickRecorder:
    def __init__(self, save_dir="training_data"):
        self.save_dir = save_dir
        os.makedirs(save_dir, exist_ok=True)
        self.recording = False
        self.clicks = []
        self.last_click_time = 0
        self.hwnd = None
        self.tool_pid = None
        self._thread = None

    def start(self, hwnd=None, tool_pid=None):
        self.recording = True
        self.clicks = []
        self.last_click_time = time.time()
        self.hwnd = hwnd
        self.tool_pid = tool_pid
        self._thread = threading.Thread(target=self._poll_loop, daemon=True)
        self._thread.start()

    def stop(self):
        self.recording = False
        if self._thread:
            self._thread.join(timeout=1)
        return self.clicks

    def _poll_loop(self):
        was_down = False
        press_time = 0
        while self.recording:
            state = win32api.GetAsyncKeyState(win32con.VK_LBUTTON)
            now = time.time()
            if state & 0x8000:
                if not was_down:
                    press_time = now
                    was_down = True
            else:
                if was_down:
                    was_down = False
                    duration = now - press_time
                    delay = press_time - self.last_click_time
                    sx, sy = win32api.GetCursorPos()

                    # Bỏ qua click trên cửa sổ tool
                    if _is_click_on_pid(sx, sy, self.tool_pid):
                        continue

                    cx, cy = sx, sy
                    if self.hwnd:
                        try:
                            cx, cy = win32gui.ScreenToClient(self.hwnd, (sx, sy))
                        except:
                            pass
                    self.clicks.append({
                        "timestamp": round(press_time, 4),
                        "cx": cx, "cy": cy, "sx": sx, "sy": sy,
                        "duration": round(duration, 4),
                        "delay": round(delay, 4),
                        "hour": time.localtime(int(press_time)).tm_hour,
                    })
                    self.last_click_time = press_time
            time.sleep(0.005)

    def save_session(self, tag=""):
        if not self.clicks:
            return None
        fname = f"session_{tag}_{int(time.time())}.json" if tag else f"session_{int(time.time())}.json"
        path = os.path.join(self.save_dir, fname)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.clicks, f, indent=2)
        return path

    def load_all_sessions(self):
        all_clicks = []
        if not os.path.exists(self.save_dir):
            return all_clicks
        for fn in sorted(os.listdir(self.save_dir)):
            if fn.endswith(".json") and fn.startswith("session"):
                try:
                    with open(os.path.join(self.save_dir, fn), encoding="utf-8") as f:
                        all_clicks.extend(json.load(f))
                except:
                    pass
        return all_clicks

    def get_session_count(self):
        if not os.path.exists(self.save_dir):
            return 0
        return len([f for f in os.listdir(self.save_dir) if f.startswith("session") and f.endswith(".json")])

    def get_total_clicks(self):
        return len(self.load_all_sessions())


# ============================================================
#  2. NEURAL CLICK MODEL (MLP thuần NumPy)
# ============================================================

class NeuralClickModel:
    """
    Input (5): task_progress, hour_sin, hour_cos, prev_delay_norm, prev_dur_norm
    Output (4): delay_offset, click_duration, x_jitter, y_jitter
    """
    def __init__(self, hidden1=64, hidden2=32, model_path="neural_click_weights.json"):
        self.n_in, self.n_h1, self.n_h2, self.n_out = 5, hidden1, hidden2, 4
        self.model_path = model_path
        self.trained = False
        self.lr = 0.001
        self.stats = {
            "delay_mean": 1.0, "delay_std": 0.5,
            "dur_mean": 0.08, "dur_std": 0.03,
            "x_std": 3.0, "y_std": 3.0,
            "train_samples": 0, "train_loss": 999,
        }
        self._init_weights()
        self.load()

    def _init_weights(self):
        self.W1 = np.random.randn(self.n_in, self.n_h1) * np.sqrt(2.0 / self.n_in)
        self.b1 = np.zeros(self.n_h1)
        self.W2 = np.random.randn(self.n_h1, self.n_h2) * np.sqrt(2.0 / self.n_h1)
        self.b2 = np.zeros(self.n_h2)
        self.W3 = np.random.randn(self.n_h2, self.n_out) * np.sqrt(2.0 / self.n_h2)
        self.b3 = np.zeros(self.n_out)

    def _relu(self, x): return np.maximum(0, x)
    def _relu_d(self, x): return (x > 0).astype(float)

    def forward(self, X):
        self._z1 = X @ self.W1 + self.b1
        self._a1 = self._relu(self._z1)
        self._z2 = self._a1 @ self.W2 + self.b2
        self._a2 = self._relu(self._z2)
        self._z3 = self._a2 @ self.W3 + self.b3
        return self._z3

    def predict(self, task_progress, prev_delay=1.0, prev_duration=0.08):
        h = time.localtime().tm_hour
        x = np.array([[
            task_progress,
            np.sin(2 * np.pi * h / 24), np.cos(2 * np.pi * h / 24),
            (prev_delay - self.stats["delay_mean"]) / max(self.stats["delay_std"], 0.01),
            (prev_duration - self.stats["dur_mean"]) / max(self.stats["dur_std"], 0.01),
        ]])
        raw = self.forward(x)[0]
        return {
            "delay_offset": round(float(raw[0] * self.stats["delay_std"]) + np.random.normal(0, 0.03), 4),
            "click_duration": round(float(np.clip(abs(raw[1]) * self.stats["dur_std"] + self.stats["dur_mean"], 0.02, 0.3)), 4),
            "x_jitter": int(round(np.clip(raw[2] * self.stats["x_std"], -10, 10) + np.random.normal(0, 0.8))),
            "y_jitter": int(round(np.clip(raw[3] * self.stats["y_std"], -10, 10) + np.random.normal(0, 0.8))),
        }

    def _prepare_data(self, clicks):
        if len(clicks) < 5:
            return None, None
        delays = [c["delay"] for c in clicks if 0 < c["delay"] < 30]
        durs = [c["duration"] for c in clicks if 0 < c["duration"] < 2]
        if delays:
            self.stats["delay_mean"] = float(np.mean(delays))
            self.stats["delay_std"] = max(float(np.std(delays)), 0.01)
        if durs:
            self.stats["dur_mean"] = float(np.mean(durs))
            self.stats["dur_std"] = max(float(np.std(durs)), 0.001)
        x_diffs = [clicks[i]["cx"] - clicks[i-1]["cx"] for i in range(1, len(clicks)) if abs(clicks[i]["cx"] - clicks[i-1]["cx"]) < 30]
        y_diffs = [clicks[i]["cy"] - clicks[i-1]["cy"] for i in range(1, len(clicks)) if abs(clicks[i]["cy"] - clicks[i-1]["cy"]) < 30]
        if x_diffs: self.stats["x_std"] = max(float(np.std(x_diffs)), 1.0)
        if y_diffs: self.stats["y_std"] = max(float(np.std(y_diffs)), 1.0)

        Xs, Ys = [], []
        for i in range(1, len(clicks)):
            c, p = clicks[i], clicks[i-1]
            if not (0 < c["delay"] < 30): continue
            h = c.get("hour", 12)
            nd = (p["delay"] - self.stats["delay_mean"]) / self.stats["delay_std"] if p["delay"] < 30 else 0
            ndr = (p["duration"] - self.stats["dur_mean"]) / self.stats["dur_std"]
            Xs.append([(i % 10) / 10.0, np.sin(2*np.pi*h/24), np.cos(2*np.pi*h/24), nd, ndr])
            dt = (c["delay"] - self.stats["delay_mean"]) / self.stats["delay_std"]
            durt = (c["duration"] - self.stats["dur_mean"]) / self.stats["dur_std"]
            dx = (c["cx"] - p["cx"]) / self.stats["x_std"] if abs(c["cx"] - p["cx"]) < 30 else 0
            dy = (c["cy"] - p["cy"]) / self.stats["y_std"] if abs(c["cy"] - p["cy"]) < 30 else 0
            Ys.append([dt, durt, dx, dy])
        if len(Xs) < 3: return None, None
        return np.array(Xs, dtype=np.float64), np.array(Ys, dtype=np.float64)

    def train(self, clicks, epochs=800, callback=None):
        X, Y = self._prepare_data(clicks)
        if X is None:
            return {"error": "Không đủ dữ liệu (cần ≥5 click hợp lệ)."}
        n, bs = len(X), min(32, len(X))
        best_loss = float("inf")
        history = []
        for ep in range(epochs):
            perm = np.random.permutation(n)
            ep_loss = 0.0
            for s in range(0, n, bs):
                idx = perm[s:s+bs]; xb, yb = X[idx], Y[idx]; m = len(xb)
                out = self.forward(xb); diff = out - yb
                ep_loss += np.mean(diff**2) * m
                d = 2 * diff / m
                dW3 = self._a2.T @ d; db3 = d.sum(0)
                da2 = d @ self.W3.T * self._relu_d(self._z2)
                dW2 = self._a1.T @ da2; db2 = da2.sum(0)
                da1 = da2 @ self.W2.T * self._relu_d(self._z1)
                dW1 = xb.T @ da1; db1 = da1.sum(0)
                for g in (dW1, db1, dW2, db2, dW3, db3): np.clip(g, -2, 2, out=g)
                self.W1 -= self.lr*dW1; self.b1 -= self.lr*db1
                self.W2 -= self.lr*dW2; self.b2 -= self.lr*db2
                self.W3 -= self.lr*dW3; self.b3 -= self.lr*db3
            avg = ep_loss / n; history.append(avg)
            if avg < best_loss: best_loss = avg
            if callback and ep % 50 == 0: callback(ep, epochs, avg)
        self.trained = True
        self.stats["train_samples"] = n
        self.stats["train_loss"] = round(best_loss, 6)
        self.save()
        return {"epochs": epochs, "final_loss": round(history[-1], 6), "best_loss": round(best_loss, 6), "samples": n}

    def save(self):
        with open(self.model_path, "w") as f:
            json.dump({"W1": self.W1.tolist(), "b1": self.b1.tolist(), "W2": self.W2.tolist(), "b2": self.b2.tolist(),
                        "W3": self.W3.tolist(), "b3": self.b3.tolist(), "stats": self.stats, "trained": self.trained}, f)

    def load(self):
        if not os.path.exists(self.model_path): return False
        try:
            d = json.load(open(self.model_path))
            self.W1=np.array(d["W1"]); self.b1=np.array(d["b1"])
            self.W2=np.array(d["W2"]); self.b2=np.array(d["b2"])
            self.W3=np.array(d["W3"]); self.b3=np.array(d["b3"])
            self.stats=d.get("stats",self.stats); self.trained=d.get("trained",False)
            return True
        except: return False


# ============================================================
#  3. HUMAN BEHAVIOR SIMULATOR
# ============================================================

class HumanBehavior:
    def __init__(self):
        self.session_start = time.time()
        self.total_clicks = 0

    def reset(self):
        self.session_start = time.time()
        self.total_clicks = 0

    def fatigue_multiplier(self):
        hours = (time.time() - self.session_start) / 3600
        return 1.0 + min(0.35, max(0, hours - 1.5) * 0.07)

    def human_delay(self, base_delay, neural_offset=0.0):
        fatigue = self.fatigue_multiplier()
        hesit = np.random.uniform(0.2, 0.7) if np.random.random() < 0.05 else 0
        afk = np.random.uniform(2, 5) if np.random.random() < 0.01 else 0
        jitter = np.random.normal(0, base_delay * 0.08)
        self.total_clicks += 1
        return max(0.05, (base_delay + neural_offset + hesit + afk + jitter) * fatigue)

    def click_hold_time(self, neural_dur=0.08):
        return float(np.clip(max(neural_dur, 0.04) + np.random.exponential(0.015), 0.03, 0.25))


# ============================================================
#  4. SMART MACRO RECORDER (Dùng PrintWindow, không dùng pyautogui)
# ============================================================

class SmartMacroRecorder:
    """
    Ghi phiên chơi GBF thật:
    1. Chụp template bằng PrintWindow (cùng nguồn với bot) → khớp 100%
    2. Lưu tọa độ Client Chrome cho Coordinate Replay
    3. Tính delay giữa các bước
    4. Tự động bỏ qua click trên cửa sổ của tool
    """

    def __init__(self, template_dir="templates", capture_w=120, capture_h=100):
        self.template_dir = template_dir
        self.capture_w = capture_w   # Bề ngang khung chụp (mặc định 120px)
        self.capture_h = capture_h   # Bề cao khung chụp (mặc định 100px)
        self.recording = False
        self.raw_clicks = []
        self.hwnd = None
        self.roi = None
        self.tool_pid = None
        self._thread = None
        self._last_time = 0

    def start(self, hwnd, profile_name="Default", roi=None, tool_pid=None):
        self.hwnd = hwnd
        self.roi = roi
        self.tool_pid = tool_pid
        self.profile_name = profile_name
        self.profile_dir = os.path.join(self.template_dir, profile_name)
        os.makedirs(self.profile_dir, exist_ok=True)
        self.recording = True
        self.raw_clicks = []
        self._last_time = time.time()
        self._thread = threading.Thread(target=self._poll, daemon=True)
        self._thread.start()

    def stop(self):
        self.recording = False
        if self._thread:
            self._thread.join(timeout=1)
        return self._build_tasks()

    def _capture_template_printwindow(self, sx, sy):
        """
        Chụp template bằng PrintWindow (cùng cách bot nhìn thấy game).
        Trả về ảnh OpenCV BGR hoặc None.
        """
        hwnd = self.hwnd
        if not hwnd:
            return None

        try:
            left, top, right, bot_edge = win32gui.GetWindowRect(hwnd)
            w_total = right - left
            h_total = bot_edge - top

            if w_total <= 0 or h_total <= 0:
                return None

            hwndDC = win32gui.GetWindowDC(hwnd)
            mfcDC = win32ui.CreateDCFromHandle(hwndDC)
            saveDC = mfcDC.CreateCompatibleDC()
            saveBitMap = win32ui.CreateBitmap()
            saveBitMap.CreateCompatibleBitmap(mfcDC, w_total, h_total)
            saveDC.SelectObject(saveBitMap)

            # Flag 3 = PW_RENDERFULLCONTENT (chụp Chrome ngay cả khi bị che)
            ctypes.windll.user32.PrintWindow(hwnd, saveDC.GetSafeHdc(), 3)

            bmpinfo = saveBitMap.GetInfo()
            bmpstr = saveBitMap.GetBitmapBits(True)
            img = Image.frombuffer('RGB', (bmpinfo['bmWidth'], bmpinfo['bmHeight']),
                                   bmpstr, 'raw', 'BGRX', 0, 1)

            win32gui.DeleteObject(saveBitMap.GetHandle())
            saveDC.DeleteDC()
            mfcDC.DeleteDC()
            win32gui.ReleaseDC(hwnd, hwndDC)

            # Chuyển tọa độ Screen → Window-relative
            wx = sx - left
            wy = sy - top

            half_w = self.capture_w // 2
            half_h = self.capture_h // 2
            x1 = max(0, wx - half_w)
            y1 = max(0, wy - half_h)
            x2 = min(img.width, wx + half_w)
            y2 = min(img.height, wy + half_h)

            if (x2 - x1) < 10 or (y2 - y1) < 10:
                return None

            crop = img.crop((x1, y1, x2, y2))
            return cv2.cvtColor(np.array(crop), cv2.COLOR_RGB2BGR)

        except Exception as e:
            print(f"[SmartMacro] Lỗi PrintWindow: {e}")
            return None

    def _poll(self):
        was_down = False
        press_time = 0

        while self.recording:
            state = win32api.GetAsyncKeyState(win32con.VK_LBUTTON)
            now = time.time()

            if state & 0x8000:
                if not was_down:
                    press_time = now
                    was_down = True
            else:
                if was_down:
                    was_down = False
                    sx, sy = win32api.GetCursorPos()
                    delay = press_time - self._last_time

                    # === Bỏ qua click trên cửa sổ tool (không tính vào quy trình) ===
                    if _is_click_on_pid(sx, sy, self.tool_pid):
                        print(f"[SmartMacro] Bỏ qua click trên tool tại ({sx},{sy})")
                        continue

                    self._last_time = press_time

                    # Lọc: chỉ ghi click nằm trong cửa sổ Chrome
                    if self.hwnd:
                        try:
                            wl, wt, wr, wb = win32gui.GetWindowRect(self.hwnd)
                            if not (wl <= sx <= wr and wt <= sy <= wb):
                                continue  # Click ngoài Chrome
                        except:
                            pass

                    # Chuyển sang tọa độ Client Chrome
                    cx, cy = sx, sy
                    if self.hwnd:
                        try:
                            cx, cy = win32gui.ScreenToClient(self.hwnd, (sx, sy))
                        except:
                            pass

                    # Chụp template bằng PrintWindow (cùng nguồn với bot)
                    tmpl_bgr = self._capture_template_printwindow(sx, sy)
                    if tmpl_bgr is not None:
                        idx = len(self.raw_clicks) + 1
                        img_path = os.path.join(self.profile_dir, f"{idx}.png")
                        cv2.imwrite(img_path, tmpl_bgr)

                        self.raw_clicks.append({
                            "sx": sx, "sy": sy,
                            "cx": cx, "cy": cy,  # Tọa độ Client cho Coordinate Replay
                            "delay": round(max(delay, 0.3), 2),
                            "image": img_path,
                        })
                        print(f"[SmartMacro] Bước {idx}: client({cx},{cy}) delay={delay:.1f}s template={img_path}")

            time.sleep(0.005)

    def _build_tasks(self):
        """Chuyển raw clicks → danh sách tasks tương thích config"""
        tasks = []
        for i, c in enumerate(self.raw_clicks):
            tasks.append({
                "id": str(i + 1),
                "type": "sequence",
                "image": c["image"],
                "interval": 0,
                "delay": c["delay"],
                "next_run": 0,
                # Tọa độ Client Chrome cho Coordinate Replay
                "click_x": c["cx"],
                "click_y": c["cy"],
            })
        return tasks
