"""Amazon CloudWatch Logs handler and structured application logger."""

import logging
import time
import boto3
from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError


class CloudWatchLogHandler(logging.Handler):
    """Lightweight Boto3 CloudWatch Logs handler with graceful local fallback."""

    def __init__(self, log_group: str, log_stream: str, region: str, profile: str | None = None):
        super().__init__()
        self.log_group = log_group
        self.log_stream = log_stream
        self.region = region
        self.profile = profile
        self._client = None
        self._sequence_token = None
        self._initialized = False
        self._disabled = False

    def _ensure_stream(self) -> bool:
        if self._disabled:
            return False
        if self._initialized:
            return True
        try:
            session = (
                boto3.Session(profile_name=self.profile, region_name=self.region)
                if self.profile
                else boto3.Session(region_name=self.region)
            )
            self._client = session.client("logs")
            try:
                self._client.create_log_group(logGroupName=self.log_group)
            except ClientError as exc:
                if exc.response["Error"]["Code"] != "ResourceAlreadyExistsException":
                    raise
            try:
                self._client.create_log_stream(
                    logGroupName=self.log_group, logStreamName=self.log_stream
                )
            except ClientError as exc:
                if exc.response["Error"]["Code"] != "ResourceAlreadyExistsException":
                    raise
            self._initialized = True
            return True
        except (NoCredentialsError, BotoCoreError, ClientError):
            # Avoid crashing app startup if AWS credentials are not yet configured locally.
            self._disabled = True
            return False

    def emit(self, record: logging.LogRecord) -> None:
        if not self._ensure_stream():
            return
        try:
            msg = self.format(record)
            kwargs = {
                "logGroupName": self.log_group,
                "logStreamName": self.log_stream,
                "logEvents": [{"timestamp": int(time.time() * 1000), "message": msg}],
            }
            if self._sequence_token:
                kwargs["sequenceToken"] = self._sequence_token
            response = self._client.put_log_events(**kwargs)
            self._sequence_token = response.get("nextSequenceToken")
        except ClientError as exc:
            code = exc.response["Error"]["Code"]
            if code in ("InvalidSequenceTokenException", "DataAlreadyAcceptedException"):
                self._sequence_token = exc.response["Error"].get("Message", "").split()[-1]
            else:
                self._disabled = True
        except (NoCredentialsError, BotoCoreError):
            self._disabled = True


def configure_logging(app) -> None:
    """Attach console and optional Amazon CloudWatch logging to the Flask app."""
    formatter = logging.Formatter(
        "[%(asctime)s] %(levelname)s in %(module)s: %(message)s"
    )
    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)
    stream_handler.setLevel(logging.INFO)

    app.logger.handlers.clear()
    app.logger.addHandler(stream_handler)
    app.logger.setLevel(logging.INFO)

    if app.config.get("ENABLE_CLOUDWATCH_LOGGING"):
        cw_handler = CloudWatchLogHandler(
            log_group=app.config["CLOUDWATCH_LOG_GROUP"],
            log_stream=app.config["CLOUDWATCH_LOG_STREAM"],
            region=app.config["AWS_REGION"],
            profile=app.config.get("AWS_PROFILE"),
        )
        cw_handler.setFormatter(formatter)
        cw_handler.setLevel(logging.INFO)
        app.logger.addHandler(cw_handler)
