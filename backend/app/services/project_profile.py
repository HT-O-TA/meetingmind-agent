"""Bounded read-time projection of explicitly selected, accessible meetings."""

from sqlalchemy import func, or_, select

from app.core.security import AccessContext
from app.models.meeting import Meeting
from app.models.todo import TodoItem


async def read_project_profile(db, scope: AccessContext, meeting_ids, *, action_first: bool):
    if scope.user_id is None or not meeting_ids:
        return []

    selected = list(dict.fromkeys(meeting_ids))[:5]
    if scope.meeting_ids and not scope.is_admin:
        selected = [meeting_id for meeting_id in selected if meeting_id in scope.meeting_ids]
    query = select(
        Meeting.id, Meeting.title, Meeting.status,
        func.substr(Meeting.summary, 1, 220).label("summary"),
        func.substr(Meeting.minutes, 1, 220).label("minutes"),
    ).where(Meeting.id.in_(selected))
    if not scope.is_admin:
        access = Meeting.organizer_id == scope.user_id
        if scope.department:
            access = or_(access, Meeting.department == scope.department)
        query = query.where(access)
    meetings = (await db.execute(query.order_by(Meeting.updated_at.desc(), Meeting.id.desc()))).all()
    if not meetings:
        return []

    order = [TodoItem.updated_at.desc(), TodoItem.id.desc()]
    query = select(
        TodoItem.id, TodoItem.meeting_id, TodoItem.title, TodoItem.assignee_name,
        TodoItem.due_date, TodoItem.status, TodoItem.source_speech_id,
    ).where(TodoItem.meeting_id.in_([meeting.id for meeting in meetings]))
    if action_first:
        order.insert(0, TodoItem.status.in_(["pending", "in_progress"]).desc())
    todos = (await db.execute(query.order_by(*order).limit(8 if action_first else 3))).all()
    actions = [
        {
            "ref": f"meeting:{todo.meeting_id}:todo:{todo.id}",
            "title": todo.title[:100],
            "assignee": todo.assignee_name,
            "due_date": todo.due_date.isoformat() if todo.due_date else None,
            "status": todo.status,
            "source_speech_id": todo.source_speech_id,
        }
        for todo in todos
    ]
    minutes = [
        {
            "ref": f"meeting:{meeting.id}:minutes",
            "title": meeting.title[:100],
            "excerpt": (meeting.minutes or meeting.summary)[:220],
        }
        for meeting in meetings[:2 if action_first else 5]
        if meeting.status in {"completed", "archived"} and (meeting.minutes or meeting.summary)
    ]
    return actions + minutes if action_first else minutes + actions
