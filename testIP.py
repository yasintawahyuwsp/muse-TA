# gabungan_eeg_ppg_app_final.py
import sys
import csv
import time
import os
import numpy as np
from scipy.signal import find_peaks, butter, filtfilt
from collections import deque
from PyQt6.QtCore import Qt, QTimer, QObject, pyqtSignal, QThread
from PyQt6.QtGui import QColor, QPalette, QLinearGradient, QBrush, QTextCursor, QTextCharFormat, QPen
from PyQt6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QLabel, QHBoxLayout,
    QGroupBox, QPushButton, QFileDialog, QGraphicsScene, QGraphicsView, QGraphicsEllipseItem,
    QLineEdit, QTextEdit, QSlider, QGridLayout, QCheckBox, QDial, QFrame
)
from pythonosc.dispatcher import Dispatcher
from pythonosc.osc_server import ThreadingOSCUDPServer

# --- tambahan untuk metronome audio ---
try:
    import pygame
    PYGAME_AVAILABLE = True
except Exception:
    PYGAME_AVAILABLE = False

# --- resource helper (PyInstaller safe) ---
def resource_path(relative_path):
    try:
        base_path = sys._MEIPASS
    except Exception:
        base_path = os.path.abspath(".")
    return os.path.join(base_path, relative_path)

# default sound file names (let user replace or put in same folder)
METRONOME_ACCENT_SOUND = "metronome_accent.wav"
METRONOME_NORMAL_SOUND = "metronome_normal.wav"


# ---------------------------
# PPG Signal Processing Logic
# ---------------------------
def process_ppg_data(raw_ppg_data, sampling_rate=256):
    if not isinstance(raw_ppg_data, (np.ndarray, list)) or len(raw_ppg_data) == 0:
        return 0, [], np.array([])

    ppg_signal = np.array(raw_ppg_data)

    low_cutoff = 0.5
    high_cutoff = 3.0
    nyquist_freq = 0.5 * sampling_rate
    low = low_cutoff / nyquist_freq
    high = high_cutoff / nyquist_freq
    b, a = butter(2, [low, high], btype='band')
    try:
        filtered_signal = filtfilt(b, a, ppg_signal)
    except Exception:
        filtered_signal = ppg_signal

    min_peak_distance = int(0.4 * sampling_rate)
    peaks, _ = find_peaks(filtered_signal, distance=min_peak_distance, prominence=0.05)

    if len(peaks) < 2:
        return 0, [], filtered_signal

    ibi_seconds = np.diff(peaks) / sampling_rate
    individual_bpms = 60 / ibi_seconds
    average_bpm = np.mean(individual_bpms)

    return average_bpm, ibi_seconds, filtered_signal

# ---------------------------
# Sensor widget (per sensor)
# ---------------------------
class SensorWidget(QGroupBox):
    def __init__(self, sensor_name, sensor_position):
        super().__init__(f"{sensor_name} ({sensor_position})")
        layout = QHBoxLayout()
        self.sliders = {}
        self.value_labels = {}
        bands = ["Delta", "Theta", "Alpha", "Beta", "Gamma"]

        band_colors = {
            "Delta": "red",
            "Theta": "purple",
            "Alpha": "lightblue",
            "Beta": "lightgreen",
            "Gamma": "yellow"
        }

        for band in bands:
            vbox = QVBoxLayout()
            color = band_colors.get(band, "white")

            label = QLabel(band)
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label.setStyleSheet(f"color:{color}; font-weight:bold;")

            slider = QSlider(Qt.Orientation.Vertical)
            slider.setRange(-50 , 125)
            slider.setValue(0)
            slider.setEnabled(False)
            slider.setFixedHeight(120)

            slider.setStyleSheet(f"QSlider::groove:vertical {{ background: rgba(255, 255, 255, 0.2); border: 1px solid rgba(255, 255, 255, 0.5); width: 8px; border-radius: 4px; }}"
                                 f"QSlider::handle:vertical {{ background-color: {color}; border: 1px solid rgba(255, 255, 255, 0.8); height: 12px; margin: -2px 0; border-radius: 6px; }}")

            value_label = QLabel("0")
            value_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            value_label.setStyleSheet(f"color:{color};")

            vbox.addWidget(label)
            vbox.addWidget(slider)
            vbox.addWidget(value_label)
            layout.addLayout(vbox)
            self.sliders[band] = slider
            self.value_labels[band] = value_label

        self.setLayout(layout)
        self.setStyleSheet(
            "QGroupBox { background-color: rgba(0,0,0,0.5); border:1px solid #3a86ff; border-radius:8px; }"
        )

    def update_band(self, band, value):
        try:
            fv = float(value)
            if abs(fv) <= 1.5:
                norm_val = int(max(-50, min(125, fv * 100)))
            else:
                norm_val = int(max(-50, min(125, fv)))
        except:
            norm_val = 0
        if band in self.sliders:
            self.sliders[band].setValue(norm_val)
            self.value_labels[band].setText(str(norm_val))

    def update_band_visual(self, band, value):
        try:
            fv = float(value)
        except:
            fv = 0.0
        if band in self.sliders:
            v_clamped = int(max(self.sliders[band].minimum(), min(self.sliders[band].maximum(), fv)))
            self.sliders[band].setValue(v_clamped)
            self.value_labels[band].setText(f"{fv:.2f}")

