import smtplib
from dataclasses import dataclass
from email.message import EmailMessage
from html import escape

from app.config import get_settings
from app.models import Organization
from app.utils.logger import get_logger

settings = get_settings()
logger = get_logger(__name__)


def send_email(
    to: str,
    subject: str,
    text: str,
    html: str | None = None,
    mail_from: str | None = None,
) -> None:
    """Синхронная отправка через SMTP. Вызывать из BackgroundTasks — там она уходит в threadpool."""
    message = EmailMessage()
    message["From"] = mail_from or settings.MAIL_FROM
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


@dataclass(frozen=True)
class MailBranding:
    """Данные организации для письма. Отдельно от ORM-модели: письмо уходит после закрытия сессии."""

    name: str
    site_url: str
    mail_from: str | None

    @classmethod
    def from_organization(cls, organization: Organization) -> MailBranding:
        return cls(
            name=organization.name,
            site_url=organization.site_url,
            mail_from=organization.mail_from,
        )


# Письмо подтверждения на языке покупателя. {name} — организация, {hours} — срок ссылки.
# Аккаунты без языка (созданы до этой настройки) получали письма по-русски — так и оставляем.
FALLBACK_LOCALE = "ru"

VERIFICATION_EMAIL = {
    "en": {
        "subject": "Confirm your email — {name}",
        "intro": "Confirm your email address for {name}:",
        "action": "Confirm email",
        "outro": "The link is valid for {hours} h. If you did not sign up, just ignore this email.",
    },
    "ru": {
        "subject": "Подтверждение email — {name}",
        "intro": "Подтвердите адрес электронной почты для {name}:",
        "action": "Подтвердить email",
        "outro": "Ссылка действительна {hours} ч. Если вы не регистрировались, просто проигнорируйте это письмо.",
    },
    "ky": {
        "subject": "Email тастыктоо — {name}",
        "intro": "{name} үчүн электрондук почтаңызды тастыктаңыз:",
        "action": "Email тастыктоо",
        "outro": "Шилтеме {hours} саат жарактуу. Эгер катталбаган болсоңуз, бул катка көңүл бурбаңыз.",
    },
}


def send_verification_email(to: str, token: str, branding: MailBranding, locale: str | None = None) -> None:
    locale = locale if locale in VERIFICATION_EMAIL else FALLBACK_LOCALE
    copy = VERIFICATION_EMAIL[locale]
    # Ссылка сразу на странице нужного языка — витрина не будет угадывать его по браузеру.
    link = f"{branding.site_url}/{locale}/verify-email?token={token}"
    hours = settings.EMAIL_VERIFY_TOKEN_EXPIRE_HOURS
    intro = copy["intro"].format(name=branding.name)
    outro = copy["outro"].format(hours=hours)
    text = f"{intro}\n\n{link}\n\n{outro}"
    html = (
        f"<p>{escape(intro)}</p>"
        f'<p><a href="{escape(link)}">{escape(copy["action"])}</a></p>'
        f"<p>{escape(outro)}</p>"
    )
    subject = copy["subject"].format(name=branding.name)
    try:
        send_email(to, subject, text, html, mail_from=branding.mail_from)
    except (OSError, smtplib.SMTPException):
        # Пользователь может запросить письмо повторно через /auth/verify/resend
        logger.exception("Failed to send verification email")
        return
    logger.info("Verification email sent", locale=locale)


# --- Сотрудники ---
# Письма админки идут от платформы (MAIL_FROM), а не от организации: их адресат —
# сотрудник, и ссылка ведёт на общую админку, а не на витрину.


def _send_staff_email(to: str, subject: str, intro: str, link: str, action: str, outro: str) -> None:
    text = f"{intro}\n\n{link}\n\n{outro}"
    html = (
        f"<p>{escape(intro)}</p>"
        f'<p><a href="{escape(link)}">{escape(action)}</a></p>'
        f"<p>{escape(outro)}</p>"
    )
    try:
        send_email(to, subject, text, html)
    except (OSError, smtplib.SMTPException):
        logger.exception("Failed to send staff email", subject=subject)
        return
    logger.info("Staff email sent", subject=subject)


def send_staff_invitation_email(to: str, token: str, organization_name: str, invited_by: str) -> None:
    hours = settings.STAFF_INVITATION_EXPIRE_HOURS
    _send_staff_email(
        to,
        f"Приглашение в {organization_name}",
        f"{invited_by} приглашает вас в админку {organization_name}.",
        f"{settings.ADMIN_URL.rstrip('/')}/invite?token={token}",
        "Принять приглашение",
        f"Ссылка действительна {hours} ч. Если вы не ждали приглашения, просто проигнорируйте это письмо.",
    )


def send_staff_password_reset_email(to: str, token: str) -> None:
    minutes = settings.STAFF_PASSWORD_RESET_EXPIRE_MINUTES
    _send_staff_email(
        to,
        "Сброс пароля",
        "Чтобы задать новый пароль для входа в админку, перейдите по ссылке:",
        staff_password_link(token),
        "Задать новый пароль",
        f"Ссылка действительна {minutes} мин. Если вы не запрашивали сброс, просто проигнорируйте это письмо.",
    )


def staff_password_link(token: str) -> str:
    return f"{settings.ADMIN_URL.rstrip('/')}/reset-password?token={token}"
