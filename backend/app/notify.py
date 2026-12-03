"""Pushes incident and team changes to the right connected users."""

from datetime import datetime

from app.models import GuideMessage, GuideQuestion, Incident, Team, WitnessRequest
from app.realtime import PerLanguage, manager
from app.services import guide, guide_chat, guide_questions, language, push
from app.services.incidents import STATUS_LABELS, incident_summary, team_view
from app.services.witnesses import question_view


async def incident_changed(
    incident: Incident, now: datetime, event: str = "incident.updated"
) -> None:
    """Tell operators, the assigned team and every reporter that the incident changed."""
    summary = incident_summary(incident, now)
    await manager.to_operators(event, summary)

    if incident.assigned_team_id is not None:
        await manager.to_team(incident.assigned_team_id, "team.task", summary)

    # Citizens only see the status, never the urgency or other reporters.
    reporter_ids = {report.user_id for report in incident.reports}
    await manager.to_users(
        reporter_ids,
        "report.status",
        {
            "incident_id": incident.id,
            "status": incident.status,
            "status_label": STATUS_LABELS.get(incident.status, incident.status),
        },
    )


async def team_changed(team: Team) -> None:
    """Tell operators that a team moved or changed status."""
    await manager.to_operators("team.updated", team_view(team))


async def witness_questions(incident: Incident, requests: list[WitnessRequest]) -> None:
    """Ask each nearby citizen whether they can confirm the incident.

    An open app gets the question over WebSocket. A citizen whose app is closed gets a push
    notification instead, if they allowed it.
    """
    for request in requests:
        question = question_view(request, language.of(request.user_id))
        if manager.is_connected(request.user_id):
            await manager.to_user(request.user_id, "witness.question", question)
        elif push.push_enabled():
            push.queue(request.user_id, push.question_payload(question, language.of(request.user_id)))


async def guide_question(row: GuideQuestion, user_id: int) -> None:
    """Send a follow-up question to the person who reported: live, or as a push notification."""
    lang = language.of(user_id)
    if manager.is_connected(user_id):
        await manager.to_user(user_id, "guide_question", guide_questions.question_row_view(row, lang))
    elif push.push_enabled():
        push.queue(user_id, guide_questions.push_payload(row, lang))


def guide_views(db, incident: Incident) -> PerLanguage:
    """The operator's guide view in each language (each operator gets their own)."""
    return PerLanguage.build(lambda lang: guide_questions.guide_view(db, incident, lang))


async def guide_updated(views: PerLanguage) -> None:
    """Tell operators that an incident's guide changed (new report, question or answer)."""
    await manager.to_operators("guide_updated", views)


async def chat_messages(messages: list[GuideMessage], citizen_id: int) -> None:
    """Send new chat messages to the person who reported and to the operators.

    A citizen whose app is closed gets the operator's free messages as a push notification
    (the operator's questions already go out through guide_question).
    """
    lang = language.of(citizen_id)
    for message in messages:
        view = guide_chat.message_view(message, None, lang)
        await manager.to_operators(
            "chat_message", PerLanguage.build(lambda op_lang: guide_chat.operator_message_view(message, None, op_lang))
        )
        if manager.is_connected(citizen_id):
            await manager.to_user(citizen_id, "chat_message", view)
        elif (
            message.role == guide_chat.ROLE_OPERATOR
            and message.kind == guide_chat.KIND_TEXT
            and push.push_enabled()
        ):
            push.queue(citizen_id, chat_push_payload(message, lang))


def chat_push_payload(message: GuideMessage, lang: str = "bg") -> dict:
    """The notification for an operator's message: only its text."""
    return {
        "title": "Vigora: message from 112" if lang == "en" else "Vigora: съобщение от 112",
        "body": message.text,
        "url": "/citizen/",
        "tag": f"chat-{message.report_id}",
    }


async def guide_danger(incident_id: int, report_id: int, flags: list[str]) -> None:
    """Tell operators at once that a citizen's answer or message points to a danger."""
    if not flags:
        return
    await manager.to_operators(
        "guide_danger",
        PerLanguage.build(
            lambda lang: {
                "incident_id": incident_id,
                "report_id": report_id,
                "flags": [{"key": f, "label": guide.flag_label(f, lang)} for f in flags],
            }
        ),
    )
