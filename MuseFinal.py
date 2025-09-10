import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import threading
import time
import math
import csv
from pythonosc import dispatcher, osc_server
import pygame
import os
import sys

# --- Fungsi untuk menemukan path sumber daya (PENTING untuk PyInstaller) ---
def resource_path(relative_path):
    """ Get absolute path to resource, works for dev and for PyInstaller """
    try:
        # PyInstaller creates a temp folder and stores path in _MEIPASS
        base_path = sys._MEIPASS
    except Exception:
        base_path = os.path.abspath(".")
    return os.path.join(base_path, relative_path)

# --- Variabel Global (Data dan Konfigurasi) ---
eeg_data = {
    "alpha": [0],
    "beta": [0],
    "theta": [0],
    "gamma": [0]
}
bpm = 75 # Default BPM

emosi = "netral"

tempo_lights_canvas = None
tempo_light_ids = []
current_light_index = 0
animation_active = False
metronome_thread = None
metronome_paused = False
metronome_running = False

# Variabel dan objek untuk Audio Guide
audio_guide_active = False
audio_guide_visual = None
audio_guide_dot_id = None
audio_guide_sound = None

# Tambahan variabel untuk kontrol audio
metronome_audio_active = False

# Pygame channel objects
channel_metronome = None
channel_audio_guide = None

ACCENT_COLOR = "#2ecc71"
NORMAL_BEAT_COLOR = "#95a5a6"
OFF_COLOR = "#333333"
OUTLINE_COLOR_OFF = "#555555"
AUDIO_GUIDE_ON_COLOR = "#FFD700"

FLASH_DURATION_MS = 300

last_bpm_update_time = 0
MIN_BPM_UPDATE_INTERVAL_SEC = 0.1

osc_server_thread = None
current_osc_server = None

# --- File Suara Metronom dan Piano ---
METRONOME_ACCENT_SOUND = "metronome_accent.wav"
METRONOME_NORMAL_SOUND = "metronome_normal.wav"
AUDIO_GUIDE_SOUND = "audio-guide.wav"

# --- Objek Suara Pygame ---
pygame_accent_sound = None
pygame_normal_sound = None

# --- Inisialisasi Pygame Mixer ---
def init_pygame_mixer():
    global pygame_accent_sound, pygame_normal_sound, audio_guide_sound, channel_metronome, channel_audio_guide
    try:
        pygame.mixer.init()

        # Memuat file audio dengan format WAV
        pygame_accent_sound = pygame.mixer.Sound(resource_path(METRONOME_ACCENT_SOUND))
        pygame_normal_sound = pygame.mixer.Sound(resource_path(METRONOME_NORMAL_SOUND))
        audio_guide_sound = pygame.mixer.Sound(resource_path(AUDIO_GUIDE_SOUND))

        # Mengalokasikan saluran audio dan mengaturnya ke pan kiri dan kanan
        pygame.mixer.set_num_channels(2)
        channel_metronome = pygame.mixer.Channel(0)
        channel_audio_guide = pygame.mixer.Channel(1)

        # Mengatur volume untuk pan
        channel_metronome.set_volume(1.0, 0.0)  # Pan Kiri
        channel_audio_guide.set_volume(0.0, 1.0) # Pan Kanan

        print("Pygame mixer initialized and sounds loaded.")
    except pygame.error as e:
        print(f"Error initializing Pygame mixer or loading sounds: {e}")
        messagebox.showerror("Audio Error", f"Gagal memuat file suara. Pastikan file WAV ada di folder yang sama dan valid.\nError: {e}")
        pygame_accent_sound = None
        pygame_normal_sound = None
        audio_guide_sound = None

# --- Handler OSC ---
def eeg_handler(unused_addr, *args):
    global eeg_data
    band = unused_addr.split("/")[-2]
    if args:
        average_value = sum(args) / len(args)
        eeg_data[band] = [average_value]
    else:
        eeg_data[band] = [0]

