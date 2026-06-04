import sys
import os
import keyboard
import threading
import easyocr
import random
import google.generativeai as genai
from PIL import ImageGrab
from googletrans import Translator
from PySide6.QtWidgets import (QApplication, QWidget, QVBoxLayout, QHBoxLayout, 
                             QLabel, QPushButton, QScrollArea, QFrame, 
                             QLineEdit, QComboBox, QRadioButton, QButtonGroup)
from PySide6.QtCore import Qt, QRect, Signal, QObject, QPoint, QTimer
from PySide6.QtGui import QPainter, QPen, QColor, QFont, QGuiApplication

# 啟用相容性補丁以支援 Python 3.13+ 的傳統翻譯庫
try:
    import cgi
except ImportError:
    import sys
    import legacy_cgi
    sys.modules['cgi'] = legacy_cgi

class Communicate(QObject):
    snip_requested = Signal()
    update_status = Signal(str, str, bool)

# --- 1. 主設定視窗 ---
class SettingWindow(QWidget):
    def __init__(self, comm):
        super().__init__()
        self.comm = comm
        self.init_ui()
        self.setup_gemini()

    def init_ui(self):
        self.setWindowTitle("螢幕翻譯器 - 設定面板")
        self.setFixedSize(420, 260)
        self.setWindowFlags(Qt.WindowStaysOnTopHint) # 保持在最上層
        
        layout = QVBoxLayout()
        layout.setSpacing(10)
        
        layout.addWidget(QLabel("🔑 Gemini API Key (僅 AI 翻譯模式必填):"))
        self.api_key_input = QLineEdit()
        self.api_key_input.setEchoMode(QLineEdit.Password)
        self.api_key_input.setText("") # 預填金鑰
        self.api_key_input.textChanged.connect(self.setup_gemini)
        layout.addWidget(self.api_key_input)
        
        layout.addWidget(QLabel("🤖 翻譯模式切換:"))
        engine_layout = QHBoxLayout()
        self.radio_gemini = QRadioButton("Gemini AI 翻譯 (高品質)")
        self.radio_machine = QRadioButton("Google 傳統機翻 (免Key)")
        self.radio_gemini.setChecked(True)
        
        self.engine_group = QButtonGroup()
        self.engine_group.addButton(self.radio_gemini)
        self.engine_group.addButton(self.radio_machine)
        engine_layout.addWidget(self.radio_gemini)
        engine_layout.addWidget(self.radio_machine)
        layout.addLayout(engine_layout)
        
        layout.addWidget(QLabel("🧠 Gemini 模型選擇 (僅在 AI 模式生效):"))
        self.model_box = QComboBox()
        self.model_box.addItems([
            "gemini-3.1-flash-lite-preview"
        ])
        layout.addWidget(self.model_box)
        
        layout.addStretch()
        hint_frame = QFrame()
        hint_frame.setStyleSheet("background-color: #f0f0f0; border-radius: 5px;")
        hint_layout = QVBoxLayout(hint_frame)
        hint_label = QLabel("💡 設定完成後可將此視窗縮小。\n👉 全域快捷鍵：[ Ctrl + Alt + S ] 開始截圖")
        hint_label.setStyleSheet("color: #555; font-size: 12px; font-weight: bold;")
        hint_layout.addWidget(hint_label)
        layout.addWidget(hint_frame)
        
        self.setLayout(layout)

    def setup_gemini(self):
        """ 全域單次登入，避免多執行緒重複連線被 Google 阻擋 """
        api_key = self.api_key_input.text().strip()
        if api_key:
            try:
                genai.configure(api_key=api_key)
            except Exception as e:
                print(f"Gemini 初始化失敗: {e}")

    def get_settings(self):
        return {
            "api_key": self.api_key_input.text().strip(),
            "use_gemini": self.radio_gemini.isChecked(),
            "model": self.model_box.currentText()
        }

