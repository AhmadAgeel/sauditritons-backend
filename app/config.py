from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "SaudiTritons API"
    environment: str = "development"
    frontend_url: str
    display_domain: str

    database_hostname: str
    database_port: int = 5432
    database_name: str
    database_username: str
    database_password: str

    secret_key: str = Field(min_length=32)
    algorithm: str = "HS256"
    magic_link_expiration_minutes: int = 15

    activity_recency_interval_hours: int = 18

    whatsapp_community_jid: str
    whatsapp_announcements_jid: str
    whatsapp_invite_exp_days: int = 3
    whatsapp_enabled: bool = True

    chatbot_enabled: bool = False
    openai_api_key: str = ""
    model_chat: str = "gpt-4o-mini"
    model_embed: str = "text-embedding-3-large"
    make_webhook_url: str = ""
    make_api_key: str = ""
    chatbot_ip_limit: int = 20
    chatbot_ip_window_minutes: int = 1

    email_provider: Literal["zeptomail", "postmark", "resend"] = "zeptomail"
    zeptomail_api_url: str = "https://api.zeptomail.com/v1.1/email"
    zeptomail_send_token: str = ""
    postmark_api_url: str = "https://api.postmarkapp.com/email"
    postmark_server_token: str = ""
    resend_api_url: str = "https://api.resend.com/emails"
    resend_api_key: str = ""
    auth_email_from: str
    auth_email_reply_to: str = ""
    magic_link_request_cooldown_minutes: int = 1

    redis_url: str
    magic_link_ip_limit: int = 10
    magic_link_ip_window_minutes: int = 10
    password_login_email_limit: int = 8
    password_login_email_window_minutes: int = 15
    guest_rsvp_ip_limit: int = 12
    guest_rsvp_ip_window_minutes: int = 60
    turnstile_secret_key: str = ""
    turnstile_verify_url: str = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
    turnstile_allowed_hostnames: str = "sauditritons.org,www.sauditritons.org"
    public_ticket_ip_limit: int = 60
    public_ticket_ip_window_minutes: int = 1
    ticket_stream_max_minutes: int = 20
    max_request_bytes: int = 12_000_000

    object_storage_endpoint_url: str = ""
    object_storage_region: str = "auto"
    object_storage_url_style: Literal["path", "virtual"] = "path"
    object_storage_access_key_id: str = ""
    object_storage_secret_access_key: str = ""
    object_storage_bucket: str = ""
    object_storage_public_base_url: str = ""
    object_storage_image_max_bytes: int = 10_000_000

    backup_export_token: str = ""
    backup_age_recipient: str = ""

    access_token_expire_minutes: int = 15
    refresh_token_expire_days: int = 30
    cookie_secure: bool
    bootstrap_admin_email: str = ""

    apple_wallet_pass_type_identifier: str = ""
    apple_wallet_team_identifier: str = ""
    apple_wallet_organization_name: str = "Saudi Students Association at UC San Diego"
    apple_wallet_signing_cert_base64: str = ""
    apple_wallet_signing_key_base64: str = ""
    apple_wallet_signing_key_password: str = ""
    apple_wallet_wwdr_cert_base64: str = ""
    walletwallet_api_key: str = ""

    model_config = SettingsConfigDict(env_file=".env")



settings = Settings()