def bpm_handler(unused_addr, value):
    global bpm, last_bpm_update_time

    current_handler_time = time.perf_counter()
    if (current_handler_time - last_bpm_update_time) < MIN_BPM_UPDATE_INTERVAL_SEC:
        return
    last_bpm_update_time = current_handler_time

    try:
        new_bpm = int(value)
    except (ValueError, TypeError):
        print(f"Warning: Received non-integer BPM value: {value}. Ignoring.")
        return

    if new_bpm <= 0:
        new_bpm = 20

    if new_bpm != bpm:
        bpm = new_bpm
        if bpm < 20:
            bpm = 20
        if bpm > 280:
            bpm = 280

        print(f"BPM Updated: {bpm}")

# --- Klasifikasi & Mapping ---
def classify_emotion(eeg_data: dict) -> str:

    # Ini fungsi buat ambil nilai rata2 eeg
    def get_value(key: str, default=0.0) -> float:
        return float(eeg_data.get(key, [default])[0]) if eeg_data.get(key) else default

    # Ambil semua nilai EEG
    alpha, beta, theta, gamma = (
        get_value("alpha"),
        get_value("beta"),
        get_value("theta"),
        get_value("gamma"),
    )

    # Ini cek dulu eeg_data ada nilai nya ngga
    print(f"EEG Data -> Alpha: {alpha}, Beta: {beta}, Theta: {theta}, Gamma: {gamma}")

    # ini klasifikasi emosi yang kamu bikin tadi
    if alpha > beta and theta > gamma:
        return "tenang"
    if beta > alpha and gamma > theta:
        return "senang"
    if theta > alpha and beta < 0.1:
        return "sedih"
    if gamma > alpha and beta > 0.2:
        return "cemas"

    return "netral"

def bpm_to_tempo(bpm_val):
    return min(max(int(bpm_val), 20), 280)

def map_to_russell(eeg_data):
    alpha = eeg_data["alpha"][0] if eeg_data["alpha"] else 0.001
    beta = eeg_data["beta"][0] if eeg_data["beta"] else 0.001
    theta = eeg_data["theta"][0] if eeg_data["theta"] else 0.001
    gamma = eeg_data["gamma"][0] if eeg_data["gamma"] else 0.001

    if alpha == 0: alpha = 0.001
    if beta == 0: beta = 0.001
    if theta == 0: theta = 0.001
    if gamma == 0: gamma = 0.001

    arousal_ratio = math.log10(beta / alpha)
    valence_ratio = math.log10(gamma / theta)

    valence = min(max(valence_ratio * 1.5, -1), 1)
    arousal = min(max(arousal_ratio * 1.5, -1), 1)

    return valence, arousal


# --- Fungsi Metronom Visual dan Audio ---
def metronome_loop():
    global current_light_index, tempo_lights_canvas, tempo_light_ids, metronome_running, bpm, metronome_paused
    global audio_guide_active, metronome_audio_active, channel_metronome, channel_audio_guide

    clock = pygame.time.Clock()

    while metronome_running:
        while metronome_paused:
            time.sleep(0.01)

        if not metronome_running:
            break

        current_fps = bpm / 60.0
        clock.tick(current_fps)

        if tempo_lights_canvas and tempo_lights_canvas.winfo_exists():
            tempo_lights_canvas.after(0, update_light_visual, current_light_index)

        # Logika Audio Metronom (diputar di saluran Kiri)
        if metronome_audio_active and pygame_accent_sound and pygame_normal_sound:
            try:
                # Pastikan saluran tidak sibuk sebelum memutar
                if not channel_metronome.get_busy():
                    if current_light_index == 0:
                        channel_metronome.play(pygame_accent_sound)
                    else:
                        channel_metronome.play(pygame_normal_sound)
            except Exception as e:
                print(f"Error playing metronome sound with Pygame: {e}")

        # Logika untuk Audio Guide (diputar di saluran Kanan)
        if audio_guide_active:
            play_audio_guide_sound()

        current_light_index = (current_light_index + 1) % len(tempo_light_ids)

