from __future__ import annotations

import hashlib
import json
import math
import re
import subprocess
import wave
from pathlib import Path

from .models import Artifact, Scene


def ffmpeg(binary: str, *arguments: str) -> None:
    result = subprocess.run(
        [binary, "-hide_banner", "-loglevel", "error", "-y", *arguments],
        capture_output=True, encoding="utf-8", errors="replace", timeout=600, check=False,
    )
    if result.returncode:
        raise RuntimeError("FFmpeg: " + result.stderr[-1200:])


def srt_time(seconds: float) -> str:
    millis = round(seconds * 1000)
    minutes, millis = divmod(millis, 60_000)
    hours, minutes = divmod(minutes, 60)
    whole, millis = divmod(millis, 1000)
    return f"{hours:02}:{minutes:02}:{whole:02},{millis:03}"


def concat_list(path: Path, files: list[Path]) -> str:
    # All paths are generated names in the same run directory.
    path.write_text("".join(f"file '{file.name}'\n" for file in files), encoding="utf-8")
    return str(path)


def render_episode(binary: str, directory: Path, scenes: list[Scene],
                   artifacts: list[Artifact], ratio: str, clip_seconds: int,
                   output_name: str = "final_video.mp4") -> Artifact:
    clips = {a.scene_id: a for a in artifacts
             if a.kind == "video_clip" and a.metadata.get("qc") == "accepted"}
    width, height = map(int, ratio.split(":"))
    shot_files, entries = [], []
    offset = 0.0
    overruns = []
    for index, scene in enumerate(scenes):
        clip = clips.get(scene.id)
        if clip is None:
            raise RuntimeError(f"Missing accepted clip for shot {scene.id}")
        audio_probe = subprocess.run(
            [binary, "-hide_banner", "-i", clip.path],
            capture_output=True, encoding="utf-8", errors="replace", timeout=30, check=False,
        )
        native_audio = bool(re.search(r"Stream .*Audio:", audio_probe.stderr))
        duration_match = re.search(r"Duration: (\d+):(\d+):([\d.]+)", audio_probe.stderr)
        if duration_match:
            hours, minutes, seconds = duration_match.groups()
            duration = int(hours) * 3600 + int(minutes) * 60 + float(seconds)
            shot_seconds = round(duration * 24) / 24 or clip_seconds
        else:
            shot_seconds = clip.metadata.get("duration_seconds", clip_seconds)
        lines = [a for a in artifacts if a.kind == "dialogue_audio" and a.scene_id == scene.id]
        files = [Path(a.path) for a in [clip, *lines]]
        stamps = [(str(path.resolve()), path.stat().st_size, path.stat().st_mtime_ns)
                  for path in files]
        cache_key = hashlib.sha256(json.dumps([stamps, shot_seconds, ratio]).encode()).hexdigest()[:24]
        shot = directory / f"edited_shot_{cache_key}.mp4"
        wavs = []
        elapsed = 0.0
        for line_index, line in enumerate(lines):
            wav = directory / f"speech_{cache_key}_{line_index}.wav"
            if not wav.is_file():
                scratch = wav.with_suffix(".partial.wav")
                ffmpeg(binary, "-i", line.path, "-ar", "48000", "-ac", "2", str(scratch))
                scratch.replace(wav)
            with wave.open(str(wav)) as audio:
                duration = audio.getnframes() / audio.getframerate()
            caption = " ".join(str(line.metadata.get("text", "")).split())
            if caption:
                speaker = None if line.metadata.get("narration") else line.metadata.get("character")
                label = f"{speaker}: {caption}" if speaker else caption
                entries.append(
                    f"{len(entries) + 1}\n{srt_time(offset + elapsed)} --> "
                    f"{srt_time(offset + elapsed + duration)}\n{label}\n\n"
                )
            elapsed += duration
            wavs.append(wav)

        length = math.ceil(max(shot_seconds, elapsed) * 24) / 24
        if elapsed > shot_seconds:
            overruns.append({"scene_id": scene.id, "speech_seconds": round(elapsed, 2),
                             "clip_seconds": shot_seconds})
        if shot.is_file():
            shot_files.append(shot)
            offset += length
            continue
        args = ["-i", clip.path]
        if wavs:
            args += ["-f", "concat", "-safe", "0", "-i",
                     concat_list(directory / f"shot_{index}_audio.txt", wavs)]
            if native_audio:
                args += ["-filter_complex",
                         "[0:a]volume=0.18[bed];[1:a][bed]amix=inputs=2:normalize=0,apad[mix]",
                         "-map", "[mix]"]
            else:
                args += ["-map", "1:a:0", "-af", "apad"]
        elif native_audio:
            args += ["-map", "0:a:0", "-af", "apad"]
        else:
            args += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-map", "1:a:0"]

        filters = (
            f"scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=24,"
            f"tpad=stop_mode=clone:stop_duration={length}"
        )
        scratch = shot.with_suffix(".partial.mp4")
        ffmpeg(
            binary, *args, "-map", "0:v:0", "-vf", filters, "-t", str(length),
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "fast",
            "-c:a", "aac", "-ar", "48000", "-ac", "2", str(scratch),
        )
        scratch.replace(shot)
        shot_files.append(shot)
        offset += length

    output = directory / output_name
    temporary = directory / f"{output.stem}.partial.mp4"
    subtitle_stem = "subtitles" if output_name == "final_video.mp4" else f"{output.stem}.subtitles"
    subtitle_names = {}
    args = ["-f", "concat", "-safe", "0", "-i",
            concat_list(directory / "episode.concat.txt", shot_files)]
    if entries:
        subtitles = directory / f"{subtitle_stem}.srt"
        web_subtitles = directory / f"{subtitle_stem}.vtt"
        subtitle_names = {"subtitles": subtitles.name, "web_subtitles": web_subtitles.name}
        subtitles.write_text("".join(entries), encoding="utf-8")
        webvtt = re.sub(r"(?<=\d),(?=\d{3}(?: --> |\n))", ".", "".join(entries))
        web_subtitles.write_text("WEBVTT\n\n" + webvtt, encoding="utf-8")
        args += ["-i", str(subtitles), "-map", "0", "-map", "1:s:0", "-c:s", "mov_text"]
    ffmpeg(binary, *args, "-c:v", "copy", "-c:a", "copy", "-movflags", "+faststart", str(temporary))
    temporary.replace(output)
    return Artifact(kind="final_video", path=str(output), metadata={
        "clips": len(shot_files), "duration_seconds": offset, "dialogue_overruns": overruns,
        "subtitles": subtitle_names.get("subtitles"),
        "web_subtitles": subtitle_names.get("web_subtitles"),
    })

