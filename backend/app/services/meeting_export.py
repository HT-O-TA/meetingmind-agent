import csv
import io
from collections.abc import Sequence
from typing import Literal

from app.models.meeting import Meeting
from app.models.todo import TodoItem


def _spreadsheet_cell(value: str | None) -> str:
    text = value or ""
    # Some spreadsheet applications ignore leading spacing before a formula.
    if text.startswith(("\t", "\r", "\n")) or text.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + text
    return text


def export_meeting(meeting: Meeting, todos: Sequence[TodoItem], format: Literal["markdown", "csv"]) -> str:
    if format == "csv":
        buffer = io.StringIO(newline="")
        writer = csv.writer(buffer)
        writer.writerow(["事项", "负责人", "截止时间", "状态", "优先级"])
        for todo in todos:
            writer.writerow([
                _spreadsheet_cell(todo.title),
                _spreadsheet_cell(todo.assignee_name),
                todo.due_date.isoformat() if todo.due_date else "",
                _spreadsheet_cell(todo.status),
                _spreadsheet_cell(todo.priority),
            ])
        return buffer.getvalue()

    saved = (meeting.transcript_metadata or {}).get("structured_draft") or {}
    title = " ".join(meeting.title.splitlines())
    lines = [f"# {title}", "", "## 会议纪要", "", meeting.minutes or "暂无已保存纪要"]
    for heading, field in [("约束", "constraints"), ("争议", "controversies")]:
        lines.extend(["", f"## {heading}", ""])
        items = saved.get(field) or []
        if not items:
            lines.append("暂无")
        for item in items:
            if field == "constraints":
                lines.append(f"- {item.get('content') or ''}")
            else:
                description = item.get("description") or ""
                status = "已解决" if item.get("resolved") else "未解决"
                lines.append(f"- {item.get('topic') or ''}（{status}）")
                if description:
                    lines.extend(f"  {line}" for line in description.splitlines())
    return "\n".join(lines) + "\n"
