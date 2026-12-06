import os
import shutil
import signal
import subprocess
import time
from datetime import date, datetime, timedelta

from config import (
    STILLS_DIR, VIDEOS_DIR, LATEST_STILL_PATH,
    load_config, get_timelapse_enabled, consume_timelapse_snapshot_request,
)

webcam_device = "/dev/video0"
loop_sleep = 10  # [s] how often to check whether it's time to capture/compile

BLACK_MAX_BYTES = 10 * 1024  # [bytes] stills smaller than this are considered black (no light)
KEEP_AROUND_LIGHT_ON = 2     # how many frames to keep right before/after light turns on, for context

stop = False
def handle_sig(signum, frame):
    global stop
    stop = True

signal.signal(signal.SIGINT, handle_sig)
signal.signal(signal.SIGTERM, handle_sig)


def capture_still():
    day = date.today().isoformat()
    out_dir = os.path.join(STILLS_DIR, day)
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, datetime.now().strftime("%H%M%S") + ".jpg")

    subprocess.run(
        ["ffmpeg", "-y", "-f", "v4l2", "-i", webcam_device, "-frames:v", "1", path],
        check=True, capture_output=True, timeout=20,
    )

    tmp = LATEST_STILL_PATH + ".tmp"
    shutil.copyfile(path, tmp)
    os.replace(tmp, LATEST_STILL_PATH)
    print(f"Captured still {path}")
    return path


def stills_for_day(day):
    day_dir = os.path.join(STILLS_DIR, day.isoformat())
    if not os.path.isdir(day_dir):
        return []
    return sorted(
        os.path.join(day_dir, name)
        for name in os.listdir(day_dir)
        if name.endswith(".jpg")
    )


def cull_black_stills(day):
    """Delete black (light-off) stills for a day before compiling it, keeping
    only a couple of frames right around each light-on transition so the
    video still shows the moment it happened."""
    paths = stills_for_day(day)
    if not paths:
        return
    is_black = [os.path.getsize(p) < BLACK_MAX_BYTES for p in paths]

    keep = set()
    for i in range(1, len(paths)):
        if is_black[i - 1] and not is_black[i]:   # light just turned on
            keep.update(range(max(0, i - KEEP_AROUND_LIGHT_ON), min(len(paths), i + KEEP_AROUND_LIGHT_ON)))

    removed = 0
    for i, (path, black) in enumerate(zip(paths, is_black)):
        if black and i not in keep:
            os.remove(path)
            removed += 1
    if removed:
        print(f"Removed {removed} black stills for {day.isoformat()}")


def compile_from_images(image_paths, out_path, fps=24):
    if not image_paths:
        return False
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    list_path = out_path + ".txt"
    with open(list_path, "w") as f:
        for p in image_paths:
            f.write(f"file '{p}'\n")
    try:
        subprocess.run(
            ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", list_path,
             "-r", str(fps), "-pix_fmt", "yuv420p", out_path],
            check=True, capture_output=True, timeout=600,
        )
    finally:
        os.remove(list_path)
    return True


def compile_from_videos(video_paths, out_path):
    """Concatenate already-encoded videos without re-encoding (fast)."""
    if not video_paths:
        return False
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    list_path = out_path + ".txt"
    with open(list_path, "w") as f:
        for p in video_paths:
            f.write(f"file '{p}'\n")
    try:
        subprocess.run(
            ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", list_path, "-c", "copy", out_path],
            check=True, capture_output=True, timeout=600,
        )
    finally:
        os.remove(list_path)
    return True


def daily_video_path(day):
    return os.path.join(VIDEOS_DIR, "daily", f"{day.isoformat()}.mp4")


def compile_daily(day):
    out_path = daily_video_path(day)
    if os.path.exists(out_path):
        return
    cull_black_stills(day)
    if compile_from_images(stills_for_day(day), out_path):
        print(f"Compiled daily timelapse {out_path}")


def week_key(day):
    iso_year, iso_week, _ = day.isocalendar()
    return iso_year, iso_week


def compile_weekly(any_day_in_week):
    iso_year, iso_week = week_key(any_day_in_week)
    monday = date.fromisocalendar(iso_year, iso_week, 1)
    days = [monday + timedelta(days=i) for i in range(7)]
    videos = [p for p in (daily_video_path(d) for d in days) if os.path.exists(p)]
    out_path = os.path.join(VIDEOS_DIR, "weekly", f"{iso_year}-W{iso_week:02d}.mp4")
    if os.path.exists(out_path):
        return
    if compile_from_videos(videos, out_path):
        print(f"Compiled weekly timelapse {out_path}")


def compile_monthly(any_day_in_month):
    year, month = any_day_in_month.year, any_day_in_month.month
    day = date(year, month, 1)
    days = []
    while day.month == month:
        days.append(day)
        day += timedelta(days=1)
    videos = [p for p in (daily_video_path(d) for d in days) if os.path.exists(p)]
    out_path = os.path.join(VIDEOS_DIR, "monthly", f"{year}-{month:02d}.mp4")
    if os.path.exists(out_path):
        return
    if compile_from_videos(videos, out_path):
        print(f"Compiled monthly timelapse {out_path}")


def compile_yearly(any_day_in_year):
    year = any_day_in_year.year
    videos = [
        os.path.join(VIDEOS_DIR, "monthly", f"{year}-{month:02d}.mp4")
        for month in range(1, 13)
    ]
    videos = [p for p in videos if os.path.exists(p)]
    out_path = os.path.join(VIDEOS_DIR, "yearly", f"{year}.mp4")
    if os.path.exists(out_path):
        return
    if compile_from_videos(videos, out_path):
        print(f"Compiled yearly timelapse {out_path}")


def main():
    os.makedirs(STILLS_DIR, exist_ok=True)
    os.makedirs(VIDEOS_DIR, exist_ok=True)

    last_capture = 0.0
    today = date.today()
    current_week = week_key(today)
    current_month = (today.year, today.month)
    current_year = today.year

    print("Timelapse service running (Ctrl+C to stop)")

    try:
        while not stop:
            time.sleep(loop_sleep)
            now_ts = time.time()
            cfg = load_config()
            interval = cfg["timelapse_interval"]

            if consume_timelapse_snapshot_request():
                try:
                    capture_still()
                    last_capture = now_ts
                except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as e:
                    print(f"Manual snapshot failed: {e}")
            elif get_timelapse_enabled() and (now_ts - last_capture >= interval):
                try:
                    capture_still()
                    last_capture = now_ts
                except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as e:
                    print(f"Scheduled snapshot failed: {e}")

            # roll over day/week/month/year: compile the period that just ended
            today = date.today()
            yesterday = today - timedelta(days=1)
            if not os.path.exists(daily_video_path(yesterday)) and stills_for_day(yesterday):
                compile_daily(yesterday)

            if week_key(today) != current_week:
                compile_weekly(today - timedelta(days=1))
                current_week = week_key(today)

            if (today.year, today.month) != current_month:
                last_month_day = today.replace(day=1) - timedelta(days=1)
                compile_monthly(last_month_day)
                current_month = (today.year, today.month)

            if today.year != current_year:
                compile_yearly(today - timedelta(days=1))
                current_year = today.year
    finally:
        print("Timelapse service stopped cleanly.")


if __name__ == "__main__":
    main()