# ---------------------------
# Russell Circumplex view
# ---------------------------
class RussellCircumplex(QGraphicsView):
    def __init__(self, size=420):
        super().__init__()
        self.size = size
        self.scene = QGraphicsScene()
        self.setScene(self.scene)
        self.setFixedSize(self.size, self.size)
        half = 200
        self.setSceneRect(-half, -half, half * 2, half * 2)

        # 🎨 Warna tema gelap
        bg_color = QColor("#0E1117")
        axis_color = QColor("#A6B1E1")
        grid_color = QColor("#444B6E")
        label_color = QColor("#E0E0E0")
        outer_label_color = QColor("#7D8597")
        point_color = QColor("#FF5C5C")

        self.setBackgroundBrush(QBrush(bg_color))

        # --- Pena garis ---
        pen_axes = QPen(axis_color)
        pen_axes.setWidth(2)
        pen_dashed = QPen(grid_color)
        pen_dashed.setStyle(Qt.PenStyle.DashLine)
        pen_dashed.setWidth(1)

        # --- Sumbu utama (X dan Y) ---
        self.scene.addLine(-half, 0, half, 0, pen_axes)
        self.scene.addLine(0, -half, 0, half, pen_axes)

        # --- Kotak tengah dashed ---
        inner = 100
        self.scene.addRect(-inner, -inner, inner * 2, inner * 2, pen_dashed)

        # --- Label kuadran tengah ---
        quadrant_labels = {
            "FOC I": (50, -50),
            "FOC II": (50, 50),
            "FOC III": (-100, -50),
            "FOC IV": (-100, 50)
        }
        for text, (x, y) in quadrant_labels.items():
            t = self.scene.addText(text)
            t.setDefaultTextColor(label_color)
            t.setPos(x, y)
            t.setScale(1.4)

        # --- Label luar (E = eksternal) ---
        outer_labels = {
            "FOC I (E)": (half - 130, -half + 40),
            "FOC II (E)": (half - 130, half - 60),
            "FOC III (E)": (-half + 40, -half + 40),
            "FOC IV (E)": (-half + 40, half - 60)
        }
        for text, (x, y) in outer_labels.items():
            t = self.scene.addText(text)
            t.setDefaultTextColor(outer_label_color)
            t.setPos(x, y)
            t.setScale(1.0)

        # --- Label sumbu ---
        label_high = self.scene.addText("High")
        label_high.setDefaultTextColor(label_color)
        label_high.setPos(-20, -half + 10)

        label_low = self.scene.addText("Low")
        label_low.setDefaultTextColor(label_color)
        label_low.setPos(-15, half - 30)

        label_pos = self.scene.addText("Positive")
        label_pos.setDefaultTextColor(label_color)
        label_pos.setPos(half - 80, -10)

        label_neg = self.scene.addText("Negative")
        label_neg.setDefaultTextColor(label_color)
        label_neg.setPos(-half + 10, -10)

        # --- Nilai numerik sumbu ---
        ticks = [-1.0, -0.5, 0, 0.5, 1.0]
        for val in ticks:
            x = val * (half - 40)
            y = -val * (half - 40)
            # X-axis
            tx = self.scene.addText(f"{val:.1f}")
            tx.setDefaultTextColor(grid_color)
            tx.setPos(x - 10, 8)
            # Y-axis
            ty = self.scene.addText(f"{val:.1f}")
            ty.setDefaultTextColor(grid_color)
            ty.setPos(8, y - 10)

        # --- Titik emosi (merah) ---
        self.point = QGraphicsEllipseItem(-7, -7, 14, 14)
        self.point.setBrush(point_color)
        self.point.setPen(QPen(Qt.PenStyle.NoPen))
        self.scene.addItem(self.point)

    def update_point(self, valence, arousal):
        half = int(self.scene.width() / 2)
        x = int(valence * (half - 40))
        y = int(-arousal * (half - 40))
        self.point.setRect(x - 7, y - 7, 14, 14)

# ---------------------------
# Emotion & BPM helpers
# ---------------------------
def _sigmoid(x, k=1.0, x0=1.0):
    return 1.0 / (1.0 + np.exp(-k * (x - x0)))