# --- FUNGSI METRONOM & AUDIO GUIDE TERPISAH ---
def start_metronome(start_button, pause_button, stop_button):
    global metronome_running, metronome_paused, metronome_thread, current_light_index

    if metronome_running:
        return

    metronome_running = True
    metronome_paused = False
    current_light_index = 0

    start_button.config(state=tk.DISABLED, text="Start")
    pause_button.config(state=tk.NORMAL, text="Pause")
    stop_button.config(state=tk.NORMAL)

    print("Metronome started from beginning.")
    metronome_thread = threading.Thread(target=metronome_loop, daemon=True)
    metronome_thread.start()

def pause_resume_metronome(start_button, pause_button, stop_button):
    global metronome_paused, metronome_running

    if not metronome_running:
        start_metronome(start_button, pause_button, stop_button)
        return

    if metronome_paused:
        metronome_paused = False
        pause_button.config(text="Pause")
        print("Metronome resumed.")
    else:
        metronome_paused = True
        pause_button.config(text="Resume")
        print("Metronome paused.")

    if tempo_lights_canvas:
        tempo_lights_canvas.after(0, lambda: [tempo_lights_canvas.itemconfig(lid, fill=OFF_COLOR, outline=OUTLINE_COLOR_OFF) for lid in tempo_light_ids])
    if audio_guide_visual:
        audio_guide_visual.after(0, lambda: audio_guide_visual.itemconfig(audio_guide_dot_id, fill=OFF_COLOR))


def stop_metronome(start_button, pause_button, stop_button):
    global metronome_running, metronome_paused, metronome_thread, current_light_index

    metronome_running = False
    metronome_paused = False
    current_light_index = 0

    start_button.config(state=tk.NORMAL, text="Start")
    pause_button.config(state=tk.DISABLED, text="Pause")
    stop_button.config(state=tk.DISABLED)

    if metronome_thread and metronome_thread.is_alive():
        metronome_thread.join(timeout=0.1)

    print("Metronome stopped.")
    if tempo_lights_canvas:
        tempo_lights_canvas.after(0, lambda: [tempo_lights_canvas.itemconfig(lid, fill=OFF_COLOR, outline=OUTLINE_COLOR_OFF) for lid in tempo_light_ids])
    if audio_guide_visual:
        audio_guide_visual.after(0, lambda: audio_guide_visual.itemconfig(audio_guide_dot_id, fill=OFF_COLOR))

def update_light_visual(light_idx):
    global tempo_lights_canvas, tempo_light_ids
    if not tempo_lights_canvas.winfo_exists():
        return

    for lid in tempo_light_ids:
        tempo_lights_canvas.itemconfig(lid, fill=OFF_COLOR, outline=OUTLINE_COLOR_OFF)

    target_fill_color = ACCENT_COLOR if light_idx == 0 else NORMAL_BEAT_COLOR
    target_outline_color = target_fill_color

    if light_idx < len(tempo_light_ids):
        tempo_lights_canvas.itemconfig(tempo_light_ids[light_idx], fill=target_fill_color, outline=target_outline_color)
        light_to_turn_off_id = tempo_light_ids[light_idx]
        tempo_lights_canvas.after(FLASH_DURATION_MS,
                                  lambda id=light_to_turn_off_id: tempo_lights_canvas.itemconfig(id, fill=OFF_COLOR, outline=OUTLINE_COLOR_OFF))

