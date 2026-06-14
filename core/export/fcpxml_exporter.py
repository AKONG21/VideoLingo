from math import gcd
from xml.sax.saxutils import escape


def _fps_ratio(fps) -> tuple[int, int]:
    fps_value = float(fps)
    numerator = round(fps_value * 1000)
    denominator = 1000
    factor = gcd(numerator, denominator)
    return numerator // factor, denominator // factor


def snap_to_frame(seconds, fps, min_frames: int = 0) -> str:
    fps_num, fps_den = _fps_ratio(fps)
    frames = max(round(float(seconds) * (fps_num / fps_den)), min_frames)
    if frames <= 0:
        return "0s"

    numerator = frames * fps_den
    denominator = fps_num
    factor = gcd(numerator, denominator)
    return f"{numerator // factor}/{denominator // factor}s"


def _escape_attr(value) -> str:
    return escape(str(value), {'"': "&quot;"})


def _field_to_text(value) -> str:
    try:
        if value is None or bool(value != value):
            return ""
    except TypeError:
        return ""
    text = str(value).strip()
    if not text or text == "nan":
        return ""
    return escape(text).replace("\r\n", "&#13;").replace("\n", "&#13;").replace("\r", "&#13;")


def _join_visible_fields(row, fields: list[str]) -> str:
    values = []
    for field in fields:
        if field in row:
            value = _field_to_text(row[field])
            if value:
                values.append(value)
    return "&#13;".join(values)


def _with_sequential_timestamps(df):
    df = df.copy().reset_index(drop=True)
    cursor = 0.0
    for idx, row in df.iterrows():
        duration = max(float(row["end"]) - float(row["start"]), 0.0)
        df.at[idx, "seq_start"] = cursor
        df.at[idx, "seq_end"] = cursor + duration
        cursor += duration
    return df


def to_fcpxml(df, view_state, fps=30, w=1920, h=1080, resync="keep") -> str:
    fields = view_state.get("fields") or ["Translation"]
    working = df.sort_values("order", kind="stable").reset_index(drop=True)

    if resync == "sequential":
        if "seq_start" not in working.columns or "seq_end" not in working.columns:
            working = _with_sequential_timestamps(working)
        start_column, end_column = "seq_start", "seq_end"
    else:
        start_column, end_column = "start", "end"

    titles = []
    for _, row in working.iterrows():
        text = _join_visible_fields(row, fields)
        if not text:
            continue

        start = float(row[start_column])
        end = float(row[end_column])
        duration = max(end - start, 0.0)
        offset_value = snap_to_frame(start, fps)
        duration_value = snap_to_frame(duration, fps, min_frames=1)
        title_name = _escape_attr(text.replace("&#13;", " ")[:40])
        titles.append(
            f"""
            <title offset="{offset_value}" duration="{duration_value}" name="{title_name}">
              <text>
                <text-style ref="ts1">{text}</text-style>
              </text>
            </title>"""
        )

    total_seconds = float(working[end_column].max()) if len(working) else 0.0
    total_duration = snap_to_frame(total_seconds, fps)
    frame_duration = snap_to_frame(1 / float(fps), fps, min_frames=1)

    return f"""<?xml version="1.0" encoding="UTF-8"?>
<fcpxml version="1.9">
  <resources>
    <format id="r1" name="FFVideoFormat{int(w)}x{int(h)}p{fps}" frameDuration="{frame_duration}" width="{int(w)}" height="{int(h)}" colorSpace="1-1-1 (Rec. 709)"/>
    <text-style-def id="ts1">
      <text-style font="Helvetica" fontSize="60" fontColor="1 1 1 1" alignment="center"/>
    </text-style-def>
  </resources>
  <library>
    <event name="VideoLingo">
      <project name="VideoLingo Subtitles">
        <sequence format="r1" tcStart="0s" tcFormat="NDF" duration="{total_duration}">
          <spine>{''.join(titles)}
          </spine>
        </sequence>
      </project>
    </event>
  </library>
</fcpxml>
"""
