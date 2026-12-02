import os
import glob
import tempfile
import re
import html
import streamlit as st
import yt_dlp


# =========================================================
# PAGE CONFIG
# =========================================================
st.set_page_config(
    page_title="YouTube Downloader",
    page_icon="🎬",
    layout="wide",
)

# =========================================================
# CUSTOM STYLE + DOWNLOAD ANIMATION
# =========================================================
st.markdown("""
<style>
.block-container {
    max-width: 1100px;
    padding-top: 2rem;
    padding-bottom: 3rem;
}
.app-title {
    font-size: 2.35rem;
    font-weight: 800;
    text-align: center;
    letter-spacing: -1px;
}
.app-subtitle {
    color: #a5a7b0;
    text-align: center;
    margin-bottom: 1.6rem;
}
.download-panel {
    border: 1px solid rgba(130, 140, 160, .25);
    background: linear-gradient(135deg, rgba(38,43,56,.95), rgba(24,28,38,.95));
    border-radius: 16px;
    padding: 18px 20px;
    margin: 10px 0 14px 0;
}
.download-panel-title {
    font-weight: 700;
    font-size: 1.05rem;
    margin-bottom: 8px;
}
.live-dot {
    display: inline-block;
    width: 9px;
    height: 9px;
    background: #20d69a;
    border-radius: 50%;
    margin-right: 8px;
    box-shadow: 0 0 0 0 rgba(32,214,154,.7);
    animation: pulse 1.5s infinite;
}
@keyframes pulse {
    0% { box-shadow: 0 0 0 0 rgba(32,214,154,.65); }
    70% { box-shadow: 0 0 0 9px rgba(32,214,154,0); }
    100% { box-shadow: 0 0 0 0 rgba(32,214,154,0); }
}
.loading-dots span {
    display: inline-block;
    animation: blink 1.2s infinite;
    font-weight: 900;
}
.loading-dots span:nth-child(2) { animation-delay: .2s; }
.loading-dots span:nth-child(3) { animation-delay: .4s; }
@keyframes blink {
    0%, 20% { opacity: .15; transform: translateY(0); }
    50% { opacity: 1; transform: translateY(-2px); }
    100% { opacity: .15; transform: translateY(0); }
}
.success-banner {
    border: 1px solid rgba(32,214,154,.5);
    background: rgba(32,214,154,.10);
    border-radius: 12px;
    padding: 14px 16px;
    color: #a8f5d9;
    margin: 12px 0;
}
.error-banner {
    border: 1px solid rgba(255,85,100,.5);
    background: rgba(255,85,100,.10);
    border-radius: 12px;
    padding: 14px 16px;
    color: #ffb6bd;
    margin: 12px 0;
}
.small-muted {
    color: #a5a7b0;
    font-size: .9rem;
}
</style>
""", unsafe_allow_html=True)


# =========================================================
# SESSION STATE
# =========================================================
for key, default in {
    "video_info": None,
    "downloaded_files": [],
    "download_errors": [],
}.items():
    if key not in st.session_state:
        st.session_state[key] = default


# =========================================================
# HELPERS
# =========================================================
def validate_youtube_url(url):
    pattern = r"^(https?://)?(www\.)?(youtube\.com|youtu\.be)/"
    return bool(re.match(pattern, url.strip(), re.IGNORECASE))


def time_to_seconds(value):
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
            raise ValueError("Format menit/detik tidak valid.")
        return minutes * 60 + seconds

    hours, minutes, seconds = numbers
    if hours < 0 or not 0 <= minutes < 60 or not 0 <= seconds < 60:
        raise ValueError("Format jam/menit/detik tidak valid.")
    return hours * 3600 + minutes * 60 + seconds


def format_duration(seconds):
    seconds = int(seconds or 0)
    hours = seconds // 3600
    minutes = (seconds % 3600) // 60
    secs = seconds % 60
    return f"{hours:02}:{minutes:02}:{secs:02}"


def human_bytes(value):
    if value is None:
        return "Menghitung..."
    value = float(value)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.1f} {unit}"
        value /= 1024


