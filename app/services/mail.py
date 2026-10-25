import smtplib
from email.message import EmailMessage

from app.config import get_settings
from app.utils.logger import get_logger

settings = get_settings()
logger = get_logger(__name__)


def send_email(to: str, subject: str, text: str, html: str | None = None) -> None:
    """Синхронная отправка через SMTP. Вызывать из BackgroundTasks — там она уходит в threadpool."""
    message = EmailMessage()
    message["From"] = settings.MAIL_FROM
    message["To"] = to
    message["Subject"] = subject
    message.set_content(text)
    if html is not None:
        message.add_alternative(html, subtype="html")

    with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=settings.SMTP_TIMEOUT) as smtp:
        if settings.SMTP_STARTTLS:
            smtp.starttls()
        if settings.SMTP_USERNAME and settings.SMTP_PASSWORD:
            smtp.login(settings.SMTP_USERNAME, settings.SMTP_PASSWORD)
        smtp.send_message(message)


def send_verification_email(to: str, token: str) -> None:
    link = f"{settings.FRONTEND_URL}/verify-email?token={token}"
    hours = settings.EMAIL_VERIFY_TOKEN_EXPIRE_HOURS
    text = (
        "Подтвердите адрес электронной почты, перейдя по ссылке:\n\n"
        f"{link}\n\n"
        f"Ссылка действительна {hours} ч. Если вы не регистрировались, просто проигнорируйте это письмо."
    )
    html = (
        "<p>Подтвердите адрес электронной почты:</p>"
        f'<p><a href="{link}">Подтвердить email</a></p>'
        f"<p>Ссылка действительна {hours} ч. Если вы не регистрировались, "
        "просто проигнорируйте это письмо.</p>"
    )
    try:
        send_email(to, "Подтверждение email", text, html)
    except (OSError, smtplib.SMTPException):
        # Пользователь может запросить письмо повторно через /auth/verify/resend
        logger.exception("Failed to send verification email")
        return
    logger.info("Verification email sent")