# --- 2. 翻譯結果顯示視窗 (支援滾輪、手動拖曳、焦點重置、防畫面外彈出) ---
class ResultWidget(QWidget):
    closed_signal = Signal(str)

    def __init__(self, task_id):
        super().__init__()
        self.task_id = task_id
        self.default_flags = Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
        self.setWindowFlags(self.default_flags)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedWidth(380)
        self.setFixedHeight(300)
        
        self.main_layout = QVBoxLayout(self)
        self.main_layout.setContentsMargins(0, 0, 0, 0)
        
        self.container = QFrame()
        self.container_layout = QVBoxLayout(self.container)
        
        self.top_bar = QHBoxLayout()
        self.title_label = QLabel(" 準備中...")
        self.title_label.setStyleSheet("font-size: 12px; font-weight: bold; border: none;")
        
        self.close_btn = QPushButton("✕")
        self.close_btn.setFixedSize(24, 24)
        self.close_btn.setCursor(Qt.PointingHandCursor)
        self.close_btn.clicked.connect(self.close)
        self.close_btn.hide()
        
        self.top_bar.addWidget(self.title_label)
        self.top_bar.addStretch()
        self.top_bar.addWidget(self.close_btn)
        
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        
        self.content_label = QLabel("正在初始化...")
        self.content_label.setWordWrap(True)
        self.content_label.setAlignment(Qt.AlignTop)
        self.content_label.setStyleSheet("color: white; padding: 5px; font-size: 16px; font-family: 'Microsoft JhengHei';")
        
        self.scroll.setWidget(self.content_label)
        self.container_layout.addLayout(self.top_bar)
        self.container_layout.addWidget(self.scroll)
        self.main_layout.addWidget(self.container)
        
        self.update_ui_style("#FFFF00")

    def update_content(self, text, is_final):
        self.content_label.setText(text)
        if is_final:
            if text.startswith("[傳統機翻]"):
                self.title_label.setText(" ✅ 傳統機翻完成")
            else:
                self.title_label.setText(" ✅ Gemini 翻譯完成")
            self.update_ui_style("#00FFFF")
            self.close_btn.show()
        else:
            if "上傳" in text or "Gemini" in text:
                self.title_label.setText(" ☁️ 雲端 AI 處理中...")
                self.update_ui_style("#FFA500")
            elif "OCR" in text:
                self.title_label.setText(" ⚡ 本地 OCR 辨識中...")
                self.update_ui_style("#FFCC00")
            else:
                self.title_label.setText(" 📸 影像處理中...")

    def update_ui_style(self, color):
        self.container.setStyleSheet(f"QFrame {{ background-color: rgba(25, 25, 25, 245); border-radius: 12px; border: 2px solid {color}; }}")
        self.title_label.setStyleSheet(f"color: {color}; font-size: 12px; font-weight: bold; border: none;")
        self.scroll.verticalScrollBar().setStyleSheet(f"""
            QScrollBar:vertical {{ background: transparent; width: 6px; }}
            QScrollBar::handle:vertical {{ background: {color}; border-radius: 3px; }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ background: none; border: none; }}
        """)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton: 
            self.old_pos = event.globalPosition().toPoint()
            self.grabMouse() # 強制抓取滑鼠事件，確保拖曳流暢
            
    def mouseMoveEvent(self, event):
        if hasattr(self, 'old_pos') and self.old_pos is not None:
            delta = event.globalPosition().toPoint() - self.old_pos
            self.move(self.x() + delta.x(), self.y() + delta.y())
            self.old_pos = event.globalPosition().toPoint()
            
    def mouseReleaseEvent(self, event):
        self.old_pos = None
        self.releaseMouse() # 釋放滑鼠控制權，防卡死
        self.clearFocus()
        
        # 核心修正：利用50毫秒的穿透刷新，強迫操作系統刷新熱鍵監聽焦點
        self.setWindowFlags(self.default_flags | Qt.WindowTransparentForInput)
        self.show()
        QTimer.singleShot(50, self.restore_flags)

    def restore_flags(self):
        self.setWindowFlags(self.default_flags)
        self.show()
        QApplication.processEvents()

    def closeEvent(self, event):
        self.closed_signal.emit(self.task_id)
        super().closeEvent(event)

