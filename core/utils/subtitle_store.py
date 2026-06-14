import os
import re
from io import BytesIO, StringIO

import pandas as pd

from core.utils.models import SUBTITLE_MASTER, _2_CLEANED_CHUNKS, _5_SPLIT_SUB

MASTER = SUBTITLE_MASTER
MASTER_COLUMNS = ["order", "start", "end", "Source", "Translation", "is_hook", "note"]
TIMESTAMP_PATTERN = re.compile(
    r"(\d{1,2}:\d{2}:\d{2}[,.]\d{1,3})\s*-->\s*(\d{1,2}:\d{2}:\d{2}[,.]\d{1,3})"
)


def master_exists() -> bool:
    return os.path.exists(MASTER)


def master_is_fresh() -> bool:
    if not master_exists():
        return False

    source_paths = [path for path in (_2_CLEANED_CHUNKS, _5_SPLIT_SUB) if os.path.exists(path)]
    if len(source_paths) < 2:
        return True

    return os.path.getmtime(MASTER) >= max(os.path.getmtime(path) for path in source_paths)


def _parse_srt_time(value: str) -> float:
    hours, minutes, seconds_ms = value.replace(",", ".").split(":")
    seconds, milliseconds = seconds_ms.split(".")
    return (
        int(hours) * 3600
        + int(minutes) * 60
        + int(seconds)
        + int(milliseconds.ljust(3, "0")[:3]) / 1000
    )


def _parse_timestamp_range(value: str) -> tuple[float, float]:
    match = TIMESTAMP_PATTERN.search(str(value))
    if not match:
        raise ValueError(f"Invalid subtitle timestamp: {value}")
    return _parse_srt_time(match.group(1)), _parse_srt_time(match.group(2))


def parse_timestamps_from_srt(path: str = "output/trans.srt") -> list[tuple[float, float]]:
    with open(path, "r", encoding="utf-8-sig") as file:
        content = file.read()

    timestamps = []
    for start, end in TIMESTAMP_PATTERN.findall(content):
        timestamps.append((_parse_srt_time(start), _parse_srt_time(end)))
    return timestamps


def _decode_subtitle_bytes(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "utf-16"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def dataframe_from_srt_text(content: str, text_field: str = "Translation") -> pd.DataFrame:
    if text_field not in ("Source", "Translation"):
        raise ValueError("text_field must be Source or Translation.")

    records = []
    blocks = re.split(r"\n\s*\n", content.replace("\r\n", "\n").replace("\r", "\n").strip())
    for block in blocks:
        lines = [line.strip("\ufeff") for line in block.split("\n") if line.strip()]
        timestamp_idx = next((idx for idx, line in enumerate(lines) if TIMESTAMP_PATTERN.search(line)), None)
        if timestamp_idx is None:
            continue

        start, end = _parse_timestamp_range(lines[timestamp_idx])
        text = "\n".join(lines[timestamp_idx + 1 :]).strip()
        if not text:
            continue

        records.append({"start": start, "end": end, text_field: text})

    if not records:
        raise ValueError("No valid SRT subtitle entries were found.")

    return dataframe_from_table(pd.DataFrame(records), text_field=text_field)


def dataframe_from_table(df: pd.DataFrame, text_field: str = "Translation") -> pd.DataFrame:
    if text_field not in ("Source", "Translation"):
        raise ValueError("text_field must be Source or Translation.")

    df = df.copy()
    df.columns = [str(column).strip() for column in df.columns]

    if "timestamp" in df.columns and ("start" not in df.columns or "end" not in df.columns):
        ranges = df["timestamp"].apply(_parse_timestamp_range)
        df["start"] = [start for start, _ in ranges]
        df["end"] = [end for _, end in ranges]

    if "start" not in df.columns or "end" not in df.columns:
        raise ValueError("Imported subtitles must include start/end columns or an SRT timestamp column.")

    text_columns = {"Source", "Translation"}
    if not text_columns.intersection(df.columns):
        candidates = ["text", "subtitle", "content", "line"]
        lookup = {column.lower(): column for column in df.columns}
        match = next((lookup[name] for name in candidates if name in lookup), None)
        if not match:
            raise ValueError("Imported subtitles must include Source, Translation, or a text column.")
        df[text_field] = df[match]

    return _normalize_master(df)


def dataframe_from_upload(filename: str, data: bytes, text_field: str = "Translation") -> pd.DataFrame:
    suffix = os.path.splitext(filename.lower())[1]
    if suffix == ".srt":
        return dataframe_from_srt_text(_decode_subtitle_bytes(data), text_field=text_field)
    if suffix == ".csv":
        return dataframe_from_table(pd.read_csv(StringIO(_decode_subtitle_bytes(data))), text_field=text_field)
    if suffix in (".xlsx", ".xls"):
        return dataframe_from_table(pd.read_excel(BytesIO(data)), text_field=text_field)
    raise ValueError(f"Unsupported subtitle file type: {suffix}")


def import_subtitles(filename: str, data: bytes, text_field: str = "Translation") -> pd.DataFrame:
    return save_master(dataframe_from_upload(filename, data, text_field=text_field))


def _normalize_master(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy().reset_index(drop=True)
    if "order" in df.columns:
        df = df.sort_values("order", kind="stable").reset_index(drop=True)

    for column in ("Source", "Translation", "note"):
        if column not in df.columns:
            df[column] = ""
        df[column] = df[column].fillna("").astype(str)

    for column in ("start", "end"):
        if column not in df.columns:
            df[column] = 0.0
        df[column] = pd.to_numeric(df[column], errors="coerce").fillna(0.0)

    if "is_hook" not in df.columns:
        df["is_hook"] = False
    df["is_hook"] = df["is_hook"].fillna(False).astype(bool)
    df["order"] = range(len(df))

    extra_columns = [column for column in df.columns if column not in MASTER_COLUMNS]
    return df[MASTER_COLUMNS + extra_columns]


def build_master_if_absent() -> pd.DataFrame:
    if master_is_fresh():
        return load_master()
    if not os.path.exists(_2_CLEANED_CHUNKS) or not os.path.exists(_5_SPLIT_SUB):
        if master_exists():
            return load_master()
        raise FileNotFoundError("Subtitle source files are not ready.")

    df_words = pd.read_excel(_2_CLEANED_CHUNKS)
    df_words["text"] = df_words["text"].astype(str).str.strip('"').str.strip()
    df_sub = pd.read_excel(_5_SPLIT_SUB)
    try:
        from core._6_gen_sub import get_sentence_timestamps

        timestamps = get_sentence_timestamps(df_words, df_sub)
    except ValueError:
        timestamps = parse_timestamps_from_srt("output/trans.srt")

    if len(timestamps) != len(df_sub):
        raise ValueError(
            f"Timestamp count ({len(timestamps)}) does not match subtitle rows ({len(df_sub)})."
        )

    df = df_sub.copy()
    df["start"] = [start for start, _ in timestamps]
    df["end"] = [end for _, end in timestamps]
    df["is_hook"] = False
    df["note"] = ""
    save_master(df)
    return load_master()


def load_master() -> pd.DataFrame:
    return _normalize_master(pd.read_excel(MASTER))


def save_master(df: pd.DataFrame) -> pd.DataFrame:
    normalized = _normalize_master(df)
    os.makedirs(os.path.dirname(MASTER), exist_ok=True)
    normalized.to_excel(MASTER, index=False)
    return normalized
