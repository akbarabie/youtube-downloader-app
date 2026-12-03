import os
import re
import glob
import html
import shutil
import subprocess
import tempfile
import streamlit as st
import yt_dlp

try:
    from yt_dlp.networking.impersonate import ImpersonateTarget
except ImportError:
    ImpersonateTarget = None


# =========================================================
# PAGE CONFIG
# =========================================================
st.set_page_config(
    page_title="YouTube Downloader",
    page_icon="🎬",
    layout="wide",
)


# =========================================================
# CUSTOM STYLE
# =========================================================
st.markdown(
    """
    <style>
    .block-container { max-width: 1100px; padding-top: 2rem; padding-bottom: 3rem; }
    .app-title { font-size: 2.35rem; font-weight: 800; text-align: center; letter-spacing: -1px; }
    .app-subtitle { color: #a5a7b0; text-align: center; margin-bottom: 1.6rem; }
    .download-panel {
        border: 1px solid rgba(130, 140, 160, .25);
        background: linear-gradient(135deg, rgba(38,43,56,.95), rgba(24,28,38,.95));
        border-radius: 16px; padding: 18px 20px; margin: 10px 0 14px 0;
    }
    .download-panel-title { font-weight: 700; font-size: 1.05rem; margin-bottom: 8px; }
    .live-dot {
        display: inline-block; width: 9px; height: 9px; background: #20d69a;
        border-radius: 50%; margin-right: 8px;
        box-shadow: 0 0 0 0 rgba(32,214,154,.7); animation: pulse 1.5s infinite;
    }
    @keyframes pulse {
        0% { box-shadow: 0 0 0 0 rgba(32,214,154,.65); }
        70% { box-shadow: 0 0 0 9px rgba(32,214,154,0); }
        100% { box-shadow: 0 0 0 0 rgba(32,214,154,0); }
    }
    .loading-dots span { display: inline-block; animation: blink 1.2s infinite; font-weight: 900; }
    .loading-dots span:nth-child(2) { animation-delay: .2s; }
    .loading-dots span:nth-child(3) { animation-delay: .4s; }
    @keyframes blink {
        0%, 20% { opacity: .15; transform: translateY(0); }
        50% { opacity: 1; transform: translateY(-2px); }
        100% { opacity: .15; transform: translateY(0); }
    }
    .small-muted { color: #a5a7b0; font-size: .9rem; }
    </style>
    """,
    unsafe_allow_html=True,
)


# =========================================================
# SESSION STATE
# =========================================================
for key, default in {
    "video_info": None,
    "downloaded_files": [],
    "download_errors": [],
    "custom_proxy": "",
    "cookie_file_path": None,
}.items():
    if key not in st.session_state:
        st.session_state[key] = default


# =========================================================
# HELPERS & YT-DLP ANTI-403 CONFIGURATION
# =========================================================
def get_secret(key: str, default: str = "") -> str:
    """Membaca st.secrets dengan aman tanpa error saat dijalankan di localhost."""
    try:
        return str(st.secrets.get(key, default)).strip()
    except Exception:
        return default


def resolve_proxy() -> str:
    manual_proxy = st.session_state.get("custom_proxy", "").strip()
    if manual_proxy:
        return manual_proxy
    return get_secret("RESIDENTIAL_PROXY_URL", "")


def build_ydl_opts(
    extra_opts: dict | None = None,
    player_clients: list[str] | None = None,
) -> dict:
    clients = player_clients or ["mweb", "tv", "web"]
    options = {
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "socket_timeout": 30,
        "retries": 4,
        "fragment_retries": 4,
        "extractor_args": {
            "youtube": {
                "player_client": clients,
            }
        },
        "http_headers": {
            "Accept-Language": "id-ID,id;q=0.9,en-US;q=0.8,en;q=0.7",
        },
    }

    if ImpersonateTarget is not None:
        options["impersonate"] = ImpersonateTarget("chrome")

    proxy_url = resolve_proxy()
    if proxy_url:
        options["proxy"] = proxy_url

    cookie_path = st.session_state.get("cookie_file_path")
    if cookie_path and os.path.isfile(cookie_path):
        options["cookiefile"] = cookie_path

    if extra_opts:
        options.update(extra_opts)

    return options


