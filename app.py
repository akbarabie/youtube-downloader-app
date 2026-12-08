import os
import re
import time
import html
import requests
import streamlit as st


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
    "downloaded_items": [],
    "download_errors": [],
    "clip_count_state": 1,
}.items():
    if key not in st.session_state:
        st.session_state[key] = default


# =========================================================
# WORKER API CLIENT HELPERS
# =========================================================
def get_secret(key: str, default: str = "") -> str:
    try:
        return str(st.secrets.get(key, default)).strip()
    except Exception:
        return default


def worker_config() -> tuple[str, dict]:
    base_url = get_secret("WORKER_API_URL", "https://dl-api.mas-porto.my.id").rstrip("/")
    api_key = get_secret("WORKER_API_KEY", "")
    headers = {"X-API-Key": api_key}
    return base_url, headers


def format_worker_error(exc: Exception) -> str:
    if isinstance(exc, requests.exceptions.HTTPError) and exc.response is not None:
        status = exc.response.status_code
        if status == 401:
            return "API Key ditolak worker (401). Pastikan WORKER_API_KEY di Streamlit Secrets cocok dengan .env Ubuntu."
        if status in (502, 530):
            return "Cloudflare Tunnel tidak terhubung ke worker lokal. Pastikan service yt-worker berjalan di Ubuntu."
        try:
            detail = exc.response.json().get("detail", exc.response.text)
        except Exception:
            detail = exc.response.text
        return f"Worker error ({status}): {detail}"
    if isinstance(exc, requests.exceptions.RequestException):
        return f"Gagal menghubungi worker ({exc}). Pastikan tunnel Cloudflare & worker Ubuntu sedang aktif."
    return str(exc)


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


def get_video_info(url: str) -> dict:
    base_url, headers = worker_config()
    resp = requests.post(
        f"{base_url}/info",
        json={"url": url},
        headers=headers,
        timeout=45,
    )
    resp.raise_for_status()
    return resp.json()


def process_via_worker(url: str, quality: int, download_type: str, parsed_ranges: list[tuple[int, int]]):
    base_url, headers = worker_config()
    progress_bar = st.progress(0)
    status_placeholder = st.empty()
    info_label = (
        "Full Video"
        if download_type == "Full Video"
        else f"Custom Duration ({len(parsed_ranges)} clip)"
    )
    show_status(
        status_placeholder,
        f"Mengirim perintah {info_label} ke worker Ubuntu",
        "Menghubungi dl-api.mas-porto.my.id...",
    )

    payload = {
        "url": url,
        "quality": quality,
        "download_type": download_type,
        "clips": [{"start": s, "end": e} for s, e in parsed_ranges],
    }
    create_resp = requests.post(f"{base_url}/jobs", json=payload, headers=headers, timeout=30)
    create_resp.raise_for_status()
    job_id = create_resp.json()["job_id"]

    try:
        while True:
            time.sleep(1.5)
            status_resp = requests.get(f"{base_url}/jobs/{job_id}", headers=headers, timeout=30)
            status_resp.raise_for_status()
            state = status_resp.json()

            pct = max(0.0, min(float(state.get("progress", 0.0)), 1.0))
            progress_bar.progress(pct)
            show_status(
                status_placeholder,
                state.get("stage_title", "Memproses"),
                state.get("stage_message", "Sedang berjalan..."),
            )

            if state["status"] in ("completed", "failed"):
                break

        for err in state.get("errors", []):
            st.session_state.download_errors.append(err)

        files_meta = state.get("files", [])
        for pos, file_meta in enumerate(files_meta, start=1):
            idx = file_meta["index"]
            fname = file_meta["filename"]
            show_status(
                status_placeholder,
                f"Mengambil file {pos}/{len(files_meta)}",
                f"Mentransfer {fname} ke browser...",
            )
            try:
                dl_resp = requests.get(
                    f"{base_url}/jobs/{job_id}/files/{idx}",
                    headers=headers,
                    timeout=(15, 300),
                )
                dl_resp.raise_for_status()
                st.session_state.downloaded_items.append({
                    "filename": fname,
                    "size": len(dl_resp.content),
                    "bytes": dl_resp.content,
                })
            except Exception as dl_exc:
                st.session_state.download_errors.append(
                    f"{fname}: gagal transfer ke browser ({format_worker_error(dl_exc)})"
                )

        if st.session_state.downloaded_items:
            progress_bar.progress(1.0)
            show_status(
                status_placeholder,
                "Download selesai",
                f"{len(st.session_state.downloaded_items)} file siap diputar dan disimpan.",
                live=False,
            )
    finally:
        try:
            requests.delete(f"{base_url}/jobs/{job_id}", headers=headers, timeout=15)
        except Exception:
            pass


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