def get_video_info(url):
    options = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "socket_timeout": 20,
    }
    with yt_dlp.YoutubeDL(options) as ydl:
        return ydl.extract_info(url, download=False)


# =========================================================
# DOWNLOAD WITH LIVE STATUS
# =========================================================
def download_video(url, quality, output_folder, filename, start=None, end=None):
    # These Streamlit elements are updated by yt-dlp's progress callback.
    progress_bar = st.progress(0)
    status_card = st.empty()
    details = st.empty()

    def show_status(title, message, percent=None, live=True):
        safe_title = html.escape(title)
        safe_message = html.escape(message)
        dot = '<span class="live-dot"></span>' if live else "✓"
        dots = (
            '<span class="loading-dots"><span>.</span><span>.</span><span>.</span></span>'
            if live else ""
        )
        status_card.markdown(
            f"""
            <div class="download-panel">
                <div class="download-panel-title">{dot}{safe_title}{dots}</div>
                <div class="small-muted">{safe_message}</div>
            </div>
            """,
            unsafe_allow_html=True,
        )
        if percent is not None:
            progress_bar.progress(max(0.0, min(float(percent), 1.0)))

    def progress_hook(data):
        state = data.get("status")

        if state == "downloading":
            downloaded = data.get("downloaded_bytes", 0)
            total = data.get("total_bytes") or data.get("total_bytes_estimate")
            speed = data.get("speed")
            eta = data.get("eta")

            percent = downloaded / total if total else None
            if percent is not None:
                progress_bar.progress(max(0.0, min(percent, 1.0)))

            percent_text = f"{percent * 100:.1f}%" if percent is not None else "Sedang mengunduh"
            speed_text = f"{human_bytes(speed)}/s" if speed else "Menghitung..."
            eta_text = f"{int(eta)} detik" if eta is not None else "Menghitung..."
            total_text = human_bytes(total) if total else "Belum diketahui"

            show_status(
                "Sedang mengunduh video",
                f"{percent_text} • {human_bytes(downloaded)} dari {total_text} • "
                f"Kecepatan: {speed_text} • Perkiraan sisa: {eta_text}",
                percent=percent,
            )

        elif state == "finished":
            progress_bar.progress(1.0)
            show_status(
                "Download selesai, sedang memproses file",
                "FFmpeg sedang menggabungkan atau menyiapkan video. Mohon tunggu.",
                percent=1.0,
            )

        elif state == "error":
            show_status(
                "Terjadi masalah saat mengunduh",
                "yt-dlp melaporkan kesalahan ketika mengambil data video.",
                live=False,
            )

    def postprocessor_hook(data):
        status = data.get("status")
        if status == "started":
            show_status(
                "Memproses video",
                "Menggabungkan audio dan video atau memotong bagian yang dipilih.",
                percent=1.0,
            )
        elif status == "finished":
            show_status(
                "Pemrosesan selesai",
                "Sedang memeriksa file hasil download.",
                percent=1.0,
                live=False,
            )

    video_format = (
        f"bestvideo[height<={quality}]+bestaudio/"
        f"best[height<={quality}]"
    )

    options = {
        "format": video_format,
        "outtmpl": os.path.join(output_folder, filename + ".%(ext)s"),
        "merge_output_format": "mp4",
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "progress_hooks": [progress_hook],
        "postprocessor_hooks": [postprocessor_hook],
        "retries": 3,
        "fragment_retries": 3,
        "socket_timeout": 30,
    }

    if start is not None and end is not None:
        options["download_ranges"] = lambda info, ydl: [{
            "start_time": start,
            "end_time": end,
        }]
        options["force_keyframes_at_cuts"] = True

    show_status(
        "Menyiapkan download",
        "Menghubungi YouTube dan memilih format video terbaik yang tersedia.",
    )

    with yt_dlp.YoutubeDL(options) as ydl:
        ydl.download([url])

    matches = glob.glob(os.path.join(output_folder, filename + ".*"))
    matches = [
        path for path in matches
        if os.path.isfile(path)
        and not path.endswith((".part", ".ytdl", ".temp"))
    ]

    if not matches:
        raise FileNotFoundError("File hasil download tidak ditemukan.")

    # Prefer MP4 if yt-dlp produced it.
    matches.sort(key=lambda path: os.path.splitext(path)[1].lower() != ".mp4")
    result = matches[0]

    progress_bar.progress(1.0)
    show_status(
        "Berhasil!",
        f"File siap diunduh: {os.path.basename(result)}",
        percent=1.0,
        live=False,
    )
    return result