def run_ydl_with_fallback(action_fn, base_extra_opts: dict | None = None):
    """Mencoba primary client chain, lalu fallback otomatis jika terkena HTTP 403."""
    client_chains = [
        ["mweb", "tv", "web"],
        ["tv_embedded", "android_vr", "web_safari"],
    ]
    last_error = None

    for idx, clients in enumerate(client_chains):
        opts = build_ydl_opts(extra_opts=base_extra_opts, player_clients=clients)
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                return action_fn(ydl)
        except Exception as exc:
            last_error = exc
            err_str = str(exc).lower()
            is_403_or_bot = any(
                token in err_str
                for token in ("403", "forbidden", "sign in", "bot", "unavailable")
            )
            if is_403_or_bot and idx < len(client_chains) - 1:
                continue
            raise

    raise last_error


def validate_youtube_url(url: str) -> bool:
    if not url:
        return False
    pattern = r"^(https?://)?(www\.)?(youtube\.com|youtu\.be|m\.youtube\.com|music\.youtube\.com)/"
    return bool(re.match(pattern, url.strip(), re.IGNORECASE))


def time_to_seconds(value: str) -> int:
    parts = value.strip().split(":")
    if len(parts) not in (2, 3):
        raise ValueError("Gunakan format MM:SS atau HH:MM:SS.")
    try:
        numbers = [int(part) for part in parts]
    except ValueError:
        raise ValueError("Waktu hanya boleh berisi angka.")

    if len(numbers) == 2:
        minutes, seconds = numbers
        if minutes < 0 or not 0 <= seconds < 60:
            raise ValueError("Format MM:SS tidak valid.")
        return minutes * 60 + seconds

    hours, minutes, seconds = numbers
    if hours < 0 or not 0 <= minutes < 60 or not 0 <= seconds < 60:
        raise ValueError("Format HH:MM:SS tidak valid.")
    return hours * 3600 + minutes * 60 + seconds


def format_duration(seconds) -> str:
    seconds = int(seconds or 0)
    hours = seconds // 3600
    minutes = (seconds % 3600) // 60
    secs = seconds % 60
    return f"{hours:02}:{minutes:02}:{secs:02}"


def human_bytes(value) -> str:
    if value is None:
        return "Menghitung..."
    value = float(value)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.1f} {unit}"
        value /= 1024


def get_video_info(url: str):
    return run_ydl_with_fallback(
        lambda ydl: ydl.extract_info(url, download=False)
    )