# --- Fungsi Audio Guide BARU ---
def play_audio_guide_sound():
    global audio_guide_visual, audio_guide_dot_id, current_light_index, audio_guide_sound, channel_audio_guide

    valence, arousal = map_to_russell(eeg_data)

    play_sound = False

    if arousal > 0: # Kuadran 1 & 2 (High Arousal)
        if current_light_index == 0 or current_light_index == 2:
            if audio_guide_sound and not channel_audio_guide.get_busy():
                channel_audio_guide.play(audio_guide_sound)
                play_sound = True
    else: # Kuadran 3 & 4 (Low Arousal)
        if current_light_index == 0:
            if audio_guide_sound and not channel_audio_guide.get_busy():
                channel_audio_guide.play(audio_guide_sound)
                play_sound = True

    if play_sound and audio_guide_visual:
        audio_guide_visual.itemconfig(audio_guide_dot_id, fill=AUDIO_GUIDE_ON_COLOR)
        audio_guide_visual.after(FLASH_DURATION_MS, lambda: audio_guide_visual.itemconfig(audio_guide_dot_id, fill=OFF_COLOR))

def toggle_metronome_audio(button):
    global metronome_audio_active
    metronome_audio_active = not metronome_audio_active
    if metronome_audio_active:
        button.config(text="Metronom L ON", style="Primary.TButton")
        print("Metronome Audio: ON (L Channel)")
    else:
        button.config(text="Metronom L OFF", style="Danger.TButton")
        print("Metronome Audio: OFF")
        channel_metronome.stop()

def toggle_piano_audio(button):
    global audio_guide_active
    audio_guide_active = not audio_guide_active
    if audio_guide_active:
        button.config(text="Piano R ON", style="Primary.TButton")
        print("Piano Audio: ON (R Channel)")
    else:
        button.config(text="Piano R OFF", style="Danger.TButton")
        print("Piano Audio: OFF")
        if audio_guide_visual:
            audio_guide_visual.itemconfig(audio_guide_dot_id, fill=OFF_COLOR)
        channel_audio_guide.stop()


# --- Fungsi Update GUI ---
def update_gui(emosi_var_local, tempo_var_local):
    global emosi, bpm
    while True:
        emosi = classify_emotion()
        tempo = bpm_to_tempo(bpm)
        emosi_var_local.set(emosi.upper())
        tempo_var_local.set(f"{tempo} BPM")
        time.sleep(0.1)

# --- FUNGSI UPDATE RUSSELL'S MODEL DI HALAMAN UTAMA ---
def update_russell_gui_main(canvas, dot_id_local, root):
    while root.winfo_exists():
        valence, arousal = map_to_russell(eeg_data)

        # Gunakan ukuran statis seperti permintaan
        width, height = 400, 400
        center_x, center_y = width / 2, height / 2

        mapped_x = center_x + (valence * 100)
        mapped_y = center_y - (arousal * 100)

        try:
            canvas.coords(dot_id_local, mapped_x-5, mapped_y-5, mapped_x+5, mapped_y+5)
        except tk.TclError:
            print("Russell's window closed. Stopping update thread.")
            break

        time.sleep(0.1)

# --- Fungsi dan Logika OSC Server ---
def debug_handler(address, *args):
    print(f"Received OSC message: Address='{address}', Data='{args}'")

