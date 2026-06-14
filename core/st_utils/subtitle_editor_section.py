import os

import streamlit as st

from core import ai_subtitle_agent, subtitle_ops
from core.export import fcpxml_exporter
from core.utils import load_key, update_key
from core.utils.models import _5_SPLIT_SUB
from core.utils import subtitle_store
from core.st_utils.imports_and_utils import download_subtitle_zip_button
from translations.translations import translate as t


def _load_config(key, default):
    try:
        return load_key(key)
    except Exception:
        return default


def _save_config(key, value):
    try:
        update_key(key, value)
    except Exception:
        pass


def _load_export_fields(default):
    value = _load_config("subtitle.export_fields", default)
    if isinstance(value, dict):
        return value.get("fields", default)
    return value


def _merge_editor_result(original, edited, visible_columns):
    edited = edited.copy()
    for column in original.columns:
        if column not in edited.columns:
            edited[column] = original[column] if len(original) == len(edited) else ""
    return edited[[column for column in original.columns if column in edited.columns] + [column for column in edited.columns if column not in original.columns]]


def _split_ops(ops):
    view_ops = [op for op in ops if op.get("action") == "set_visible_fields"]
    df_ops = [op for op in ops if op.get("action") != "set_visible_fields"]
    return df_ops, view_ops


def _apply_view_ops(view, view_ops, available_fields):
    for op in view_ops:
        fields = op.get("args", {}).get("fields", [])
        view["fields"] = [field for field in fields if field in available_fields]
    _save_config("subtitle.export_fields", view.get("fields", []))
    st.session_state["sub_view"] = view
    st.session_state.pop("subtitle_export_fields", None)


def _render_import_panel(expanded=False):
    with st.expander(t("Import subtitles"), expanded=expanded):
        uploaded = st.file_uploader(
            t("Subtitle file"),
            type=["srt", "csv", "xlsx", "xls"],
            key="subtitle_import_file",
        )
        text_field = st.radio(
            t("Import text to"),
            ["Translation", "Source"],
            format_func=lambda key: t(key),
            horizontal=True,
            key="subtitle_import_text_field",
        )
        if st.button(t("Import and replace"), disabled=uploaded is None, key="subtitle_import_button"):
            try:
                df = subtitle_store.import_subtitles(uploaded.name, uploaded.getvalue(), text_field=text_field)
            except Exception as e:
                st.error(f"{t('Subtitle import failed')}: {e}")
            else:
                st.success(t("Imported {n} subtitles").format(n=len(df)))
                st.rerun()


def subtitle_editor_section():
    st.header(t("Subtitle Editor"))
    has_subtitle_source = subtitle_store.master_exists() or os.path.exists(_5_SPLIT_SUB)
    _render_import_panel(expanded=not has_subtitle_source)

    if not has_subtitle_source:
        st.info(t("Subtitle editor waiting for subtitle files"))
        return

    try:
        subtitle_store.build_master_if_absent()
        df = subtitle_store.load_master()
    except Exception as e:
        st.warning(f"{t('Subtitle editor could not load files')}: {e}")
        return

    view = st.session_state.setdefault(
        "sub_view",
        {"fields": _load_export_fields(["Translation", "Source"])},
    )

    available_fields = [field for field in ["start", "end", "Source", "Translation", "note"] if field in df.columns]
    selected_fields = st.multiselect(
        t("Fields to show/export"),
        available_fields,
        default=[field for field in view.get("fields", []) if field in available_fields] or ["Translation"],
        key="subtitle_export_fields",
    )
    if selected_fields != view.get("fields"):
        view["fields"] = selected_fields
        _save_config("subtitle.export_fields", selected_fields)

    display_columns = ["order"] + selected_fields + ["is_hook"]
    display_columns = [column for column in display_columns if column in df.columns]
    edited = st.data_editor(
        df[display_columns],
        num_rows="fixed",
        use_container_width=True,
        key="sub_editor",
        column_config={
            "order": st.column_config.NumberColumn(t("Order"), step=1),
            "is_hook": st.column_config.CheckboxColumn(t("Hook")),
        },
    )

    if edited is not None and not edited.equals(df[display_columns]):
        df = subtitle_store.save_master(_merge_editor_result(df, edited, display_columns))
        st.success(t("Saved"))
        st.rerun()

    with st.expander(t("Row operations"), expanded=False):
        if len(df):
            selected_row = st.number_input(t("Row index"), min_value=0, max_value=max(len(df) - 1, 0), step=1)
        else:
            selected_row = 0
        col1, col2, col3, col4 = st.columns(4)
        with col1:
            if st.button(t("Move up"), disabled=not len(df)):
                subtitle_store.save_master(subtitle_ops.move_row(df, selected_row, -1))
                st.rerun()
        with col2:
            if st.button(t("Move down"), disabled=not len(df)):
                subtitle_store.save_master(subtitle_ops.move_row(df, selected_row, 1))
                st.rerun()
        with col3:
            if st.button(t("Mark hook"), disabled=not len(df)):
                subtitle_store.save_master(subtitle_ops.mark_hook(df, [selected_row], True))
                st.rerun()
        with col4:
            if st.button(t("Delete row"), disabled=not len(df)):
                subtitle_store.save_master(subtitle_ops.delete_rows(df, [selected_row]))
                st.rerun()

    cmd = st.text_input(t("AI command"), placeholder=t("Put the strongest hook first"))
    if st.button(t("Run AI command"), disabled=not cmd.strip() or not len(df)):
        st.session_state["pending_ops"] = ai_subtitle_agent.interpret_command(cmd, df, view)

    if "pending_ops" in st.session_state:
        pending_ops = st.session_state["pending_ops"]
        df_ops, view_ops = _split_ops(pending_ops)
        if df_ops:
            st.dataframe(subtitle_ops.diff_preview(df, df_ops), use_container_width=True)
        if view_ops:
            st.json(view_ops)
        col1, col2 = st.columns(2)
        with col1:
            if st.button(t("Apply")):
                if df_ops:
                    subtitle_store.save_master(subtitle_ops.apply_ops(df, df_ops))
                if view_ops:
                    _apply_view_ops(view, view_ops, available_fields)
                del st.session_state["pending_ops"]
                st.rerun()
        with col2:
            if st.button(t("Cancel")):
                del st.session_state["pending_ops"]
                st.rerun()

    resync = st.radio(
        t("Timeline after reorder"),
        ["keep", "sequential"],
        format_func=lambda key: t(key),
        horizontal=True,
    )
    fps = _load_config("subtitle.fcpxml.fps", 30)
    width = _load_config("subtitle.fcpxml.width", 1920)
    height = _load_config("subtitle.fcpxml.height", 1080)
    export_df = subtitle_ops.resequence_timestamps(df) if resync == "sequential" else df
    xml = fcpxml_exporter.to_fcpxml(export_df, view, fps=fps, w=width, h=height, resync=resync)

    col1, col2 = st.columns(2)
    with col1:
        download_subtitle_zip_button(t("Download SRT"))
    with col2:
        st.download_button(
            t("Export FCPXML"),
            xml,
            file_name="subtitles.fcpxml",
            mime="application/xml",
            disabled=not len(df) or not view.get("fields"),
            use_container_width=True,
        )