# --- 3. 截圖選取工具 (內建極速本地 OCR) ---
class SnippingWidget(QWidget):
    def __init__(self, comm, setting_win):
        super().__init__()
        self.comm = comm
        self.setting_win = setting_win
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setWindowState(Qt.WindowFullScreen)
        self.setWindowOpacity(0.3)
        self.setCursor(Qt.CrossCursor)
        self.start_pos = None
        self.end_pos = None
        self.is_selecting = False
        
        print("正在載入本地 EasyOCR 模型...")
        self.local_reader = easyocr.Reader(['en', 'ch_tra'], gpu=False)

    def paintEvent(self, event):
        if self.is_selecting and self.start_pos and self.end_pos:
            painter = QPainter(self)
            painter.setPen(QPen(QColor(0, 255, 255), 3))
            painter.drawRect(QRect(self.start_pos, self.end_pos))

    def mousePressEvent(self, event):
        self.start_pos = event.pos()
        self.is_selecting = True

    def mouseMoveEvent(self, event):
        self.end_pos = event.pos()
        self.update()

    def mouseReleaseEvent(self, event):
        self.is_selecting = False
        rect = QRect(self.start_pos, event.pos()).normalized()
        self.hide()
        
        if rect.width() < 10 or rect.height() < 10:
            return
            
        task_id = f"task_{rect.left()}_{rect.top()}_{random.randint(100, 999)}"
        current_settings = self.setting_win.get_settings()
        threading.Thread(target=self.process_translation, args=(rect, task_id, current_settings), daemon=True).start()

    def process_translation(self, rect, task_id, settings):
        self.comm.update_status.emit(task_id, "第一階段：正在處理擷取畫面...", False)
        
        screen = QGuiApplication.primaryScreen()
        ratio = screen.devicePixelRatio()
        bbox = (rect.left()*ratio, rect.top()*ratio, rect.right()*ratio, rect.bottom()*ratio)
        img = ImageGrab.grab(bbox)
        temp_path = f"snip_{task_id}.png"
        img.save(temp_path)

        if settings["use_gemini"] and not settings["api_key"]:
            self.comm.update_status.emit(task_id, "錯誤: 請先在主設定面板填入 Gemini API Key！", True)
            if os.path.exists(temp_path): os.remove(temp_path)
            return

        try:
            if settings["use_gemini"]:
                # 模式 A：純 Gemini 翻譯
                model_instance = genai.GenerativeModel(settings["model"])
                self.comm.update_status.emit(task_id, f"第二階段：圖片上傳至 Google 伺服器 ({settings['model']})...", False)
                sample_file = genai.upload_file(path=temp_path)
                
                self.comm.update_status.emit(task_id, "第二階段：Gemini AI 正在思考大腦翻譯中...", False)
                response = model_instance.generate_content([
                    sample_file, 
                    "你是一個專業的螢幕翻譯工具。請辨識圖中文字並翻譯成繁體中文。請直接回傳翻譯結果，不要有任何多餘的解釋或標點符號。"
                ])
                self.comm.update_status.emit(task_id, response.text, True)
                
            else:
                # 模式 B：真．本地極速機翻
                self.comm.update_status.emit(task_id, "第二階段：本地 OCR 正在全速辨識文字...", False)
                ocr_results = self.local_reader.readtext(temp_path, detail=0)
                raw_text = " ".join(ocr_results).strip()
                
                if not raw_text:
                    self.comm.update_status.emit(task_id, "本地 OCR 未在選取區域偵測到任何文字。", True)
                    return
                
                self.comm.update_status.emit(task_id, "第二階段：透過傳統 Google 通道極速翻譯中...", False)
                translator = Translator()
                translated = translator.translate(raw_text, dest='zh-tw')
                self.comm.update_status.emit(task_id, f"[傳統機翻]\n{translated.text}", True)

        except Exception as e:
            self.comm.update_status.emit(task_id, f"錯誤: {str(e)}\n(提示: 請檢查 API Key 是否正確或網路是否斷線)", True)
        finally:
            if os.path.exists(temp_path): os.remove(temp_path)

# --- 4. 總管理器 (包含智慧多排避空與自動清理) ---
class MainApp:
    def __init__(self):
        self.app = QApplication(sys.argv)
        self.comm = Communicate()
        
        self.setting_win = SettingWindow(self.comm)
        self.snipper = SnippingWidget(self.comm, self.setting_win)
        self.active_widgets = {}

        self.comm.snip_requested.connect(self.snipper.showFullScreen)
        self.comm.update_status.connect(self.handle_status_update)
        
        keyboard.unhook_all()
        keyboard.add_hotkey('ctrl+alt+s', lambda: self.comm.snip_requested.emit())
        
        self.setting_win.show()
        sys.exit(self.app.exec())

    def handle_status_update(self, task_id, text, is_final):
        # 定期清洗已被使用者手動點 ✕ 關閉的視窗名單
        self.active_widgets = {tid: w for tid, w in self.active_widgets.items() if w.isVisible()}

        if task_id in self.active_widgets:
            self.active_widgets[task_id].update_content(text, is_final)
        else:
            screen_geo = QGuiApplication.primaryScreen().availableGeometry()
            
            # 第一排初始位置
            x = screen_geo.right() - 400
            current_index = len(self.active_widgets)
            calculated_y = screen_geo.top() + 40 + (current_index * 310)
            
            # 核心防錯：當垂直排列快要超過螢幕底部時，自動另起左側新一排排列
            if calculated_y + 300 > screen_geo.bottom():
                x = x - 390
                row_capacity = max(1, (screen_geo.height() - 40) // 310)
                calculated_y = screen_geo.top() + 40 + ((current_index % row_capacity) * 310)
                
                # 如果連第二排都滿了，就強制洗回右上角最上方
                if x < screen_geo.left():
                    x = screen_geo.right() - 400
                    calculated_y = screen_geo.top() + 40
            
            res = ResultWidget(task_id)
            res.move(x, calculated_y)
            res.closed_signal.connect(self.remove_widget_from_list)
            res.show()
            
            self.active_widgets[task_id] = res
            res.update_content(text, is_final)

    def remove_widget_from_list(self, task_id):
        if task_id in self.active_widgets:
            self.active_widgets.pop(task_id, None)

if __name__ == "__main__":
    MainApp()