def start_osc_server_action(ip_var, port_var, status_label):
    global osc_server_thread, current_osc_server
    if current_osc_server:
        try:
            current_osc_server.shutdown()
            current_osc_server.server_close()
        except Exception as e:
            print(f"Error stopping previous OSC server: {e}")
        current_osc_server = None
    input_ip = ip_var.get()
    input_port = port_var.get()
    try:
        port = int(input_port)
        if not (1024 <= port <= 65535):
            raise ValueError("Port harus antara 1024 dan 65535.")
        if not all(0 <= int(part) <= 255 for part in input_ip.split('.')) or len(input_ip.split('.')) != 4:
            raise ValueError("Format IP Address tidak valid.")
    except ValueError as e:
        messagebox.showerror("Input Error", f"IP Address atau Port tidak valid: {e}")
        status_label.config(text="Status: Input Error", foreground="red")
        return
    disp = dispatcher.Dispatcher()
    disp.set_default_handler(debug_handler)
    for band in ["alpha", "beta", "theta", "gamma"]:
        disp.map(f"/muse/elements/{band}_relative", eeg_handler)
    disp.map("/muse/heart/bpm", bpm_handler)
    try:
        current_osc_server = osc_server.ThreadingOSCUDPServer((input_ip, port), disp)
        osc_server_thread = threading.Thread(target=current_osc_server.serve_forever, daemon=True)
        osc_server_thread.start()
        print(f"OSC Server listening on {input_ip}:{port}")
        status_label.config(text=f"Status: Listening on {input_ip}:{port}", foreground="lightgreen")
        messagebox.showinfo("Server OSC", f"Server OSC berhasil dimulai di {input_ip}:{port}")
    except OSError as e:
        messagebox.showerror("Server Error", f"Gagal memulai server OSC: {e}\nPastikan port tidak digunakan.")
        status_label.config(text="Status: Server Failed", foreground="red")
    except Exception as e:
        messagebox.showerror("Server Error", f"Terjadi kesalahan tak terduga: {e}")
        status_label.config(text="Status: Server Failed", foreground="red")

def stop_osc_server_action(status_label):
    global current_osc_server
    if current_osc_server:
        try:
            current_osc_server.shutdown()
            current_osc_server.server_close()
            current_osc_server = None
            print("OSC server stopped.")
            status_label.config(text="Status: Server Stopped", foreground="orange")
            messagebox.showinfo("Server OSC", "Server OSC berhasil dihentikan.")
        except Exception as e:
            print(f"Error stopping OSC server: {e}")
            messagebox.showerror("Server Error", f"Gagal menghentikan server OSC: {e}")
            status_label.config(text="Status: Error Stopping", foreground="red")
    else:
        print("OSC server is not running.")
        status_label.config(text="Status: Not Running", foreground="gray")
        messagebox.showinfo("Server OSC", "Server OSC belum berjalan.")

def on_closing(root_window):
    global animation_active, metronome_thread, current_osc_server
    animation_active = False
    if metronome_thread and metronome_thread.is_alive():
        metronome_thread.join(timeout=0.1)
    if current_osc_server:
        try:
            current_osc_server.shutdown()
            current_osc_server.server_close()
            print("OSC server shut down.")
        except Exception as e:
            print(f"Error during OSC server shutdown: {e}")
    if pygame.mixer.get_init():
        pygame.mixer.quit()
    root_window.destroy()


