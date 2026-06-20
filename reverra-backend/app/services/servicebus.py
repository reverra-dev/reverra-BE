"""
app/services/servicebus.py
───────────────────────────
Azure Service Bus message publisher.

Backend ONLY publishes to Service Bus — it never subscribes.
Subscribing (consuming messages) is done by:
  - AI Service (review.new topic)
  - Notification Service (notification.send, report.send topics)

Backend publishes in two situations:
1. Business owner clicks "Fetch reviews now" → publish to review.new
2. Business owner clicks "Generate report" → publish to report.send

Messages are JSON. Each message has:
  - type: what kind of message this is
  - business_id: which business to process
  - triggered_by: "manual" or "scheduled"
  - timestamp: when it was published
"""

import json
import uuid
from datetime import datetime, timezone
from azure.servicebus.aio import ServiceBusClient
from azure.servicebus import ServiceBusMessage
from app.core.config import settings
import structlog

log = structlog.get_logger()


async def publish_message(topic_name: str, message_body: dict) -> None:
    """
    Publish a message to a Service Bus topic.

    Uses async context manager — connection opens, message sent,
    connection closes cleanly even if an error occurs.

    Service Bus guarantees at-least-once delivery:
    - If the subscriber crashes mid-processing, message is re-delivered
    - Your subscriber must be idempotent (safe to process same message twice)
    """
    message_body["published_at"] = datetime.now(timezone.utc).isoformat()

    async with ServiceBusClient.from_connection_string(
        settings.AZURE_SERVICE_BUS_CONNECTION_STRING
    ) as client:
        async with client.get_topic_sender(topic_name=topic_name) as sender:
            message = ServiceBusMessage(
                body=json.dumps(message_body, default=str),
                content_type="application/json",
            )
            await sender.send_messages(message)
            log.info(
                "Published Service Bus message",
                topic=topic_name,
                type=message_body.get("type"),
                business_id=message_body.get("business_id"),
            )


# ── Specific message publishers ────────────────────────────────

async def publish_fetch_reviews(business_id: uuid.UUID) -> None:
    """
    Publish a manual review fetch request.
    Called when business owner clicks "Fetch reviews now" in dashboard.
    Review Fetcher job subscribes to this topic.
    """
    await publish_message(
        topic_name=settings.AZURE_SERVICE_BUS_REVIEW_TOPIC,
        message_body={
            "type": "fetch_reviews",
            "business_id": str(business_id),
            "triggered_by": "manual",
        },
    )


async def publish_generate_report(business_id: uuid.UUID) -> None:
    """
    Publish a manual report generation request.
    Called when business owner clicks "Generate report now".
    Report Builder subscribes and compiles the report.
    Notification Service then sends the email.
    """
    await publish_message(
        topic_name=settings.AZURE_SERVICE_BUS_REPORT_TOPIC,
        message_body={
            "type": "generate_report",
            "business_id": str(business_id),
            "triggered_by": "manual",
        },
    )


async def publish_cache_invalidation(business_id: uuid.UUID) -> None:
    """
    Publish a cache invalidation notification.
    AI Service calls this after posting a reply.
    Backend subscribes and clears the Redis cache for this business.

    Note: This is a lightweight internal message — not user-visible.
    """
    await publish_message(
        topic_name="cache.invalidate",
        message_body={
            "type": "invalidate_reviews",
            "business_id": str(business_id),
        },
    )
