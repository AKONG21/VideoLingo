import pandas as pd
from typing import Optional


def normalize_order(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy().reset_index(drop=True)
    df["order"] = range(len(df))
    return df


def _coerce_indices(idxs, length: int) -> list[int]:
    if idxs is None:
        return []
    if isinstance(idxs, int):
        idxs = [idxs]
    return sorted({int(idx) for idx in idxs if 0 <= int(idx) < length})


def move_row(df: pd.DataFrame, idx: int, direction: int) -> pd.DataFrame:
    df = df.copy().reset_index(drop=True)
    idx = int(idx)
    new_idx = idx + int(direction)
    if 0 <= idx < len(df) and 0 <= new_idx < len(df):
        order = list(range(len(df)))
        order[idx], order[new_idx] = order[new_idx], order[idx]
        df = df.iloc[order]
    return normalize_order(df)


def reorder_rows(df: pd.DataFrame, new_order: list[int]) -> pd.DataFrame:
    new_order = [int(idx) for idx in new_order]
    if sorted(new_order) != list(range(len(df))):
        raise ValueError("new_order must contain every row index exactly once.")
    return normalize_order(df.iloc[new_order])


def edit_text(df: pd.DataFrame, idx: int, field: str, value: str) -> pd.DataFrame:
    if field not in df.columns:
        raise ValueError(f"Unknown field: {field}")
    df = df.copy().reset_index(drop=True)
    idx = int(idx)
    if not 0 <= idx < len(df):
        raise IndexError(f"idx out of range: {idx}")
    df.at[idx, field] = value
    return normalize_order(df)


def delete_rows(df: pd.DataFrame, idxs: list[int]) -> pd.DataFrame:
    idxs = _coerce_indices(idxs, len(df))
    return normalize_order(df.drop(index=idxs))


def merge_rows(df: pd.DataFrame, idxs: list[int]) -> pd.DataFrame:
    df = df.copy().reset_index(drop=True)
    idxs = _coerce_indices(idxs, len(df))
    if len(idxs) < 2:
        return normalize_order(df)

    rows = df.iloc[idxs]
    first_idx = idxs[0]
    merged = rows.iloc[0].copy()
    for field in ("Source", "Translation"):
        if field in df.columns:
            merged[field] = " ".join(str(value).strip() for value in rows[field] if pd.notna(value)).strip()
    if "start" in df.columns:
        merged["start"] = rows["start"].min()
    if "end" in df.columns:
        merged["end"] = rows["end"].max()
    if "is_hook" in df.columns:
        merged["is_hook"] = bool(rows["is_hook"].any())

    df = df.drop(index=idxs).reset_index(drop=True)
    top = df.iloc[:first_idx]
    bottom = df.iloc[first_idx:]
    return normalize_order(pd.concat([top, merged.to_frame().T, bottom], ignore_index=True))


def split_row(df: pd.DataFrame, idx: int, at_char: Optional[int] = None) -> pd.DataFrame:
    df = df.copy().reset_index(drop=True)
    idx = int(idx)
    if not 0 <= idx < len(df):
        return normalize_order(df)

    row = df.iloc[idx].copy()
    text = str(row.get("Translation", ""))
    if not text:
        return normalize_order(df)

    split_at = int(at_char) if at_char is not None else len(text) // 2
    split_at = max(1, min(split_at, len(text) - 1))
    left_text = text[:split_at].strip()
    right_text = text[split_at:].strip()
    if not left_text or not right_text:
        return normalize_order(df)

    left = row.copy()
    right = row.copy()
    left["Translation"] = left_text
    right["Translation"] = right_text

    start = float(row.get("start", 0.0))
    end = float(row.get("end", start))
    middle = start + (end - start) / 2
    left["end"] = middle
    right["start"] = middle

    df = df.drop(index=idx).reset_index(drop=True)
    return normalize_order(
        pd.concat([df.iloc[:idx], left.to_frame().T, right.to_frame().T, df.iloc[idx:]], ignore_index=True)
    )


def mark_hook(df: pd.DataFrame, idxs: list[int], value: bool = True) -> pd.DataFrame:
    df = df.copy().reset_index(drop=True)
    if "is_hook" not in df.columns:
        df["is_hook"] = False
    df.loc[_coerce_indices(idxs, len(df)), "is_hook"] = bool(value)
    return normalize_order(df)


def resequence_timestamps(df: pd.DataFrame, gap: float = 0.0, mode: Optional[str] = None) -> pd.DataFrame:
    if isinstance(gap, str):
        mode = gap
        gap = 0.0

    df = normalize_order(df)
    if mode and mode != "sequential":
        return df

    cursor = 0.0
    for idx, row in df.iterrows():
        duration = max(float(row["end"]) - float(row["start"]), 0.0)
        df.at[idx, "seq_start"] = cursor
        df.at[idx, "seq_end"] = cursor + duration
        cursor += duration + float(gap)
    return df


def diff_preview(df: pd.DataFrame, ops: list[dict]) -> pd.DataFrame:
    before = normalize_order(df)
    after = apply_ops(before, ops)
    preview_fields = [
        field
        for field in ("order", "start", "end", "seq_start", "seq_end", "Source", "Translation", "is_hook", "note")
        if field in before.columns or field in after.columns
    ]
    for field in preview_fields:
        if field not in before.columns:
            before[field] = pd.NA
        if field not in after.columns:
            after[field] = pd.NA
    max_rows = max(len(before), len(after))
    before_view = before.reindex(range(max_rows))[preview_fields].add_prefix("before_")
    after_view = after.reindex(range(max_rows))[preview_fields].add_prefix("after_")
    return pd.concat([before_view, after_view], axis=1)


APPLY = {
    "move_row": move_row,
    "reorder_rows": reorder_rows,
    "edit_text": edit_text,
    "delete_rows": delete_rows,
    "merge_rows": merge_rows,
    "split_row": split_row,
    "mark_hook": mark_hook,
}


def apply_ops(df: pd.DataFrame, ops: list[dict]) -> pd.DataFrame:
    for op in ops:
        action = op.get("action")
        if action not in APPLY:
            raise ValueError(f"Unknown subtitle operation: {action}")
        df = APPLY[action](df, **op.get("args", {}))
    return normalize_order(df)
