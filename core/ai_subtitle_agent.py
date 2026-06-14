from core.prompts import get_subtitle_command_prompt
from core.subtitle_ops import APPLY
from core.utils.ask_gpt import ask_gpt

VIEW_ACTIONS = {"set_visible_fields"}
EDITABLE_FIELDS = {"Source", "Translation", "note"}


def _validate_index(value, row_count: int) -> bool:
    try:
        idx = int(value)
    except (TypeError, ValueError):
        return False
    return 0 <= idx < row_count


def _validate_ops(resp, row_count: int, visible_fields: list[str]):
    if not isinstance(resp, dict) or not isinstance(resp.get("ops"), list):
        return {"status": "error", "message": "Response must contain an ops list."}

    valid_fields = set(visible_fields)
    for op in resp["ops"]:
        if not isinstance(op, dict):
            return {"status": "error", "message": "Each op must be an object."}
        action = op.get("action")
        args = op.get("args", {})
        if action not in APPLY and action not in VIEW_ACTIONS:
            return {"status": "error", "message": f"Unsupported action: {action}"}
        if not isinstance(args, dict):
            return {"status": "error", "message": f"Args for {action} must be an object."}

        if action == "set_visible_fields":
            fields = args.get("fields")
            if not isinstance(fields, list) or not fields:
                return {"status": "error", "message": "set_visible_fields requires a non-empty fields list."}
            invalid = [field for field in fields if field not in valid_fields]
            if invalid:
                return {"status": "error", "message": f"Unknown visible fields: {invalid}"}
            continue

        for key in ("idx",):
            if key in args and not _validate_index(args[key], row_count):
                return {"status": "error", "message": f"{key} out of range for {action}."}
        if "idxs" in args:
            if not isinstance(args["idxs"], list):
                return {"status": "error", "message": f"idxs for {action} must be a list."}
            invalid = [idx for idx in args["idxs"] if not _validate_index(idx, row_count)]
            if invalid:
                return {"status": "error", "message": f"idxs out of range for {action}: {invalid}"}
        if action == "reorder_rows":
            new_order = args.get("new_order")
            if not isinstance(new_order, list):
                return {"status": "error", "message": "new_order must be a list."}
            try:
                normalized_order = [int(idx) for idx in new_order]
            except (TypeError, ValueError):
                return {"status": "error", "message": "new_order must contain integers."}
            if sorted(normalized_order) != list(range(row_count)):
                return {"status": "error", "message": "new_order must include every current row index exactly once."}
        if action == "edit_text" and args.get("field") not in EDITABLE_FIELDS:
            return {"status": "error", "message": "edit_text can only edit Source, Translation, or note."}

    return {"status": "success", "message": ""}


def interpret_command(instruction, df, view_state) -> list[dict]:
    fields = [field for field in ["order", "start", "end", "Source", "Translation", "is_hook", "note"] if field in df.columns]
    visible_fields = [field for field in ["start", "end", "Source", "Translation", "note"] if field in df.columns]
    subtitle_json = df[fields].to_dict("records")
    prompt = get_subtitle_command_prompt(
        instruction,
        subtitle_json,
        {**view_state, "available_fields": visible_fields},
    )
    resp = ask_gpt(
        prompt,
        resp_type="json",
        valid_def=lambda response: _validate_ops(response, len(df), visible_fields),
        log_title="subtitle_cmd",
    )
    return resp["ops"]
