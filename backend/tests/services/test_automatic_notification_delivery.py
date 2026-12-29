from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import httpx
import pytest

from app.agents.lead_agent.models import QualificationStatus
from app.agents.lead_agent.repository import LeadRepository
from app.db.models import Company, ConversationChannel, Lead
from app.services.notifications.interface import EmailProvider
from app.services.notifications.service import NotificationService


def _company() -> Company:
    return Company(
        id=uuid4(),
        name="Demo Business",
        slug="demo-test",
        email="owner@example.com",
        notification_min_urgency="medium",
        notify_on_new_lead=True,
        notify_on_contactable_lead=True,
        send_customer_confirmation=True,
    )


def _lead(company: Company, status: QualificationStatus) -> Lead:
    return Lead(
        id=uuid4(),
        company_id=company.id,
        conversation_id="notification-delivery-test",
        name="Demo User",
        email="customer@example.com",
        description="Heating maintenance",
        urgency="high",
        contactable=True,
        qualification_status=status.value,
    )


def _provider_with_rejected_delivery() -> AsyncMock:
    provider = AsyncMock(spec=EmailProvider)
    request = httpx.Request("POST", "https://api.resend.com/emails")
    response = httpx.Response(422, request=request)
    provider.send_email.side_effect = httpx.HTTPStatusError(
        "Unprocessable Entity", request=request, response=response,
    )
    return provider


@pytest.mark.parametrize(
    ("status", "channel", "disabled_flag"),
    [
        (QualificationStatus.QUALIFIED, ConversationChannel.WEB, "notify_on_new_lead"),
        (QualificationStatus.CONTACTABLE, ConversationChannel.DASHBOARD, "notify_on_contactable_lead"),
    ],
)
async def test_automatic_notification_respects_company_preferences(status, channel, disabled_flag):
    company = _company()
    setattr(company, disabled_flag, False)
    lead = _lead(company, status)
    provider = AsyncMock(spec=EmailProvider)
    repository = Mock(spec=LeadRepository)
    service = NotificationService(provider, repository)

    assert await service.maybe_notify_lead(company, lead, channel=channel) is False
    provider.send_email.assert_not_awaited()
    repository.mark_notification_sent.assert_not_called()


async def test_rejected_owner_email_leaves_inquiry_notification_unsent():
    company = _company()
    lead = _lead(company, QualificationStatus.CONTACTABLE)
    provider = _provider_with_rejected_delivery()
    repository = Mock(spec=LeadRepository)
    service = NotificationService(provider, repository)

    assert await service.maybe_notify_lead(company, lead, channel=ConversationChannel.DASHBOARD) is False
    provider.send_email.assert_awaited_once()
    repository.mark_notification_sent.assert_not_called()


async def test_rejected_customer_confirmation_is_not_marked_as_sent():
    company = _company()
    lead = _lead(company, QualificationStatus.QUALIFIED)
    provider = _provider_with_rejected_delivery()
    repository = Mock(spec=LeadRepository)
    service = NotificationService(provider, repository)

    assert await service.maybe_send_customer_confirmation(company, lead) is False
    provider.send_email.assert_awaited_once()
    repository.mark_customer_confirmation_sent.assert_not_called()


async def test_explicit_notification_test_still_reports_delivery_failure():
    provider = _provider_with_rejected_delivery()
    service = NotificationService(provider, Mock(spec=LeadRepository))

    with pytest.raises(httpx.HTTPStatusError):
        await service.send_test_inquiry_notification(_company())