# --- GUI Utama ---
def gui_main():
    global tempo_lights_canvas, tempo_light_ids, audio_guide_visual, audio_guide_dot_id
    root = tk.Tk()
    root.title("EEG → Emosi → Musik")
    root.geometry("850x800")
    root.configure(bg="#2c3e50")
    root.protocol("WM_DELETE_WINDOW", lambda: on_closing(root))
    init_pygame_mixer()
    emosi_var = tk.StringVar(value="NETRAL")
    tempo_var = tk.StringVar(value="75 BPM")
    ip_address_var = tk.StringVar(value="0.0.0.0")
    port_var = tk.StringVar(value="5000")
    osc_status_var = tk.StringVar(value="Status: Not Started")
    style = ttk.Style()
    style.configure("TLabel", background="#2c3e50")
    style.configure("TFrame", background="#34495e")
    style.configure("Header.TLabel", font=("Helvetica", 16, "bold"), foreground="white", background="#2c3e50")
    style.configure("Value.TLabel", font=("Helvetica", 24, "bold"), foreground="#00FFFF", background="#2c3e50")
    style.configure("Primary.TButton", font=("Helvetica", 10, "bold"), background="#007bff", foreground="black", borderwidth=0, relief="flat")
    style.map("Primary.TButton", background=[('active', '#0056b3'), ('pressed', '#004085')])
    style.configure("Danger.TButton", font=("Helvetica", 10, "bold"), background="#dc3545", foreground="black", borderwidth=0, relief="flat")
    style.map("Danger.TButton", background=[('active', '#c82333'), ('pressed', '#bd2130')])
    style.configure("Success.TButton", font=("Helvetica", 10, "bold"), background="#28a745", foreground="black", borderwidth=0, relief="flat")
    style.map("Success.TButton", background=[('active', '#218838'), ('pressed', '#1e7e34')])
    style.configure("Info.TButton", font=("Helvetica", 10, "bold"), background="#17a2b8", foreground="black", borderwidth=0, relief="flat")
    style.map("Info.TButton", background=[('active', '#138496'), ('pressed', '#117a8b')])
    style.configure("OscStatus.TLabel", font=("Helvetica", 8, "italic"), foreground="orange", background="#2c3e50")
    style.configure("TEntry", fieldbackground="#444444", foreground="black", insertbackground="white")
    style.configure("DisabledFrame.TFrame", background="#2c3e50")

    # --- KONFIGURASI GRID UTAMA ---
    root.grid_columnconfigure(0, weight=1)
    root.grid_columnconfigure(1, weight=1)
    root.grid_rowconfigure(0, weight=3)  # Berikan bobot lebih pada baris Russell's Model
    root.grid_rowconfigure(1, weight=1)  # Berikan bobot lebih kecil pada baris bawah

    # --- PANEL RUSSELL'S CIRCUMPLEX MODEL (Tengah Atas) ---
    russell_frame = ttk.LabelFrame(root, text="Russell's Circumplex Model", padding="10", style="TFrame")
    russell_frame.grid(row=0, column=0, columnspan=2, sticky="nsew", padx=10, pady=10)
    russell_frame.grid_columnconfigure(0, weight=1)
    russell_frame.grid_rowconfigure(0, weight=1)

    # KANVAS RUSSELL DENGAN TAMPILAN STATIS DAN DI TENGAH
    russell_canvas = tk.Canvas(russell_frame, width=400, height=400, bg="#212121", highlightthickness=1, highlightbackground="black")
    russell_canvas.pack(padx=10, pady=10)

    center_x, center_y = 200, 200

    # Garis sumbu dengan warna yang lebih kontras
    russell_canvas.create_line(center_x, 0, center_x, 400, fill="#424242", width=1, dash=(4, 4))
    russell_canvas.create_line(0, center_y, 400, center_y, fill="#424242", width=1, dash=(4, 4))

    # Label sumbu
    russell_canvas.create_text(center_x, 15, text="High Arousal", fill="white", font=("Helvetica", 10))
    russell_canvas.create_text(center_x, 385, text="Low Arousal", fill="white", font=("Helvetica", 10))
    russell_canvas.create_text(385, center_y, text="High Valence", fill="white", font=("Helvetica", 10))
    russell_canvas.create_text(15, center_y, text="Low Valence", fill="white", font=("Helvetica", 10))

    # Label kuadran dengan warna berbeda
    russell_canvas.create_text(center_x + 100, center_y - 100, text="Happy", fill="#8BC34A", font=("Helvetica", 10, "bold"))
    russell_canvas.create_text(center_x - 100, center_y - 100, text="Stressed", fill="#FF5722", font=("Helvetica", 10, "bold"))
    russell_canvas.create_text(center_x - 100, center_y + 100, text="Sad", fill="#2196F3", font=("Helvetica", 10, "bold"))
    russell_canvas.create_text(center_x + 100, center_y + 100, text="Calm", fill="#00BCD4", font=("Helvetica", 10, "bold"))

    russell_dot_id = russell_canvas.create_oval(center_x-5, center_y-5, center_x+5, center_y+5, fill="red")

    # --- PANEL BAWAH UTAMA (menggunakan pack untuk kontrol lebar) ---
    bottom_frame = ttk.Frame(root, style="TFrame")
    bottom_frame.grid(row=1, column=0, columnspan=2, sticky="nsew", padx=10, pady=10)

    # Menempatkan frame kiri dan kanan di dalam bottom_frame
    info_frame = ttk.Frame(bottom_frame, padding="10", style="TFrame")
    info_frame.pack(side="left", padx=5, pady=5, fill="both", expand=True)

    control_frame = ttk.Frame(bottom_frame, padding="10", style="TFrame")
    control_frame.pack(side="right", padx=5, pady=5, fill="both", expand=True)

    # SUB-PANEL: EMOSI DAN TEMPO (di dalam info_frame)
    ttk.Label(info_frame, text="Emosi Sekarang:", style="Header.TLabel").pack(pady=(5, 2), anchor="center")
    ttk.Label(info_frame, textvariable=emosi_var, style="Value.TLabel").pack(anchor="center")
    ttk.Label(info_frame, text="Tempo:", style="Header.TLabel").pack(pady=(10, 2), anchor="center")
    ttk.Label(info_frame, textvariable=tempo_var, style="Value.TLabel").pack(anchor="center")

    # SUB-PANEL: KONFIGURASI OSC SERVER (di dalam control_frame)
    osc_config_frame = ttk.LabelFrame(control_frame, text="OSC Server Configuration", padding="5", style="TFrame")
    osc_config_frame.pack(fill="x", pady=(0, 10))
    osc_config_frame.grid_columnconfigure(0, weight=1)
    osc_config_frame.grid_columnconfigure(1, weight=2)
    ttk.Label(osc_config_frame, text="IP Address:", foreground="white", background="#34495e").grid(row=0, column=0, padx=3, pady=2, sticky="w")
    ip_entry = ttk.Entry(osc_config_frame, textvariable=ip_address_var, width=15, style="TEntry")
    ip_entry.grid(row=0, column=1, padx=3, pady=2, sticky="ew")
    ttk.Label(osc_config_frame, text="Port:", foreground="white", background="#34495e").grid(row=1, column=0, padx=3, pady=2, sticky="w")
    port_entry = ttk.Entry(osc_config_frame, textvariable=port_var, width=15, style="TEntry")
    port_entry.grid(row=1, column=1, padx=3, pady=2, sticky="ew")
    osc_buttons_frame = ttk.Frame(osc_config_frame, style="TFrame")
    osc_buttons_frame.grid(row=2, column=0, columnspan=2, pady=(5,0), sticky="ew")
    osc_buttons_frame.grid_columnconfigure(0, weight=1)
    osc_buttons_frame.grid_columnconfigure(1, weight=1)
    start_server_button = ttk.Button(osc_buttons_frame, text="Start Server", style="Primary.TButton",
                                     command=lambda: start_osc_server_action(ip_address_var, port_var, osc_status_label))
    start_server_button.grid(row=0, column=0, padx=2, pady=3, sticky="ew")
    stop_server_button = ttk.Button(osc_buttons_frame, text="Stop Server", style="Danger.TButton",
                                    command=lambda: stop_osc_server_action(osc_status_var))
    stop_server_button.grid(row=0, column=1, padx=2, pady=3, sticky="ew")
    osc_status_label = ttk.Label(osc_config_frame, textvariable=osc_status_var, style="OscStatus.TLabel")
    osc_status_label.grid(row=3, column=0, columnspan=2, pady=(5,0), sticky="ew")

    # SUB-PANEL: METRONOME & AUDIO GUIDE (di dalam control_frame)
    metronome_frame = ttk.LabelFrame(control_frame, text="Metronome & Audio Guide", padding="5", style="TFrame")
    metronome_frame.pack(fill="x", pady=(10, 0))
    metronome_frame.grid_columnconfigure(0, weight=1)
    metronome_frame.grid_columnconfigure(1, weight=1)

    # METRONOME VISUAL
    metronome_visual_frame = ttk.Frame(metronome_frame, style="TFrame")
    metronome_visual_frame.grid(row=0, column=0, padx=5, pady=5, sticky="n")
    ttk.Label(metronome_visual_frame, text="Metronom Visual:", style="Header.TLabel").pack(pady=(5, 5))
    tempo_lights_canvas = tk.Canvas(metronome_visual_frame, width=180, height=40, bg="#34495e", highlightthickness=0)
    tempo_lights_canvas.pack(pady=(0, 5))
    light_size = 25
    light_spacing = 10
    start_x = (180 - (4 * light_size + 3 * light_spacing)) / 2
    start_y = (40 - light_size) / 2
    for i in range(4):
        x1 = start_x + i * (light_size + light_spacing)
        y1 = start_y
        x2 = x1 + light_size
        y2 = y1 + light_size
        light_id = tempo_lights_canvas.create_oval(x1, y1, x2, y2, fill=OFF_COLOR, outline=OUTLINE_COLOR_OFF, width=2)
        tempo_light_ids.append(light_id)
    metronome_control_frame = ttk.Frame(metronome_visual_frame, style="TFrame")
    metronome_control_frame.pack(pady=(0, 5))
    start_button = ttk.Button(metronome_control_frame, text="Start", style="Primary.TButton")
    pause_button = ttk.Button(metronome_control_frame, text="Pause", style="Info.TButton", state=tk.DISABLED)
    stop_button = ttk.Button(metronome_control_frame, text="Stop", style="Danger.TButton", state=tk.DISABLED)
    start_button.config(command=lambda: start_metronome(start_button, pause_button, stop_button))
    pause_button.config(command=lambda: pause_resume_metronome(start_button, pause_button, stop_button))
    stop_button.config(command=lambda: stop_metronome(start_button, pause_button, stop_button))
    start_button.grid(row=0, column=0, padx=2, sticky="ew")
    pause_button.grid(row=0, column=1, padx=2, sticky="ew")
    stop_button.grid(row=0, column=2, padx=2, sticky="ew")

    # Tombol baru untuk kontrol audio Metronom (L Channel)
    metronome_audio_button = ttk.Button(metronome_visual_frame, text="Metronom L OFF", style="Danger.TButton",
                                        command=lambda: toggle_metronome_audio(metronome_audio_button))
    metronome_audio_button.pack(pady=(5, 0))


    # AUDIO GUIDE VISUAL
    audio_guide_frame = ttk.Frame(metronome_frame, style="TFrame")
    audio_guide_frame.grid(row=0, column=1, padx=5, pady=5, sticky="n")
    audio_guide_frame.grid_columnconfigure(0, weight=1)
    ttk.Label(audio_guide_frame, text="(Audio Guide Visual)", style="Header.TLabel").pack(pady=(5, 5))
    audio_guide_visual = tk.Canvas(audio_guide_frame, width=50, height=50, bg="#34495e", highlightthickness=0)
    audio_guide_visual.pack(pady=(0, 8))
    dot_size = 25
    audio_guide_dot_id = audio_guide_visual.create_oval(12.5, 12.5, 37.5, 37.5, fill=OFF_COLOR, outline=OUTLINE_COLOR_OFF, width=2)

    # Tombol baru untuk kontrol audio Piano (R Channel)
    piano_audio_button = ttk.Button(audio_guide_frame, text="Piano R OFF", style="Danger.TButton",
                                    command=lambda: toggle_piano_audio(piano_audio_button))
    piano_audio_button.pack(pady=(0, 5))


    # --- MULAI SEMUA THREAD UNTUK PEMBARUAN GUI ---
    threading.Thread(target=update_gui, args=(emosi_var, tempo_var), daemon=True).start()
    threading.Thread(target=update_russell_gui_main, args=(russell_canvas, russell_dot_id, root), daemon=True).start()

    root.mainloop()

if __name__ == "__main__":
    gui_main()