def compute_valence_arousal_from_bands(latest_band_values, bpm):
    def get_band(sensor, band):
        return float(latest_band_values.get(sensor, {}).get(band, 0.0) or 0.0)

    alpha_left = get_band("AF7", "Alpha")
    alpha_right = get_band("AF8", "Alpha")

    eps = 1e-8
    valence_raw = (alpha_right - alpha_left) / (alpha_right + alpha_left + eps)
    valence = float(np.clip(valence_raw, -1.0, 1.0))

    beta_left = get_band("AF7", "Beta")
    beta_right = get_band("AF8", "Beta")
    gamma_left = get_band("AF7", "Gamma")
    gamma_right = get_band("AF8", "Gamma")

    frontal_power = (beta_left + beta_right + gamma_left + gamma_right) / 4.0
    alpha_mean = (alpha_left + alpha_right) / 2.0 + eps

    ratio = frontal_power / alpha_mean
    eeg_arousal_norm = _sigmoid(ratio, k=1.2, x0=1.0)

    try:
        bpm_val = float(bpm)
    except:
        bpm_val = 60.0
    bpm_norm = (bpm_val - 50.0) / (120.0 - 50.0)
    bpm_norm = float(np.clip(bpm_norm, 0.0, 1.0))

    combined = 0.75 * eeg_arousal_norm + 0.25 * bpm_norm
    arousal = float(np.clip(combined * 2.0 - 1.0, -1.0, 1.0))

    return valence, arousal

def classify_emotion_label_normalized(val_norm, ar_norm):
    v = val_norm
    a = ar_norm
    if v >= 0.35 and a >= 0.25:
        return "Gembira"
    if v >= 0.25 and a < 0.25:
        return "Tenang"
    if v <= -0.35 and a >= 0.25:
        return "Marah"
    if v <= -0.25 and a < -0.15:
        return "Sedih"
    if abs(v) < 0.25 and a >= 0.30:
        return "Cemas"
    if v < 0.15 and a <= -0.45:
        return "Bosan"
    if v < -0.25 and a > 0.10 and a < 0.30:
        return "Takut"
    return "Netral"

# ---------------------------
# Simple BPM container
# ---------------------------
class BPMHandler:
    def __init__(self):
        self.bpm = 75.0

    def update_bpm(self, value):
        try:
            val = float(value)
            if val > 0:
                self.bpm = val
        except:
            pass

    def get_bpm(self):
        return self.bpm

# ---------------------------
# OSC worker (gabungan EEG + PPG)
# ---------------------------
class OscWorker(QObject):
    band_updated = pyqtSignal(str, str, float)  # sensor, band, value
    bpm_updated = pyqtSignal(float)
    ppg_raw_updated = pyqtSignal(list)
    log_message = pyqtSignal(str, str)  # text, color

    def __init__(self, ip, port):
        super().__init__()
        self.ip = ip
        self.port = port
        self.server = None
        self._running = False

    def start_osc(self):
        try:
            disp = Dispatcher()
            def default_handler(address, *args):
                self.log_message.emit(f"[DEFAULT] {address} {args}", "white")
            disp.set_default_handler(default_handler)

            disp.map("/muse/eeg", self.eeg_handler)
            bpm_addresses = [
                "/muse/elements/hband/bpm",
                "/muse/elements/bpm",
                "/muse/elements/heart_rate",
                "/muse/heart/bpm",
            ]
            for addr in bpm_addresses:
                try:
                    disp.map(addr, self.bpm_handler)
                except:
                    pass

            for band in ["delta", "theta", "alpha", "beta", "gamma"]:
                try:
                    disp.map(f"/muse/elements/{band}_absolute", self.band_handler)
                except:
                    pass

            try:
                disp.map("/muse/ppg", self.ppg_handler)
            except:
                pass

            self.server = ThreadingOSCUDPServer((self.ip, self.port), disp)
            self._running = True
            self.log_message.emit(f"OSC server running on {self.ip}:{self.port}", "green")
            self.server.serve_forever()
        except Exception as e:
            self.log_message.emit(f"OSC start error: {e}", "red")
            self._running = False

    def stop_osc(self):
        try:
            if self.server:
                try:
                    self.server.shutdown()
                except:
                    pass
                try:
                    self.server.server_close()
                except:
                    pass
                self.log_message.emit("OSC server stopped.", "red")
                self.server = None
            self._running = False
        except Exception as e:
            self.log_message.emit(f"OSC stop error: {e}", "red")

    # Handlers
    def eeg_handler(self, address, *values):
        sensors = ["TP9", "AF7", "AF8", "TP10"]
        for i, v in enumerate(values):
            if i >= len(sensors):
                break
            try:
                val = float(v)
            except:
                val = 0.0
            self.band_updated.emit(sensors[i], "EEG", val)
        self.log_message.emit(f"{address} -> {values}", "yellow")

    def band_handler(self, address, *values):
        band_part = address.split("/")[-1]
        band = band_part.replace("_absolute", "")
        sensors = ["TP9", "AF7", "AF8", "TP10"]
        for i, v in enumerate(values):
            if i >= len(sensors):
                break
            try:
                val = float(v)
            except:
                val = 0.0
            self.band_updated.emit(sensors[i], band.capitalize(), val)
        self.log_message.emit(f"{address} -> {values}", "cyan")

    def bpm_handler(self, address, *values):
        if values:
            try:
                bpm = float(values[0])
            except:
                bpm = 0.0
            if bpm > 0:
                self.bpm_updated.emit(bpm)
                self.log_message.emit(f"{address} -> {values[0]}", "magenta")

    def ppg_handler(self, address, *values):
        if values:
            try:
                raw_ppg_list = [float(v) for v in values]
                self.ppg_raw_updated.emit(raw_ppg_list)
                self.log_message.emit(f"{address} -> {len(raw_ppg_list)} samples", "magenta")
            except Exception as e:
                self.log_message.emit(f"PPG handler error: {e}", "red")

