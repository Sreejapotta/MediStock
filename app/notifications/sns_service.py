"""Amazon SNS alert publishing with automatic local notification fallback."""

from flask import current_app
from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError

from app.aws_services.clients import get_sns_client


def is_sns_configured() -> bool:
    """Return True when a real AWS SNS Topic ARN is configured."""
    arn = (current_app.config.get("SNS_TOPIC_ARN") or "").strip()
    return bool(arn and "123456789012" not in arn and arn.startswith("arn:aws:sns:"))


def publish_sns_alert(subject: str, message: str) -> tuple[str, str, str]:
    """Publish an alert via Amazon SNS when configured, or fall back to local logging.

    Returns (channel, delivery_status, detail_message).
    """
    topic_arn = (current_app.config.get("SNS_TOPIC_ARN") or "").strip()
    sms_phone = (current_app.config.get("SNS_SMS_PHONE") or "").strip()

    if not is_sns_configured():
        current_app.logger.info(
            "[LOCAL ALERT FALLBACK] %s | %s",
            subject,
            message.replace("\n", " "),
        )
        return "LOCAL", "LOCAL_LOGGED", "Stored in local notification centre (AWS SNS not configured)"

    try:
        sns = get_sns_client()
        response = sns.publish(
            TopicArn=topic_arn,
            Subject=subject[:100],
            Message=message,
        )
        msg_id = response.get("MessageId", "")
        if sms_phone:
            try:
                sns.publish(PhoneNumber=sms_phone, Message=f"{subject}: {message[:140]}")
            except (BotoCoreError, ClientError, NoCredentialsError) as sms_exc:
                current_app.logger.warning("Direct SMS alert warning: %s", sms_exc)

        current_app.logger.info("SNS alert published (MessageId=%s): %s", msg_id, subject)
        return "SNS", "SENT", msg_id
    except (BotoCoreError, ClientError, NoCredentialsError) as exc:
        current_app.logger.error("SNS publish failed, falling back locally: %s", exc)
        return "LOCAL", "FAILED", str(exc)


def list_topic_subscriptions() -> list[dict]:
    """Return current SNS email/SMS subscriptions when SNS is configured."""
    if not is_sns_configured():
        return []
    topic_arn = current_app.config.get("SNS_TOPIC_ARN", "")
    try:
        sns = get_sns_client()
        resp = sns.list_subscriptions_by_topic(TopicArn=topic_arn)
        return [
            {
                "endpoint": sub.get("Endpoint", ""),
                "protocol": sub.get("Protocol", ""),
                "status": "Confirmed"
                if sub.get("SubscriptionArn") not in ("PendingConfirmation", "Deleted", None)
                else "Pending Confirmation",
            }
            for sub in resp.get("Subscriptions", [])
        ]
    except (BotoCoreError, ClientError, NoCredentialsError) as exc:
        current_app.logger.error("Failed to list SNS subscriptions: %s", exc)
        return []


def subscribe_email_to_topic(email: str) -> bool:
    """Subscribe an email address to the configured Amazon SNS topic."""
    if not is_sns_configured():
        raise RuntimeError("SNS_TOPIC_ARN is not configured. Add a valid AWS SNS Topic ARN to .env.")
    sns = get_sns_client()
    sns.subscribe(
        TopicArn=current_app.config["SNS_TOPIC_ARN"],
        Protocol="email",
        Endpoint=email.strip().lower(),
    )
    return True