# =========================================================
# HEADER
# =========================================================
st.markdown('<div class="app-title">🎬 YouTube Downloader</div>', unsafe_allow_html=True)
st.markdown(
    '<div class="app-subtitle">Download video pilihanmu dalam kualitas HD</div>',
    unsafe_allow_html=True,
)
st.divider()


# =========================================================
# URL INPUT + VIDEO LOOKUP
# =========================================================
st.subheader("🔗 Link Video YouTube")
url = st.text_input(
    "Masukkan URL video",
    placeholder="https://www.youtube.com/watch?v=...",
)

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
        "Pilih kualitas",
        [720, 1080],
        format_func=lambda value: "720p HD" if value == 720 else "1080p Full HD",
        horizontal=True,
    )

    duration_ranges = []
    if download_type == "Custom Duration":
        st.subheader("✂️ Atur Potongan Video")
        st.caption("Format waktu: HH:MM:SS atau MM:SS. Maksimal 10 potongan.")

        count = st.number_input(
            "Jumlah potongan",
            min_value=1,
            max_value=10,
            value=1,
            step=1,
        )

        for index in range(int(count)):
            st.markdown(f"**Clip {index + 1}**")
            start_col, end_col = st.columns(2)
            with start_col:
                start_text = st.text_input(
                    "Waktu mulai",
                    value="00:00:00",
                    key=f"clip_start_{index}",
                )
            with end_col:
                end_text = st.text_input(
                    "Waktu selesai",
                    value="00:01:00",
                    key=f"clip_end_{index}",
                )
            duration_ranges.append((start_text, end_text))

    st.divider()

    if st.button("⬇️ MULAI DOWNLOAD", type="primary", use_container_width=True):
        parsed_ranges = []
        output_folder = tempfile.mkdtemp(prefix="yt_downloader_")
        st.session_state.downloaded_files = []
        st.session_state.download_errors = []

        try:
            if download_type == "Custom Duration":
                video_duration = info.get("duration") or 0

                for start_text, end_text in duration_ranges:
                    start_seconds = time_to_seconds(start_text)
                    end_seconds = time_to_seconds(end_text)

                    if end_seconds <= start_seconds:
                        raise ValueError("Waktu selesai harus lebih besar dari waktu mulai.")
                    if video_duration and end_seconds > video_duration:
                        raise ValueError(
                            f"Rentang {start_text}–{end_text} melebihi durasi video."
                        )
                    parsed_ranges.append((start_seconds, end_seconds))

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

                st.markdown(f"### 🎞️ {label} dari {total_jobs}")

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
                    st.success(f"✅ {label} berhasil diproses!")
                except Exception as exc:
                    error_message = f"{label}: {str(exc)}"
                    st.session_state.download_errors.append(error_message)
                    st.error(f"❌ {label} gagal diunduh: {exc}")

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

            st.session_state.output_folder = output_folder

        except Exception as exc:
            st.error(f"Input atau proses download tidak valid: {exc}")


# =========================================================
# DOWNLOADABLE RESULTS
# =========================================================
if st.session_state.downloaded_files:
    st.divider()
    st.subheader("📥 Hasil Download")

    for index, file_path in enumerate(st.session_state.downloaded_files, start=1):
        if not os.path.isfile(file_path):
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
        YouTube Downloader · https://mas-porto.my.id/
        <br>Use responsibly and respect copyright.
    </div>
    """,
    unsafe_allow_html=True,
)