# ---------------------------
# Main UI App (layout + metronome)
# ---------------------------
class EEGApp(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("EEG OSC App (Metronome terintegrasi)")
        self.setGeometry(50, 50, 1280, 820)

        # background gradient
        palette = QPalette()
        gradient = QLinearGradient(0, 0, 0, 900)
        gradient.setColorAt(0.0, QColor("#0b1020"))
        gradient.setColorAt(1.0, QColor("#12141a"))
        palette.setBrush(QPalette.ColorRole.Window, QBrush(gradient))
        self.setPalette(palette)

        main_layout = QHBoxLayout()

        # LEFT
        left_frame = QFrame()
        left_frame.setMinimumWidth(640)
        left_layout = QVBoxLayout()
        left_frame.setLayout(left_layout)

        sensors_group = QGroupBox("AT / TP Gelombang")
        sensors_group.setStyleSheet("QGroupBox { color: white; font-weight:bold; }")
        grid = QGridLayout()
        sensor_info = {"AF7": "Left Frontal", "AF8": "Right Frontal", "TP9": "Left Temporal", "TP10": "Right Temporal"}
        self.sensors = {}
        order = [("AF7", "Left Frontal"), ("AF8", "Right Frontal"), ("TP9", "Left Temporal"), ("TP10", "Right Temporal")]
        positions = [(0,0), (0,1), (1,0), (1,1)]
        for (name,pos), (r,c) in zip(order, positions):
            widget = SensorWidget(name, pos)
            self.sensors[name] = widget
            grid.addWidget(widget, r, c)
        sensors_group.setLayout(grid)
        left_layout.addWidget(sensors_group)

        ctrl_group = QGroupBox("Controls")
        ctrl_group.setStyleSheet("QGroupBox { color: white; font-weight:bold; }")
        ctrl_layout = QVBoxLayout()

        conn_layout = QHBoxLayout()
        self.ip_input = QLineEdit("0.0.0.0")
        self.port_input = QLineEdit("5000")
        self.connect_btn = QPushButton("Connect OSC")
        self.connect_btn.clicked.connect(self.connect_osc)
        self.disconnect_btn = QPushButton("Disconnect OSC")
        self.disconnect_btn.clicked.connect(self.disconnect_osc)
        self.disconnect_btn.setEnabled(False)
        self.status_label = QLabel("Status: Disconnected")
        self.status_label.setStyleSheet("color:#ffffff")
        conn_layout.addWidget(QLabel("IP:"))
        conn_layout.addWidget(self.ip_input)
        conn_layout.addWidget(QLabel("Port:"))
        conn_layout.addWidget(self.port_input)
        ctrl_layout.addLayout(conn_layout)

        btn_row = QHBoxLayout()
        btn_row.addWidget(self.connect_btn)
        btn_row.addWidget(self.disconnect_btn)
        btn_row.addWidget(self.status_label)
        ctrl_layout.addLayout(btn_row)

        csv_row = QHBoxLayout()
        self.start_csv_btn = QPushButton("Start CSV Logging")
        self.start_csv_btn.clicked.connect(self.start_csv)
        self.stop_csv_btn = QPushButton("Stop CSV Logging")
        self.stop_csv_btn.clicked.connect(self.stop_csv)
        csv_row.addWidget(self.start_csv_btn)
        csv_row.addWidget(self.stop_csv_btn)
        ctrl_layout.addLayout(csv_row)

        ctrl_group.setLayout(ctrl_layout)
        left_layout.addWidget(ctrl_group)

        # RIGHT
        right_frame = QFrame()
        right_layout = QVBoxLayout()
        right_frame.setLayout(right_layout)

        self.circumplex = RussellCircumplex(size=420)
        right_layout.addWidget(self.circumplex, alignment=Qt.AlignmentFlag.AlignCenter)

        self.emotion_label = QLabel("Emotion: Netral")
        self.emotion_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.emotion_label.setStyleSheet("color:white; font-size:18pt; font-weight:bold;")
        right_layout.addWidget(self.emotion_label)

        self.bpm_label = QLabel("BPM: 70")
        self.bpm_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.bpm_label.setStyleSheet("color:#22c55e; font-size:16pt; font-weight:bold;")
        right_layout.addWidget(self.bpm_label)

        # Metronome controls (Start / Pause / Stop)
        meta_box = QGroupBox("Metronome")
        meta_box.setStyleSheet("QGroupBox { color: white; font-weight:bold; }")
        meta_layout = QHBoxLayout()

        self.met_start_btn = QPushButton("Start")
        self.met_start_btn.clicked.connect(self.met_start)
        self.met_pause_btn = QPushButton("Pause")
        self.met_pause_btn.clicked.connect(self.met_pause)
        self.met_stop_btn = QPushButton("Stop")
        self.met_stop_btn.clicked.connect(self.met_stop)
        meta_layout.addWidget(self.met_start_btn)
        meta_layout.addWidget(self.met_pause_btn)
        meta_layout.addWidget(self.met_stop_btn)

        # audio on/off checkbox
        self.audio_on_cb = QCheckBox("Audio On")
        self.audio_on_cb.setChecked(True)
        meta_layout.addWidget(self.audio_on_cb)


        # Metronome visual lights (4 small QLabel circles)
        lights_col = QVBoxLayout()
        lights_label = QLabel("Visual Beat")
        lights_label.setStyleSheet("color:white")
        lights_col.addWidget(lights_label, alignment=Qt.AlignmentFlag.AlignCenter)
        lights_row = QHBoxLayout()
        self.met_lights = []
        for i in range(4):
            lbl = QLabel()
            lbl.setFixedSize(22,22)
            lbl.setStyleSheet("background-color:#333333; border-radius:11px; border:2px solid #555555;")
            lights_row.addWidget(lbl)
            self.met_lights.append(lbl)
        lights_col.addLayout(lights_row)
        meta_layout.addLayout(lights_col)

        # Buttons: Metronome audio toggle & Piano/Audio Guide toggle
        self.met_audio_btn = QPushButton("Metronom L ON")
        self.met_audio_btn.setCheckable(True)
        self.met_audio_btn.setChecked(True)
        self.met_audio_btn.clicked.connect(self.toggle_metronome_audio)
        meta_layout.addWidget(self.met_audio_btn)

        self.piano_audio_btn = QPushButton("Piano R OFF")
        self.piano_audio_btn.setCheckable(True)
        self.piano_audio_btn.setChecked(False)
        self.piano_audio_btn.clicked.connect(self.toggle_piano_audio)
        meta_layout.addWidget(self.piano_audio_btn)

        meta_box.setLayout(meta_layout)
        right_layout.addWidget(meta_box)

        # Log panel
        self.log_panel = QTextEdit()
        self.log_panel.setReadOnly(True)
        self.log_panel.setFixedHeight(150)
        right_layout.addWidget(self.log_panel)

        main_layout.addWidget(left_frame)
        main_layout.addWidget(right_frame)
        self.setLayout(main_layout)

        # internal state
        self.csv_file = None
        self.csv_writer = None
        self.osc_thread = None
        self.osc_worker = None
        self.osc_connected = False
        self.record_start_time = None
        self.bpm_handler = BPMHandler()

        # Metronome internal
        self.metronome_timer = QTimer()
        self.metronome_timer.timeout.connect(self.met_tick)
        self.metronome_running = False
        self.metronome_paused = False
        self.tempo_multiplier = 1.0
        self.met_tick_index = 0   # 0..3 -> accent at 0
        self.metronome_audio_active = True
        self.audio_guide_active = False

        # pygame sounds
        self.pygame_accent_sound = None
        self.pygame_normal_sound = None
        self.pygame_audio_guide_sound = None
        self.init_pygame_sounds()

        # timers
        self.ui_timer = QTimer()
        self.ui_timer.timeout.connect(self.update_emotion)
        self.ui_timer.start(500)
        self.record_timer = QTimer()
        self.record_timer.timeout.connect(self.update_record_time)

        self.latest_band_values = {s: {"Delta":0.0,"Theta":0.0,"Alpha":0.0,"Beta":0.0,"Gamma":0.0} for s in self.sensors}

        self.raw_ppg_data_buffer = []
        self.ppg_processing_timer = QTimer()
        self.ppg_processing_timer.timeout.connect(self.process_ppg_buffer)
        self.ppg_processing_timer.start(15000)

        self.val_buffer = deque(maxlen=300)
        self.ar_buffer = deque(maxlen=300)

    # ---------------------------
    # UI logging helper
    # ---------------------------
    def log_panel_append(self, text, color="white"):
        fmt = QTextCharFormat()
        fmt.setForeground(QColor(color))
        cursor = self.log_panel.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertText(text + "\n", fmt)
        self.log_panel.setTextCursor(cursor)
        self.log_panel.ensureCursorVisible()
        print(text)

    # ---------------------------
    # CSV logging
    # ---------------------------
    def start_csv(self):
        path, _ = QFileDialog.getSaveFileName(self, "Save CSV", "", "CSV Files (*.csv)")
        if path:
            try:
                self.csv_file = open(path, "w", newline="")
                self.csv_writer = csv.writer(self.csv_file)
                self.csv_writer.writerow(
                    ["timestamp", "sensor", "band", "value", "bpm", "valence_raw", "arousal_raw", "valence_norm", "arousal_norm", "emotion"])
                self.record_start_time = time.time()
                self.record_timer.start(1000)
                self.log_panel_append(f"CSV recording started: {path}", "green")
            except Exception as e:
                self.log_panel_append(f"Failed to open CSV: {e}", "red")

    def stop_csv(self):
        if self.csv_file:
            try:
                self.csv_file.close()
            except:
                pass
            self.csv_file = None
            self.csv_writer = None
            self.record_timer.stop()
            self.log_panel_append("CSV recording stopped.", "red")

    def update_record_time(self):
        if self.record_start_time:
            elapsed = int(time.time() - self.record_start_time)
            self.status_label.setText(f"Status: Recording {elapsed}s")

    # ---------------------------
    # Pygame sound initialization
    # ---------------------------
    def init_pygame_sounds(self):
        if not PYGAME_AVAILABLE:
            self.log_panel_append("Pygame tidak tersedia — audio metronom nonaktif.", "orange")
            return
        try:
            pygame.mixer.init()
            # load if exists
            accent_path = resource_path(METRONOME_ACCENT_SOUND)
            normal_path = resource_path(METRONOME_NORMAL_SOUND)

            if os.path.exists(accent_path):
                self.pygame_accent_sound = pygame.mixer.Sound(accent_path)
            if os.path.exists(normal_path):
                self.pygame_normal_sound = pygame.mixer.Sound(normal_path)
            # ensure at least one sound loaded; else log
            if not any([self.pygame_accent_sound, self.pygame_normal_sound]):
                self.log_panel_append("Tidak menemukan file WAV untuk metronom di folder aplikasi.", "orange")
            else:
                self.log_panel_append("Pygame mixer siap untuk metronom (jika file WAV ada).", "green")
        except Exception as e:
            self.log_panel_append(f"Gagal inisialisasi pygame mixer: {e}", "red")

    # ---------------------------
    # Metronome logic (integrated)
    # ---------------------------
    def compute_met_interval(self):
        bpm = self.bpm_handler.get_bpm()
        effective_bpm = max(20.0, bpm * self.tempo_multiplier)
        interval_ms = int(60000.0 / effective_bpm)
        return interval_ms

    def met_start(self):
        if not self.metronome_running or self.metronome_paused:
            interval = self.compute_met_interval()
            self.metronome_timer.start(interval)
            self.metronome_running = True
            self.metronome_paused = False
            self.log_panel_append(f"Metronome started. Interval {interval} ms", "green")

    def met_pause(self):
        if self.metronome_running:
            self.metronome_timer.stop()
            self.metronome_paused = True
            self.metronome_running = False
            self.log_panel_append("Metronome paused.", "orange")

    def met_stop(self):
        if self.metronome_running or self.metronome_paused:
            self.metronome_timer.stop()
            self.metronome_paused = False
            self.metronome_running = False
            self.met_tick_index = 0
            self.log_panel_append("Metronome stopped.", "red")
            # reset visuals
            for lbl in self.met_lights:
                lbl.setStyleSheet("background-color:#333333; border-radius:11px; border:2px solid #555555;")

    def met_tick(self):
        # Visual: flash one of four lights
        idx = self.met_tick_index % 4
        self.update_light_visual(idx)

        # Audio metronome playback
        if self.audio_on_cb.isChecked() and self.metronome_audio_active and PYGAME_AVAILABLE:
            try:
                if idx == 0 and self.pygame_accent_sound:
                    self.pygame_accent_sound.play()
                elif self.pygame_normal_sound:
                    self.pygame_normal_sound.play()
            except Exception as e:
                self.log_panel_append(f"Error play metronome sound: {e}", "red")

        # Audio guide logic (plays on right channel if enabled)
        if self.audio_guide_active and PYGAME_AVAILABLE and self.pygame_audio_guide_sound:
            # use current valence/arousal to decide; play occasionally (avoid overplay)
            val_raw, ar_raw = compute_valence_arousal_from_bands(self.latest_band_values, self.bpm_handler.get_bpm())
            # simplistic rule: if arousal high -> play at idx 0 or 2; else only at idx 0
            if ar_raw > 0:
                if idx in (0,2):
                    try:
                        self.pygame_audio_guide_sound.play()
                    except Exception as e:
                        self.log_panel_append(f"Audio guide error: {e}", "red")
            else:
                if idx == 0:
                    try:
                        self.pygame_audio_guide_sound.play()
                    except Exception as e:
                        self.log_panel_append(f"Audio guide error: {e}", "red")

        # visual bpm label flash
        self.bpm_label.setStyleSheet("color:#ffffff; font-size:16pt; font-weight:bold; background-color:#333333")
        QTimer.singleShot(80, lambda: self.bpm_label.setStyleSheet("color:#22c55e; font-size:16pt; font-weight:bold;"))

        # advance tick and adjust interval in case BPM changed
        self.met_tick_index = (self.met_tick_index + 1) % 4
        if self.metronome_running:
            self.metronome_timer.setInterval(self.compute_met_interval())

    def update_light_visual(self, idx):
        ACCENT_COLOR = "#2ecc71"
        NORMAL_BEAT_COLOR = "#95a5a6"
        OFF_COLOR = "#333333"
        OUTLINE = "#555555"

        # reset all to off
        for i, lbl in enumerate(self.met_lights):
            if i == idx:
                color = ACCENT_COLOR if i == 0 else NORMAL_BEAT_COLOR
                lbl.setStyleSheet(f"background-color:{color}; border-radius:11px; border:2px solid {color};")
                # schedule revert
                QTimer.singleShot(300, lambda l=lbl: l.setStyleSheet("background-color:#333333; border-radius:11px; border:2px solid #555555;"))
            else:
                lbl.setStyleSheet("background-color:#333333; border-radius:11px; border:2px solid #555555;")

    def on_tempo_change(self, v):
        self.tempo_multiplier = v / 100.0
        self.tempo_value_label.setText(f"{self.tempo_multiplier:.2f}×")
        if self.metronome_running:
            self.metronome_timer.setInterval(self.compute_met_interval())
        self.log_panel_append(f"Tempo multiplier: {self.tempo_multiplier:.2f}×", "cyan")

    def toggle_metronome_audio(self):
        self.metronome_audio_active = not self.metronome_audio_active
        if self.metronome_audio_active:
            self.met_audio_btn.setText("Metronom L ON")
            self.log_panel_append("Metronome audio: ON", "green")
        else:
            self.met_audio_btn.setText("Metronom L OFF")
            self.log_panel_append("Metronome audio: OFF", "orange")

    def toggle_piano_audio(self):
        self.audio_guide_active = not self.audio_guide_active
        if self.audio_guide_active:
            self.piano_audio_btn.setText("Piano R ON")
            self.log_panel_append("Piano audio guide: ON", "green")
        else:
            self.piano_audio_btn.setText("Piano R OFF")
            self.log_panel_append("Piano audio guide: OFF", "orange")

    # ---------------------------
    # Update from OSC signals
    # ---------------------------
    def update_band_value(self, sensor, band, value):
        try:
            fvalue = float(value)
        except:
            fvalue = 0.0

        if sensor in self.latest_band_values and band in self.latest_band_values[sensor]:
            self.latest_band_values[sensor][band] = fvalue

        if sensor in self.sensors:
            try:
                self.sensors[sensor].update_band(band, fvalue)
            except Exception:
                self.sensors[sensor].update_band_visual(band, fvalue)

        if self.csv_writer:
            try:
                timestamp = time.time()
                bpm = self.bpm_handler.get_bpm()
                val_raw, ar_raw = compute_valence_arousal_from_bands(self.latest_band_values, bpm)
                self.val_buffer.append(val_raw)
                self.ar_buffer.append(ar_raw)
                val_norm = self._normalize_from_buffer(self.val_buffer, val_raw)
                ar_norm = self._normalize_from_buffer(self.ar_buffer, ar_raw)
                label = classify_emotion_label_normalized(val_norm, ar_norm)
                self.csv_writer.writerow([timestamp, sensor, band, fvalue, bpm, val_raw, ar_raw, val_norm, ar_norm, label])
            except Exception as e:
                print("CSV write error:", e)

    def update_bpm_value(self, value):
        self.bpm_handler.update_bpm(value)
        bpm_display = int(round(self.bpm_handler.get_bpm()))
        self.bpm_label.setText(f"BPM: {bpm_display}")
        self.log_panel_append(f"BPM updated: {value} -> {bpm_display}", "magenta")
        if self.metronome_running:
            self.metronome_timer.setInterval(self.compute_met_interval())

    def update_emotion(self):
        bpm = self.bpm_handler.get_bpm()
        val_raw, ar_raw = compute_valence_arousal_from_bands(self.latest_band_values, bpm)
        self.val_buffer.append(val_raw)
        self.ar_buffer.append(ar_raw)
        val_norm = self._normalize_from_buffer(self.val_buffer, val_raw)
        ar_norm = self._normalize_from_buffer(self.ar_buffer, ar_raw)
        label = classify_emotion_label_normalized(val_norm, ar_norm)
        try:
            self.circumplex.update_point(val_norm, ar_norm)
        except:
            pass

        color_map = {
            "Tenang": "#3b82f6",
            "Senang": "#22c55e",
            "Sedih": "#8b5cf6",
            "Cemas": "#ef4444",
            "Netral": "white",
            "Marah": "#e11d48",
            "Takut": "#f97316",
            "Gembira": "#a3e635",
            "Bosan": "#6b7280"
        }
        self.emotion_label.setText(f"Emotion: {label} ({val_norm:.2f}, {ar_norm:.2f})")
        self.emotion_label.setStyleSheet(f"color:{color_map.get(label, 'white')}; font-size:18pt; font-weight:bold;")

    def _normalize_from_buffer(self, buffer, current_value):
        try:
            if len(buffer) == 0:
                return float(np.clip(current_value, -1.0, 1.0))
            arr = np.array(buffer)
            mn = np.nanmin(arr)
            mx = np.nanmax(arr)
            if np.isclose(mx, mn):
                return float(np.clip(current_value, -1.0, 1.0))
            norm = 2.0 * (current_value - mn) / (mx - mn) - 1.0
            return float(np.clip(norm, -1.0, 1.0))
        except Exception:
            return float(np.clip(current_value, -1.0, 1.0))

    # ---------------------------
    # PPG handling
    # ---------------------------
    def update_raw_ppg(self, values):
        self.raw_ppg_data_buffer.extend(values)
        self.log_panel_append(f"Menerima {len(values)} sampel PPG. Buffer: {len(self.raw_ppg_data_buffer)}", "magenta")

    def process_ppg_buffer(self):
        if len(self.raw_ppg_data_buffer) > 256 * 5:
            bpm, _, _ = process_ppg_data(self.raw_ppg_data_buffer, sampling_rate=256)
            if bpm > 0:
                self.bpm_handler.update_bpm(bpm)
                self.update_bpm_value(bpm)
                self.log_panel_append(f"BPM yang dihitung dari PPG: {bpm:.2f}", "green")
            else:
                self.log_panel_append("Tidak dapat menghitung BPM dari buffer PPG", "red")
            self.raw_ppg_data_buffer.clear()

    # ---------------------------
    # OSC connect / disconnect
    # ---------------------------
    def connect_osc(self):
        if not self.osc_connected:
            ip = self.ip_input.text().strip()
            try:
                port = int(self.port_input.text())
            except:
                self.log_panel_append("Port must be integer!", "red")
                return

            self.osc_thread = QThread()
            self.osc_worker = OscWorker(ip, port)
            self.osc_worker.moveToThread(self.osc_thread)

            self.osc_worker.band_updated.connect(self.update_band_value)
            self.osc_worker.bpm_updated.connect(self.update_bpm_value)
            self.osc_worker.ppg_raw_updated.connect(self.update_raw_ppg)
            self.osc_worker.log_message.connect(self.log_panel_append)

            self.osc_thread.started.connect(self.osc_worker.start_osc)
            self.osc_thread.finished.connect(self.osc_thread.deleteLater)

            self.osc_thread.start()
            self.osc_connected = True
            self.connect_btn.setEnabled(False)
            self.disconnect_btn.setEnabled(True)
            self.status_label.setText("Status: OSC Connected")
            self.log_panel_append(f"OSC connecting on {ip}:{port}", "green")

    def disconnect_osc(self):
        if self.osc_connected:
            if self.osc_worker:
                self.osc_worker.stop_osc()
            if self.osc_thread:
                self.osc_thread.quit()
                self.osc_thread.wait()
            self.osc_worker = None
            self.osc_thread = None
            self.osc_connected = False
            self.connect_btn.setEnabled(True)
            self.disconnect_btn.setEnabled(False)
            self.status_label.setText("Status: Disconnected")
            self.log_panel_append("OSC disconnected", "red")

# ---------------------------
# Run app
# ---------------------------
if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = EEGApp()
    window.show()
    sys.exit(app.exec())