def show_status(placeholder, title: str, message: str, live: bool = True):
    indicator = (
        '<span class="live-dot"></span><span class="loading-dots">'
        '<span>.</span><span>.</span><span>.</span></span>'
        if live else "✅ "
    )
    placeholder.markdown(
        f"""
        <div class="download-panel">
            <div class="download-panel-title">{indicator}{html.escape(title)}</div>
            <div class="small-muted">{html.escape(message)}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def find_output_file(folder: str, prefix: str):
    files = glob.glob(os.path.join(folder, prefix + ".*"))
    files = [
        item for item in files
        if os.path.isfile(item) and not item.endswith((".part", ".ytdl", ".temp"))
    ]
    if not files:
        return None
    files.sort(key=lambda item: os.path.splitext(item)[1].lower() != ".mp4")
    return files[0]


# =========================================================
# DOWNLOAD PROGRESS CALLBACK
# =========================================================
def make_progress_hook(progress_bar, status_placeholder):
    def progress_hook(data):
        if data.get("status") != "downloading":
            return

        downloaded = data.get("downloaded_bytes", 0)
        total = data.get("total_bytes") or data.get("total_bytes_estimate")
        speed = data.get("speed")
        eta = data.get("eta")
        percent = downloaded / total if total else None

        if percent is not None:
            progress_bar.progress(max(0.0, min(float(percent), 1.0)))
            percent_text = f"{percent * 100:.1f}%"
        else:
            percent_text = "Sedang mengunduh"

        speed_text = f"{human_bytes(speed)}/s" if speed else "Menghitung..."
        eta_text = f"{int(eta)} detik" if eta is not None else "Menghitung..."
        total_text = human_bytes(total) if total else "Belum diketahui"

        show_status(
            status_placeholder,
            "Sedang mengunduh video",
            f"{percent_text} • {human_bytes(downloaded)} dari {total_text} • "
            f"Kecepatan: {speed_text} • Perkiraan sisa: {eta_text}",
        )
    return progress_hook


# =========================================================
# DOWNLOAD FULL VIDEO
# =========================================================
def download_full_video(url, quality, output_folder, filename):
    progress_bar = st.progress(0)
    status_placeholder = st.empty()
    show_status(status_placeholder, "Menyiapkan download", "Menghubungi YouTube dan memilih format video.")

    format_selector = (
        f"bestvideo[height<={quality}][ext=mp4]+bestaudio[ext=m4a]/"
        f"bestvideo[height<={quality}]+bestaudio/"
        f"best[height<={quality}]/best"
    )
    extra_opts = {
        "format": format_selector,
        "outtmpl": os.path.join(output_folder, filename + ".%(ext)s"),
        "merge_output_format": "mp4",
        "progress_hooks": [make_progress_hook(progress_bar, status_placeholder)],
    }

    run_ydl_with_fallback(
        lambda ydl: ydl.download([url]),
        base_extra_opts=extra_opts,
    )

    result = find_output_file(output_folder, filename)
    if not result:
        raise FileNotFoundError("File hasil download tidak ditemukan.")

    progress_bar.progress(1.0)
    show_status(status_placeholder, "Download berhasil", f"File siap: {os.path.basename(result)}", live=False)
    return result


# =========================================================
# DOWNLOAD SOURCE VIDEO ONCE FOR CUSTOM CLIPS
# =========================================================
def download_source_video(url, quality, output_folder):
    existing = find_output_file(output_folder, "temporary_source")
    if existing:
        return existing

    progress_bar = st.progress(0)
    status_placeholder = st.empty()
    show_status(
        status_placeholder,
        "Mengunduh video sumber",
        "Video lengkap diunduh terlebih dahulu sebelum dipotong secara lokal.",
    )

    format_selector = (
        f"bestvideo[height<={quality}][ext=mp4]+bestaudio[ext=m4a]/"
        f"bestvideo[height<={quality}]+bestaudio/"
        f"best[height<={quality}]/best"
    )
    extra_opts = {
        "format": format_selector,
        "outtmpl": os.path.join(output_folder, "temporary_source.%(ext)s"),
        "merge_output_format": "mp4",
        "progress_hooks": [make_progress_hook(progress_bar, status_placeholder)],
    }

    run_ydl_with_fallback(
        lambda ydl: ydl.download([url]),
        base_extra_opts=extra_opts,
    )

    source = find_output_file(output_folder, "temporary_source")
    if not source:
        raise FileNotFoundError("Video sumber tidak ditemukan setelah download.")
    return source


# =========================================================
# CUT LOCAL VIDEO USING FFMPEG
# =========================================================
def cut_local_video(source_file, start, end, output_file):
    ffmpeg_path = shutil.which("ffmpeg")
    if not ffmpeg_path:
        raise RuntimeError(
            "FFmpeg tidak ditemukan di server. Pastikan packages.txt berisi ffmpeg "
            "dan lakukan redeploy aplikasi."
        )

    duration = end - start
    if duration <= 0:
        raise ValueError("Waktu akhir harus lebih besar dari waktu awal.")

    progress_bar = st.progress(0)
    status_placeholder = st.empty()
    show_status(
        status_placeholder,
        "Memotong video secara lokal",
        f"Memproses {format_duration(start)} sampai {format_duration(end)} menggunakan FFmpeg.",
    )

    command = [
        ffmpeg_path,
        "-hide_banner", "-loglevel", "error", "-y",
        "-ss", str(start),
        "-i", source_file,
        "-t", str(duration),
        "-map", "0:v:0",
        "-map", "0:a:0?",
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-crf", "20",
        "-c:a", "aac",
        "-b:a", "192k",
        "-movflags", "+faststart",
        "-progress", "pipe:1",
        "-nostats",
        output_file,
    ]

    process = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )

    diagnostic_lines = []
    try:
        for line in process.stdout:
            line = line.strip()
            if line:
                diagnostic_lines.append(line)
                diagnostic_lines = diagnostic_lines[-80:]

            if line.startswith("out_time_us="):
                try:
                    microseconds = int(line.split("=", 1)[1])
                    elapsed = microseconds / 1_000_000
                    percent = min(elapsed / duration, 0.99)
                    progress_bar.progress(max(0.0, min(percent, 1.0)))
                    show_status(
                        status_placeholder,
                        "Memproses video",
                        f"Durasi diproses: {format_duration(elapsed)} / {format_duration(duration)}",
                    )
                except (ValueError, ZeroDivisionError):
                    pass

        return_code = process.wait(timeout=3600)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
        raise TimeoutError("Proses pemotongan melebihi batas waktu 60 menit.")
    finally:
        if process.stdout:
            process.stdout.close()

    if return_code != 0:
        details = "\n".join(diagnostic_lines[-35:])
        raise RuntimeError(f"FFmpeg gagal memotong video (exit code {return_code}).\n{details}")

    if not os.path.isfile(output_file) or os.path.getsize(output_file) == 0:
        raise RuntimeError("FFmpeg tidak menghasilkan file potongan yang valid.")

    progress_bar.progress(1.0)
    show_status(status_placeholder, "Clip berhasil dibuat", f"File siap: {os.path.basename(output_file)}", live=False)
    return output_file


# =========================================================
# MAIN DOWNLOAD FUNCTION
# =========================================================
def download_video(url, quality, output_folder, filename, start=None, end=None):
    if start is None or end is None:
        return download_full_video(url, quality, output_folder, filename)

    source_file = download_source_video(url, quality, output_folder)
    output_file = os.path.join(output_folder, filename + ".mp4")
    return cut_local_video(source_file, start, end, output_file)


# =========================================================
# HEADER
# =========================================================
st.markdown('<div class="app-title">🎬 YouTube Downloader</div>', unsafe_allow_html=True)
st.markdown('<div class="app-subtitle">Download video pilihanmu dalam kualitas HD</div>', unsafe_allow_html=True)
st.divider()


# =========================================================
# URL INPUT + VIDEO LOOKUP
# =========================================================
st.subheader("🔗 Link Video YouTube")
url = st.text_input("Masukkan URL video", placeholder="https://www.youtube.com/watch?v=...")

with st.expander("🛡️ Pengaturan Koneksi / Anti-403 (Opsional)", expanded=False):
    st.caption(
        "Jika server cloud terkena blokir IP (HTTP 403), masukkan URL Residential Proxy "
        "atau atur RESIDENTIAL_PROXY_URL pada Streamlit Secrets."
    )
    proxy_input = st.text_input(
        "Residential Proxy URL (opsional)",
        value=st.session_state.custom_proxy,
        placeholder="http://user:pass@host:port atau socks5://user:pass@host:port",
        type="password",
    )
    st.session_state.custom_proxy = proxy_input

    uploaded_cookies = st.file_uploader(
        "Upload cookies.txt (format Netscape, opsional)",
        type=["txt"],
    )
    if uploaded_cookies is not None:
        cookie_tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".txt")
        cookie_tmp.write(uploaded_cookies.getvalue())
        cookie_tmp.close()
        st.session_state.cookie_file_path = cookie_tmp.name
        st.caption("✅ File cookies.txt aktif untuk sesi ini.")

if st.button("🔍 Periksa Video", use_container_width=True):
    if not validate_youtube_url(url):
        st.error("URL tidak terlihat seperti link YouTube yang valid.")
        st.session_state.video_info = None
    else:
        try:
            with st.spinner("Mengambil informasi video..."):
                info = get_video_info(url.strip())
            st.session_state.video_info = info
            st.session_state.downloaded_files = []
            st.session_state.download_errors = []
            st.success("Informasi video berhasil ditemukan.")
        except Exception as exc:
            st.session_state.video_info = None
            st.error(f"Gagal mengambil informasi video: {exc}")


# =========================================================
# VIDEO INFO + SETTINGS
# =========================================================
info = st.session_state.video_info

if info:
    st.divider()
    st.subheader("📹 Informasi Video")
    col_image, col_info = st.columns([1, 2])

    with col_image:
        if info.get("thumbnail"):
            st.image(info["thumbnail"], use_container_width=True)

    with col_info:
        st.markdown(f"### {info.get('title', 'Video YouTube')}")
        st.write(f"**Channel:** {info.get('channel') or info.get('uploader') or 'Tidak diketahui'}")
        st.write(f"**Durasi:** {format_duration(info.get('duration'))}")

    st.divider()
    st.subheader("⚙️ Pengaturan Download")

    download_type = st.radio(
        "Pilih jenis download",
        ["Full Video", "Custom Duration"],
        horizontal=True,
    )
    quality = st.radio(
        "Pilih kualitas video",
        [720, 1080],
        format_func=lambda value: "720p HD" if value == 720 else "1080p Full HD",
        horizontal=True,
    )

    clip_ranges = []
    if download_type == "Custom Duration":
        st.subheader("✂️ Atur Potongan Video")
        st.caption("Gunakan format HH:MM:SS atau MM:SS. Maksimal 10 potongan.")
        clip_count = st.number_input(
            "Jumlah potongan video", min_value=1, max_value=10, value=1, step=1
        )

        for index in range(int(clip_count)):
            st.markdown(f"**Clip {index + 1}**")
            start_col, end_col = st.columns(2)
            with start_col:
                start_text = st.text_input(
                    "Start (HH:MM:SS)", value="00:00:00", key=f"clip_start_{index}"
                )
            with end_col:
                end_text = st.text_input(
                    "End (HH:MM:SS)", value="00:01:00", key=f"clip_end_{index}"
                )
            clip_ranges.append((start_text, end_text))

    st.divider()

    if st.button("⬇️ DOWNLOAD VIDEO", type="primary", use_container_width=True):
        output_folder = tempfile.mkdtemp(prefix="youtube_downloader_")
        st.session_state.downloaded_files = []
        st.session_state.download_errors = []
        parsed_ranges = []
        validation_ok = True

        if download_type == "Custom Duration":
            video_duration = info.get("duration") or 0
            try:
                for start_text, end_text in clip_ranges:
                    start_seconds = time_to_seconds(start_text)
                    end_seconds = time_to_seconds(end_text)
                    if end_seconds <= start_seconds:
                        raise ValueError("Waktu selesai harus lebih besar dari waktu mulai.")
                    if video_duration and end_seconds > video_duration:
                        raise ValueError(
                            f"Rentang {start_text}–{end_text} melebihi durasi video."
                        )
                    parsed_ranges.append((start_seconds, end_seconds))
            except Exception as exc:
                validation_ok = False
                st.error(f"Input durasi tidak valid: {exc}")

        if validation_ok:
            total_jobs = 1 if download_type == "Full Video" else len(parsed_ranges)

            for job_index in range(total_jobs):
                if download_type == "Full Video":
                    clip_start = clip_end = None
                    filename = "full_video"
                    label = "Full Video"
                else:
                    clip_start, clip_end = parsed_ranges[job_index]
                    filename = f"clip_{job_index + 1:02d}"
                    label = f"Clip {job_index + 1}"

                st.markdown(f"### 🎞️ Downloading {label}")
                try:
                    result_path = download_video(
                        url=url.strip(),
                        quality=quality,
                        output_folder=output_folder,
                        filename=filename,
                        start=clip_start,
                        end=clip_end,
                    )
                    st.session_state.downloaded_files.append(result_path)
                    st.success(f"✅ {label} berhasil dibuat!")
                except Exception as exc:
                    error_message = f"{label}: {str(exc)}"
                    st.session_state.download_errors.append(error_message)
                    st.error(f"❌ {label} gagal diunduh: {exc}")

            for temporary_file in glob.glob(os.path.join(output_folder, "temporary_source.*")):
                try:
                    os.remove(temporary_file)
                except OSError:
                    pass

            if st.session_state.downloaded_files and not st.session_state.download_errors:
                st.success("🎉 Semua download berhasil!")
                st.toast("Download berhasil!", icon="✅")
                st.balloons()
            elif st.session_state.downloaded_files and st.session_state.download_errors:
                st.warning(
                    f"{len(st.session_state.downloaded_files)} file berhasil, "
                    f"{len(st.session_state.download_errors)} file gagal."
                )
            elif st.session_state.download_errors:
                st.error("Semua proses download gagal. Periksa pesan error di atas.")


# =========================================================
# DOWNLOAD RESULTS
# =========================================================
if st.session_state.downloaded_files:
    st.divider()
    st.subheader("📥 Hasil Download")

    for index, file_path in enumerate(st.session_state.downloaded_files, start=1):
        if not os.path.isfile(file_path):
            st.warning(
                f"File {os.path.basename(file_path)} tidak lagi tersedia. Silakan download ulang."
            )
            continue

        filename = os.path.basename(file_path)
        file_size = human_bytes(os.path.getsize(file_path))
        st.markdown(f"**{index}. {filename}** · {file_size}")

        with open(file_path, "rb") as video_file:
            video_bytes = video_file.read()

        st.video(video_bytes)
        st.download_button(
            label=f"⬇️ Simpan {filename}",
            data=video_bytes,
            file_name=filename,
            mime="video/mp4",
            key=f"save_video_{index}",
            use_container_width=True,
        )


# =========================================================
# DOWNLOAD ERROR SUMMARY
# =========================================================
if st.session_state.download_errors:
    st.divider()
    st.subheader("⚠️ Ringkasan Download yang Gagal")
    for message in st.session_state.download_errors:
        st.error(message)


# =========================================================
# FOOTER
# =========================================================
st.divider()
st.markdown(
    """
    <div style="text-align:center;color:#888;font-size:.9rem;">
        YouTube Downloader . mas-porto.my.id<br>Use responsibly and respect copyright.
    </div>
    """,
    unsafe_allow_html=True,
)