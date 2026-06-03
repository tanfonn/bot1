import cv2
import numpy as np
import win32gui
import win32ui
import win32con
import win32api
import ctypes
import time
import os
import pytesseract
from PIL import Image

try:
    from neural_click import NeuralClickModel, HumanBehavior
    NEURAL_AVAILABLE = True
except Exception as e:
    print(f"[WARN] Neural Click: {e}")
    NEURAL_AVAILABLE = False


class BotEngine:
    def __init__(self):
        self.is_running = False
        self.template_cache = {}

        # Neural Click
        self.neural_enabled = False
        self.coord_replay_enabled = False   # Chế độ click theo tọa độ đã ghi
        self.neural_model = None
        self.human_sim = None
        self._prev_delay = 1.0
        self._prev_duration = 0.08
        self._seq_progress = 0.0

        if NEURAL_AVAILABLE:
            self.neural_model = NeuralClickModel()
            self.human_sim = HumanBehavior()

        self.session_stats = {
            "total_clicks": 0, "total_found": 0, "total_missed": 0,
            "captcha_solved": 0, "captcha_failed": 0, "start_time": 0,
        }

    def reset_stats(self):
        self.session_stats = {
            "total_clicks": 0, "total_found": 0, "total_missed": 0,
            "captcha_solved": 0, "captcha_failed": 0, "start_time": time.time(),
        }
        if self.human_sim:
            self.human_sim.reset()

    def get_chrome_hwnd(self):
        hwnds = []
        def enum_cb(h, _):
            if win32gui.IsWindowVisible(h):
                title = win32gui.GetWindowText(h)
                cls = win32gui.GetClassName(h)
                if "Chrome_WidgetWin_1" in cls and ("Google Chrome" in title or "Chrome" in title):
                    hwnds.append(h)
        win32gui.EnumWindows(enum_cb, None)
        return hwnds[0] if hwnds else None

    def capture_background(self, hwnd, roi):
        rx, ry, rw, rh = roi
        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_SHOWNOACTIVATE)
            time.sleep(0.1)
        try:
            client_pt1 = win32gui.ScreenToClient(hwnd, (rx, ry))
            client_pt2 = win32gui.ScreenToClient(hwnd, (rx + rw, ry + rh))
            cx, cy = client_pt1
            cw, ch = client_pt2[0] - cx, client_pt2[1] - cy
        except:
            cx, cy, cw, ch = 0, 0, rw, rh

        left, top, right, bot = win32gui.GetWindowRect(hwnd)
        w_total, h_total = right - left, bot - top
        hwndDC = win32gui.GetWindowDC(hwnd)
        mfcDC = win32ui.CreateDCFromHandle(hwndDC)
        saveDC = mfcDC.CreateCompatibleDC()
        saveBitMap = win32ui.CreateBitmap()
        saveBitMap.CreateCompatibleBitmap(mfcDC, w_total, h_total)
        saveDC.SelectObject(saveBitMap)
        ctypes.windll.user32.PrintWindow(hwnd, saveDC.GetSafeHdc(), 3)
        bmpinfo = saveBitMap.GetInfo()
        bmpstr = saveBitMap.GetBitmapBits(True)
        img = Image.frombuffer('RGB', (bmpinfo['bmWidth'], bmpinfo['bmHeight']),
                               bmpstr, 'raw', 'BGRX', 0, 1)
        win32gui.DeleteObject(saveBitMap.GetHandle())
        saveDC.DeleteDC()
        mfcDC.DeleteDC()
        win32gui.ReleaseDC(hwnd, hwndDC)
        c2w_pt = win32gui.ClientToScreen(hwnd, (cx, cy))
        wx = max(0, c2w_pt[0] - left)
        wy = max(0, c2w_pt[1] - top)
        crop_img = img.crop((wx, wy, wx + cw, wy + ch))
        return cv2.cvtColor(np.array(crop_img), cv2.COLOR_RGB2BGR), cx, cy

    # ==========================================================
    #  CLICK METHODS
    # ==========================================================

    def click_at_client_pos(self, hwnd, cx, cy, hold_time=0.05):
        """
        Click ngầm tại tọa độ Client Chrome (cx, cy).
        Dùng cho Coordinate Replay - không cần template matching.
        """
        # Neural jitter
        x_jit, y_jit = 0, 0
        if self.neural_enabled and self.neural_model and self.neural_model.trained:
            pred = self.neural_model.predict(self._seq_progress, self._prev_delay, self._prev_duration)
            x_jit = pred["x_jitter"]
            y_jit = pred["y_jitter"]
            hold_time = pred["click_duration"]
            self._prev_duration = hold_time
        elif self.neural_enabled and self.human_sim:
            x_jit = int(np.random.normal(0, 2))
            y_jit = int(np.random.normal(0, 2))
            hold_time = self.human_sim.click_hold_time()

        final_x = cx + x_jit
        final_y = cy + y_jit

        lparam = win32api.MAKELONG(final_x, final_y)
        win32gui.PostMessage(hwnd, win32con.WM_LBUTTONDOWN, win32con.MK_LBUTTON, lparam)
        time.sleep(hold_time)
        win32gui.PostMessage(hwnd, win32con.WM_LBUTTONUP, 0, lparam)
        self.session_stats["total_clicks"] += 1
        return True

    def find_and_click(self, hwnd, roi, image_path, threshold=0.8):
        """Tìm template và click ngầm. Có neural jitter nếu bật."""
        if image_path not in self.template_cache:
            tmpl = cv2.imread(image_path)
            if tmpl is not None:
                self.template_cache[image_path] = tmpl
            else:
                return False

        template = self.template_cache[image_path]
        try:
            img_bgr, cx, cy = self.capture_background(hwnd, roi)
            res = cv2.matchTemplate(img_bgr, template, cv2.TM_CCOEFF_NORMED)
            loc = np.where(res >= threshold)

            if len(loc[0]) > 0:
                pt_y, pt_x = loc[0][0], loc[1][0]
                th, tw = template.shape[:2]
                click_x = cx + pt_x + (tw // 2)
                click_y = cy + pt_y + (th // 2)

                # Neural jitter + hold time
                x_jit, y_jit, hold_time = 0, 0, 0.05
                if self.neural_enabled and self.neural_model and self.neural_model.trained:
                    pred = self.neural_model.predict(self._seq_progress, self._prev_delay, self._prev_duration)
                    x_jit, y_jit = pred["x_jitter"], pred["y_jitter"]
                    hold_time = pred["click_duration"]
                    self._prev_duration = hold_time
                elif self.neural_enabled and self.human_sim:
                    x_jit = int(np.random.normal(0, 2))
                    y_jit = int(np.random.normal(0, 2))
                    hold_time = self.human_sim.click_hold_time()

                click_x += x_jit
                click_y += y_jit

                lparam = win32api.MAKELONG(click_x, click_y)
                win32gui.PostMessage(hwnd, win32con.WM_LBUTTONDOWN, win32con.MK_LBUTTON, lparam)
                time.sleep(hold_time)
                win32gui.PostMessage(hwnd, win32con.WM_LBUTTONUP, 0, lparam)

                self.session_stats["total_clicks"] += 1
                self.session_stats["total_found"] += 1
                return True
        except Exception as e:
            print(f"Error find_and_click: {e}")

        self.session_stats["total_missed"] += 1
        return False

    def find_and_click_or_coord(self, hwnd, roi, task, threshold=0.8):
        """
        Chiến lược kết hợp:
        1. Thử template matching trước
        2. Nếu không tìm thấy VÀ có tọa độ đã ghi → click tại tọa độ (Coordinate Replay)
        """
        # Thử template matching trước
        found = self.find_and_click(hwnd, roi, task["image"], threshold)
        if found:
            return True

        # Fallback: Coordinate Replay nếu có tọa độ
        if self.coord_replay_enabled and "click_x" in task and "click_y" in task:
            cx, cy = task["click_x"], task["click_y"]
            print(f"[CoordReplay] Template không khớp → click tại client({cx},{cy})")
            self.click_at_client_pos(hwnd, cx, cy)
            self.session_stats["total_found"] += 1
            return True

        return False

    def get_neural_delay(self, base_delay):
        """Tính delay cuối cùng có neural offset + human factors"""
        if self.neural_enabled:
            neural_off = 0.0
            if self.neural_model and self.neural_model.trained:
                pred = self.neural_model.predict(self._seq_progress, self._prev_delay, self._prev_duration)
                neural_off = pred["delay_offset"]
            if self.human_sim:
                final = self.human_sim.human_delay(base_delay, neural_off)
            else:
                final = max(0.05, base_delay + neural_off + np.random.normal(0, 0.05))
            self._prev_delay = final
            return final
        else:
            self._prev_delay = base_delay
            return base_delay

    # ==========================================================
    #  CÁC HÀM GỐC
    # ==========================================================

    def find_template_coords(self, hwnd, roi, image_path, threshold=0.8):
        if not image_path or not os.path.exists(image_path): return None
        if image_path not in self.template_cache:
            tmpl = cv2.imread(image_path)
            if tmpl is not None: self.template_cache[image_path] = tmpl
            else: return None
        template = self.template_cache[image_path]
        try:
            img_bgr, cx, cy = self.capture_background(hwnd, roi)
            res = cv2.matchTemplate(img_bgr, template, cv2.TM_CCOEFF_NORMED)
            loc = np.where(res >= threshold)
            if len(loc[0]) > 0:
                pt_y, pt_x = loc[0][0], loc[1][0]
                th, tw = template.shape[:2]
                return (cx + pt_x, cy + pt_y, tw, th)
        except: pass
        return None

    def is_image_present(self, hwnd, roi, image_path):
        if not image_path or not os.path.exists(image_path): return False
        if image_path not in self.template_cache:
            tmpl = cv2.imread(image_path)
            if tmpl is not None: self.template_cache[image_path] = tmpl
            else: return False
        try:
            img_bgr, _, _ = self.capture_background(hwnd, roi)
            res = cv2.matchTemplate(img_bgr, self.template_cache[image_path], cv2.TM_CCOEFF_NORMED)
            return np.where(res >= 0.8)[0].size > 0
        except: return False

    def solve_captcha(self, hwnd, roi, captcha_path=None):
        try:
            img_bgr, _, _ = self.capture_background(hwnd, roi)
            if img_bgr is None or img_bgr.shape[0] < 5 or img_bgr.shape[1] < 5: return None
            gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
            gray = cv2.resize(gray, None, fx=2.5, fy=2.5, interpolation=cv2.INTER_CUBIC)
            denoised = cv2.bilateralFilter(gray, 11, 85, 85)
            thresh = cv2.adaptiveThreshold(denoised, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                                           cv2.THRESH_BINARY_INV, 13, 4)
            kernel = np.ones((2,2), np.uint8)
            dilated = cv2.dilate(thresh, kernel, iterations=1)
            processed = cv2.bitwise_not(cv2.morphologyEx(dilated, cv2.MORPH_OPEN, kernel))
            pil_img = Image.fromarray(processed)
            config = r'--psm 7 -c tessedit_char_whitelist=abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789'
            text = pytesseract.image_to_string(pil_img, config=config)
            clean = "".join(text.split()).strip()
            if clean: print(f"[OCR] Kết quả: {clean}")
            return clean
        except Exception as e:
            print(f"Lỗi OCR: {e}")
            return None

    def send_keys(self, hwnd, text, click_pos):
        if not click_pos: return
        cx, cy = click_pos
        lparam = win32api.MAKELONG(cx, cy)
        win32gui.PostMessage(hwnd, win32con.WM_LBUTTONDOWN, win32con.MK_LBUTTON, lparam)
        time.sleep(0.05)
        win32gui.PostMessage(hwnd, win32con.WM_LBUTTONUP, 0, lparam)
        time.sleep(0.3)
        for char in text:
            win32gui.PostMessage(hwnd, win32con.WM_CHAR, ord(char), 0)
            time.sleep(0.05)
        win32gui.PostMessage(hwnd, win32con.WM_KEYDOWN, win32con.VK_RETURN, 0)
        time.sleep(0.05)
        win32gui.PostMessage(hwnd, win32con.WM_KEYUP, win32con.VK_RETURN, 0)