if st.button("🔍 Periksa Video", use_container_width=True):
    if not validate_youtube_url(url):
        st.error("URL tidak terlihat seperti link YouTube yang valid.")
        st.session_state.video_info = None
    else:
        try:
            with st.spinner("Mengambil informasi video melalui worker lokal..."):
                info = get_video_info(url.strip())
            st.session_state.video_info = info
            st.session_state.downloaded_items = []
            st.session_state.download_errors = []
            st.success("Informasi video berhasil ditemukan.")
        except Exception as exc:
            st.session_state.video_info = None
            st.error(f"Gagal mengambil informasi video: {format_worker_error(exc)}")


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
        st.write(f"**Channel:** {info.get('channel') or 'Tidak diketahui'}")
        st.write(f"**Durasi:** {format_duration(info.get('duration'))}")

    st.divider()
    st.subheader("⚙️ Pengaturan Download")

    download_type = st.radio(
        "Pilih jenis download",
        ["Full Video", "Custom Duration"],
        horizontal=True,
        key="download_type_radio",
    )
    quality = st.radio(
        "Pilih kualitas video",
        [720, 1080],
        format_func=lambda value: "720p HD" if value == 720 else "1080p Full HD",
        horizontal=True,
        key="quality_radio",
    )

    clip_ranges = []
    if download_type == "Custom Duration":
        st.subheader("✂️ Atur Potongan Video")
        st.caption("Gunakan format HH:MM:SS atau MM:SS. Maksimal 10 potongan.")
        clip_count = st.number_input(
            "Jumlah potongan video",
            min_value=1,
            max_value=10,
            step=1,
            key="clip_count_state",
        )

        for index in range(int(clip_count)):
            st.markdown(f"**Clip {index + 1}**")
            start_col, end_col = st.columns(2)
            with start_col:
                start_text = st.text_input(
                    "Start (HH:MM:SS)",
                    value=st.session_state.get(f"clip_start_{index}", "00:00:00"),
                    key=f"clip_start_{index}",
                )
            with end_col:
                end_text = st.text_input(
                    "End (HH:MM:SS)",
                    value=st.session_state.get(f"clip_end_{index}", "00:01:00"),
                    key=f"clip_end_{index}",
                )
            clip_ranges.append((start_text, end_text))

    st.divider()

    if st.button("⬇️ DOWNLOAD VIDEO", type="primary", use_container_width=True):
        st.session_state.downloaded_items = []
        st.session_state.download_errors = []
        parsed_ranges = []
        validation_ok = True

        if download_type == "Custom Duration":
            video_duration = info.get("duration") or 0
            try:
                for idx, (start_text, end_text) in enumerate(clip_ranges, start=1):
                    start_seconds = time_to_seconds(start_text)
                    end_seconds = time_to_seconds(end_text)
                    if end_seconds <= start_seconds:
                        raise ValueError(f"Clip {idx}: waktu selesai harus lebih besar dari waktu mulai.")
                    if video_duration and end_seconds > video_duration:
                        raise ValueError(
                            f"Clip {idx}: rentang {start_text}–{end_text} melebihi durasi video."
                        )
                    parsed_ranges.append((start_seconds, end_seconds))
            except Exception as exc:
                validation_ok = False
                st.error(f"Input durasi tidak valid: {exc}")

        if validation_ok:
            try:
                process_via_worker(
                    url=url.strip(),
                    quality=quality,
                    download_type=download_type,
                    parsed_ranges=parsed_ranges,
                )
            except Exception as exc:
                st.session_state.download_errors.append(format_worker_error(exc))

            if st.session_state.downloaded_items and not st.session_state.download_errors:
                st.success(f"🎉 Semua ({len(st.session_state.downloaded_items)}) file berhasil diunduh!")
                st.toast("Download berhasil!", icon="✅")
                st.balloons()
            elif st.session_state.downloaded_items and st.session_state.download_errors:
                st.warning(
                    f"{len(st.session_state.downloaded_items)} file berhasil, "
                    f"{len(st.session_state.download_errors)} file gagal."
                )
            elif st.session_state.download_errors:
                st.error("Semua proses download gagal. Periksa pesan error di atas.")


# =========================================================
# DOWNLOAD RESULTS
# =========================================================
if st.session_state.downloaded_items:
    st.divider()
    st.subheader("📥 Hasil Download")

    for index, item in enumerate(st.session_state.downloaded_items, start=1):
        filename = item["filename"]
        file_size = human_bytes(item["size"])
        video_bytes = item["bytes"]

        st.markdown(f"**{index}. {filename}** · {file_size}")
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